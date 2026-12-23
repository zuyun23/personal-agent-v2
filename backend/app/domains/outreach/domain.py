"""The assistant speaks first, now and then: at most once a day, and on most days not at all.

    twice a day -> may it? -> material from all domains -> judge -> may it still? -> chat

It knows none of the other domains. What they know comes through the kit."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import service as accounts
from app.accounts.models import User
from app.chat import public as chat
from app.core.clock import now
from app.core.dates import WEEKDAYS
from app.core.db import lock_user
from app.domains.outreach.judge import Material, Remark, judge
from app.domains.outreach.models import OutreachLook
from app.kernel import notices
from app.kernel.domain import Asking, Chore, Domain, Kit
from app.llm.model import ModelError

# Yesterday's interview is for noon, tomorrow's exam and today's appointment for the evening.
LOOKS = {"noon": (time(12), time(17)), "evening": (time(19), time(21))}
# Not while the user is busy with the assistant anyway.
QUIET = timedelta(hours=2)
# A day that is longer, on a journey to the west, does not make it two.
BETWEEN = timedelta(hours=12)
# Every one without an answer makes the pause before the next a day longer, and after so many
# there is none until the user is back.
GIVEN_UP = 5
REMEMBERED, AHEAD, TOLD = timedelta(days=30), timedelta(days=14), timedelta(hours=48)
LOOKED_THROUGH, TALK, TALK_DAYS, WORDS = 100, 12, timedelta(days=4), 300


@dataclass(frozen=True)
class _Now:
    """A look that is due."""

    day: date
    look: str


def domain() -> Domain:
    return Domain("outreach", chores=chores)


def chores(kit: Kit) -> Sequence[Chore]:
    async def look(user_id: UUID) -> None:
        gathered = await kit.db.run(lambda s: _gather(s, kit, user_id))
        if gathered is None:
            return
        due, material = gathered
        try:
            remark = await judge(kit.model, material)
        except ModelError as error:
            if not error.its_own:
                raise  # Not to be reached just now. It is tried again as long as the look lasts.
            remark = None
        except ValidationError:
            remark = None
        if await kit.db.run(lambda s: write(s, user_id, due, remark)):
            kit.hub.tell(user_id)

    def due(session: Session, at: datetime) -> list[UUID]:
        return [user.id for user in accounts.with_phone(session) if may(session, user, at)]

    return [Chore("outreach", due, look, every=60.0)]


def may(session: Session, user: User, at: datetime) -> _Now | None:
    """All the rules about when. Asked before the model is, and again before anything is sent."""
    local = at.astimezone(ZoneInfo(user.timezone))
    look = next((n for n, (begins, ends) in LOOKS.items() if begins <= local.time() < ends), None)
    said = chat.last_said(session, user.id)
    if look is None or said is None or at - said < QUIET:
        return None
    if session.get(OutreachLook, (user.id, local.date(), look)):
        return None
    sent = _sent(session, user.id, min(said, at - BETWEEN))
    unanswered = sum(one.at > said for one in sent)
    if unanswered >= GIVEN_UP:
        return None
    pause = timedelta(days=1 + unanswered)
    if sent and (local.date() - sent[0].day < pause or at - sent[0].at < BETWEEN):
        return None
    return _Now(local.date(), look)


def write(session: Session, user_id: UUID, due: _Now, remark: Remark | None) -> bool:
    """True when something was said. Nothing is stored when the time for it has passed: the
    user has written meanwhile, or the evening is over."""
    lock_user(session, user_id)
    user = session.get(User, user_id)
    at = now()
    if user is None or not accounts.has_phone(session, user_id) or may(session, user, at) != due:
        return False
    look = OutreachLook(user_id=user_id, day=due.day, look=due.look, at=at)
    session.add(look)
    if remark is None:
        return False
    look.about, look.text = remark.about, remark.text
    key = f"outreach:{due.day}"
    return chat.post(session, user_id, key=key, origin="outreach", text=remark.text)


def _sent(session: Session, user_id: UUID, since: datetime) -> Sequence[OutreachLook]:
    """What was said, the latest first."""
    return session.scalars(
        select(OutreachLook)
        .where(OutreachLook.user_id == user_id, OutreachLook.text.is_not(None))
        .where(OutreachLook.at >= since)
        .order_by(OutreachLook.at.desc())
    ).all()


def _gather(session: Session, kit: Kit, user_id: UUID) -> tuple[_Now, Material] | None:
    user, at = session.get(User, user_id), now()
    if user is None or (due := may(session, user, at)) is None:
        return None
    zone = ZoneInfo(user.timezone)
    ahead = kit.agenda(session, user_id, due.day + timedelta(days=1), due.day + AHEAD)
    # What tasks wrote would crowd out the user's own words, and says nothing about the user.
    recent = [
        exchange
        for exchange in chat.exchanges(session, user_id, limit=LOOKED_THROUGH)
        if exchange.question and at - exchange.at < TALK_DAYS
    ][-TALK:]
    talk = [
        (by_user, f"{_day(exchange.at, zone)} {text[:WORDS]}")
        for exchange in recent
        for by_user, text in ((True, exchange.question), (False, exchange.answer))
        if text
    ]
    return due, Material(
        now=f"{at.astimezone(zone).year}年{_day(at, zone)}",
        known=kit.briefs(session, Asking(user_id, user.timezone, at), "outreach"),
        ahead=[f"{_in_days(one.day, due.day)}：{one.text}" for one in ahead],
        told=[
            f"{_day(one.created_at, zone)} {one.title} {one.body[:WORDS]}".strip()
            for one in notices.since(session, user_id, at - TOLD)
        ],
        talk=talk,
        before=[
            f"{_day(one.at, zone)} 说的是“{one.about}”：{one.text}"
            for one in _sent(session, user_id, at - REMEMBERED)
        ],
    )


def _day(at: datetime, zone: ZoneInfo) -> str:
    local = at.astimezone(zone)
    return f"{local.month}月{local.day}日 星期{WEEKDAYS[local.weekday()]} {local:%H:%M}"


def _in_days(day: date, today: date) -> str:
    return f"{day.month}月{day.day}日（{(day - today).days}天后，星期{WEEKDAYS[day.weekday()]}）"
