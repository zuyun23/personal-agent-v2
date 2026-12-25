"""What the user keeps coming back to, counted in days.

    the talks of the days gone by, once a night -> mentions -> counted when read

Notes are what the user said. This is only that they talked about something, on how many days;
it goes away by itself when they no longer do. It is off until the user turns it on."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat import public as chat
from app.core.clock import now
from app.core.dates import short
from app.core.db import lock_user
from app.core.errors import NotDone
from app.domains.memory.listening import AREAS, PRIVATE, Said, listen, plain
from app.domains.memory.models import Hearing, Mention, Unheard
from app.kernel.changes import Change, record
from app.kernel.domain import Asking, Chore, Kit
from app.llm.model import ModelError

log = logging.getLogger(__name__)

# A day is over some hours after midnight, for those who are up late.
NIGHT = time(4)
AT_ONCE, TRIES = 30, 3
QUESTION, ANSWER = 500, 80
LATELY = timedelta(days=90)
# On so many days, or the same thing on two that are so far apart: not everybody talks daily.
DAYS, APART = 3, timedelta(days=7)
AREAS_TOLD, THINGS_TOLD = 8, 4


# --- reading the talks ---


def is_on(session: Session, user_id: UUID) -> bool:
    here = session.get(Hearing, user_id)
    return here is not None and here.on


def switch(session: Session, user_id: UUID, on: bool) -> None:
    """At first what was said before is read, too. But not what was said while it was off."""
    before = session.get(Hearing, user_id)
    if before is None and not on:
        return
    if before and on and not before.on:
        last = chat.exchanges(session, user_id, limit=1)
        before.exchange = last[-1].number if last else before.exchange
    _hearing(session, user_id).on = on


def _hearing(session: Session, user_id: UUID) -> Hearing:
    here = session.get(Hearing, user_id)
    if here is None:
        here = Hearing(user_id=user_id)
        session.add(here)
        session.flush()
    return here


def _over(at: datetime, zone: ZoneInfo) -> datetime:
    """Until when the days are over."""
    here = at.astimezone(zone)
    begins = datetime.combine(here.date(), NIGHT, zone)
    return begins if here >= begins else begins - timedelta(days=1)


def _unread(session: Session, here: Hearing, at: datetime) -> list[chat.Exchange]:
    zone = _zone(session, here.user_id)
    found = chat.exchanges(session, here.user_id, after=here.exchange, limit=AT_ONCE)
    until = _over(at, zone)
    # In their order, so that none is passed over: up to the first that is of today.
    ready = next((n for n, one in enumerate(found) if one.at >= until), len(found))
    return found[:ready]


def _zone(session: Session, user_id: UUID) -> ZoneInfo:
    return ZoneInfo(session.get_one(User, user_id).timezone)


def due(session: Session, at: datetime) -> list[UUID]:
    listening = session.scalars(select(Hearing).where(Hearing.on))
    return [here.user_id for here in listening if _unread(session, here, at)]


def chores(kit: Kit) -> Sequence[Chore]:
    async def do(user_id: UUID) -> None:
        def gather(session: Session):
            here = _hearing(session, user_id)
            found = _unread(session, here, now()) if here.on else []
            return here.exchange, found, _zone(session, user_id)

        began, found, zone = await kit.db.run(gather)
        if not found:
            return
        lately = [one for one in found if one.at >= now() - LATELY]
        heard = []
        try:
            if any(one.question for one in lately):
                heard = await listen(kit.model, _said(lately))
        except Exception as error:
            away = isinstance(error, ModelError) and not error.its_own
            if away or not await kit.db.run(lambda s: _failed(s, user_id, found[-1].number)):
                raise
            log.warning("passed over some talks of %s", user_id)
            return

        def write(session: Session) -> None:
            lock_user(session, user_id)
            here = _hearing(session, user_id)
            if here.exchange != began or not here.on:
                return
            days = {f"u{n}": one.at.astimezone(zone).date() for n, one in enumerate(lately, 1)}
            for one in heard:
                session.add(
                    Mention(
                        user_id=user_id,
                        area=one.area,
                        things=list(one.things),
                        quote=one.quote,
                        day=days[one.ref],
                    )
                )
            here.exchange, here.failures = found[-1].number, 0

        await kit.db.run(write)
        kit.hub.tell(user_id)

    return [Chore("listen for interests", due, do, every=60)]


def _said(exchanges: Sequence[chat.Exchange]) -> list[Said]:
    said = []
    for n, one in enumerate(exchanges, 1):
        if one.question and PRIVATE.search(one.question):
            continue  # All of it is looked at here: further on there is only its beginning.
        if one.question:
            said.append(Said(f"u{n}", one.question[:QUESTION], True))
        if one.answer:
            said.append(Said(f"a{n}", one.answer[:ANSWER], False))
    return said


def _failed(session: Session, user_id: UUID, last: int) -> bool:
    lock_user(session, user_id)
    here = _hearing(session, user_id)
    here.failures += 1
    if here.failures < TRIES:
        return False
    here.exchange, here.failures = last, 0
    return True


# --- counting ---


@dataclass
class Interest:
    area: str
    days: set[date] = field(default_factory=set)
    # By how they are written most lately.
    things: dict[str, set[date]] = field(default_factory=dict)
    said: list[tuple[date, str]] = field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"i{AREAS.index(self.area) + 1}"

    @property
    def last(self) -> date:
        return max(self.days)

    @property
    def enough(self) -> bool:
        again = any(max(days) - min(days) >= APART for days in self.things.values())
        return len(self.days) >= DAYS or again

    def in_order(self) -> list[tuple[str, int]]:
        """The things, those of most days first, then the latest."""
        order = sorted(
            self.things.items(), key=lambda one: (-len(one[1]), -max(one[1]).toordinal())
        )
        return [(thing, len(days)) for thing, days in order]


def current(session: Session, user_id: UUID, today: date) -> list[Interest]:
    if not is_on(session, user_id):
        return []
    unheard = {
        (one.area, one.thing and plain(one.thing))
        for one in session.scalars(select(Unheard).where(Unheard.user_id == user_id))
    }
    rows = session.scalars(
        select(Mention)
        .where(Mention.user_id == user_id, Mention.day > today - LATELY)
        .order_by(Mention.day.desc(), Mention.id.desc())
    )
    found: dict[str, Interest] = {}
    names: dict[tuple[str, str], str] = {}
    for row in rows:
        things = [t for t in row.things if (row.area, plain(t)) not in unheard]
        # Without the thing they do not want counted, there may be nothing left of it.
        if (row.area, None) in unheard or (row.things and not things):
            continue
        one = found.setdefault(row.area, Interest(row.area))
        one.days.add(row.day)
        one.said.append((row.day, row.quote))
        for thing in things:
            name = names.setdefault((row.area, plain(thing)), thing)
            one.things.setdefault(name, set()).add(row.day)
    enough = [one for one in found.values() if one.enough]
    return sorted(enough, key=lambda one: (-len(one.days), -one.last.toordinal()))


def noticed(session: Session, asking: Asking) -> list[str]:
    today = asking.at.astimezone(ZoneInfo(asking.timezone)).date()
    return [_line(one, today) for one in current(session, asking.user_id, today)[:AREAS_TOLD]]


def _line(one: Interest, today: date) -> str:
    things = "、".join(f"{name} {days} 天" for name, days in one.in_order()[:THINGS_TOLD])
    line = f"{one.ref} {one.area}：近 90 天有 {len(one.days)} 天聊到，最近 {short(one.last, today)}"
    return line + (f"；{things}" if things else "")


# --- not counting any more ---


def unhear(
    session: Session, user_id: UUID, turn_id: UUID | None, ref: str, thing: str | None = None
) -> Change:
    """`ref`: i3. `thing`: only this one of it."""
    digits = ref.strip().lower().removeprefix("i")
    if not digits.isdecimal() or not 1 <= int(digits) <= len(AREAS):
        raise NotDone(f"没有编号是 {ref} 的")
    area, thing = AREAS[int(digits) - 1], (thing or "").strip()[:20] or None
    here = Unheard.user_id == user_id, Unheard.area == area
    same = [one for one in session.scalars(select(Unheard).where(*here)) if one.thing == thing]
    if same:
        raise NotDone("这一样本来就没有留意")
    one = Unheard(user_id=user_id, area=area, thing=thing)
    session.add(one)
    session.flush()
    return record(
        session,
        user_id,
        turn_id,
        "memory.unheard",
        f"unheard:{one.id}",
        f"不再留意：{area}" + (f"里的{thing}" if thing else ""),
        {"id": one.id},
        news=False,
    )


def undo_unheard(session: Session, change: Change) -> None:
    one = session.get(Unheard, change.before["id"])
    if one is None:
        raise NotDone("已经在留意了")
    session.delete(one)
