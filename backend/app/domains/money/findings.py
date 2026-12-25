"""What the payments show, as long as they do: kept, checked again, and shown.

    the book changed -> asked again, without the model -> held up or not
    a bill came, or a week went by -> the model looks through it all -> new ones

It is off until the user turns it on. The model is asked without holding anything in the
database, and nothing is stored when the book has changed in the meantime."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.core.clock import now
from app.core.db import lock_user
from app.core.errors import NotDone
from app.core.text import one_line
from app.domains.money.book import zone_of
from app.domains.money.models import TEXT, Bill, Finding, Looking, PaymentNotice
from app.domains.money.months import Cover
from app.domains.money.noticing import MOST, Noticed, notice
from app.domains.money.patterns import ASKED, Book, Shown, monthly, shown
from app.domains.money.queries import Read, read
from app.kernel.changes import Change, record
from app.kernel.domain import Asking, Chore, Kit
from app.llm.model import ModelError

log = logging.getLogger(__name__)

# After a bill, or after one was taken out, when nothing more has come for a while; else weekly.
QUIET, WEEK = timedelta(minutes=5), timedelta(days=7)
BACK = timedelta(days=400)
# With fewer payments there is nothing to see in them.
ENOUGH = 30
TRIES = 3
SECONDS = 540
# So many the assistant gets to read.
TOLD = 5
# What is done to a finding does not change the book.
OWN = ("money.confirmed", "money.dropped")
OWN = (*OWN, *(f"{kind}.undone" for kind in OWN))
PERSON = "person"


def looking(session: Session, user_id: UUID) -> Looking:
    found = session.get(Looking, user_id)
    if found is None:
        found = Looking(user_id=user_id)
        session.add(found)
        session.flush()
    return found


def switch(session: Session, user_id: UUID, on: bool) -> None:
    looking(session, user_id).on = on


def is_on(session: Session, user_id: UUID) -> bool:
    here = session.get(Looking, user_id)
    return here is not None and here.on


def _last(session: Session, user_id: UUID) -> tuple[int, int]:
    """The numbers of the last receipt of the book and the last notice."""
    change = select(func.max(Change.id)).where(
        Change.user_id == user_id, Change.kind.like("money.%"), Change.kind.not_in(OWN)
    )
    told = select(func.max(PaymentNotice.id)).where(PaymentNotice.user_id == user_id)
    return session.scalar(change) or 0, session.scalar(told) or 0


def _book(session: Session, user_id: UUID, since_bill: int = 0) -> tuple[Book, Read]:
    today = now().astimezone(zone_of(session, user_id)).date()
    cover = Cover(session, user_id, today)
    first = max(today - BACK, cover.beginning or today)
    found = read(session, user_id, first, today, since_bill)

    def covered(begins: date, ends: date) -> bool:
        # There may be older bills, but those are not looked at.
        return begins >= first and cover.covered(begins, ends)

    return Book(found.payments, first, today, covered), found


# --- checking them again ---


def unchecked(session: Session, at: datetime) -> list[UUID]:
    return [
        one.user_id
        for one in session.scalars(select(Looking).where(Looking.on))
        if (one.checked_change, one.checked_notice) != _last(session, one.user_id)
    ]


def check(session: Session, user_id: UUID) -> None:
    lock_user(session, user_id)
    here = looking(session, user_id)
    last = _last(session, user_id)
    book, found = _book(session, user_id)
    _check(session, user_id, book, found)
    here.checked_change, here.checked_notice = last


def _check(session: Session, user_id: UUID, book: Book, found: Read) -> None:
    people = monthly(found.to_people, book.today)
    known = set()
    for one in _all(session, user_id):
        if one.tool == PERSON:
            known.add(one.asked["payee"])
            seen = people.get(one.asked["payee"])
        else:
            asked = ASKED[one.tool].model_validate(one.asked)
            seen = shown(one.kind, asked, book)
        one.holds = seen is not None
        if seen:
            one.figures, one.entries, one.until = seen.figures, list(seen.payments), seen.until
    for payee, seen in people.items():
        if payee not in known:
            session.add(
                Finding(
                    user_id=user_id,
                    text=f"每个月付给{payee}",
                    kind="fixed",
                    tool=PERSON,
                    asked={"payee": payee},
                    figures=seen.figures,
                    entries=list(seen.payments),
                    until=seen.until,
                )
            )


# --- looking through it all ---


def due(session: Session, at: datetime) -> list[UUID]:
    return [
        one.user_id
        for one in session.scalars(select(Looking).where(Looking.on))
        if _due(session, one, at)
    ]


def _due(session: Session, here: Looking, at: datetime) -> bool:
    last = _last(session, here.user_id)
    if last == (here.change, here.notice):
        return False
    latest = session.scalar(
        select(func.max(Change.created_at)).where(
            Change.user_id == here.user_id, Change.kind.like("money.%")
        )
    )
    if latest is not None and at - latest < QUIET:
        return False
    long_ago = here.looked_at is None or at - here.looked_at >= WEEK
    return long_ago or _bill_since(session, here)


def _bill_since(session: Session, here: Looking) -> bool:
    """Whether a bill came or went since the model looked."""
    undone = aliased(Change)
    came = (Change.kind == "money.imported") | (undone.kind == "money.imported")
    found = session.scalar(
        select(Change.id)
        .outerjoin(
            undone,
            (undone.user_id == Change.user_id)
            & (Change.subject == func.concat("undo:", undone.id)),
        )
        .where(Change.user_id == here.user_id, Change.id > here.change, came)
        .limit(1)
    )
    return found is not None


def chores(kit: Kit) -> Sequence[Chore]:
    async def look(user_id: UUID) -> None:
        def gather(session: Session):
            here = looking(session, user_id)
            if not here.on or not _due(session, here, now()):
                return None
            last = _last(session, user_id)
            old = session.scalar(
                select(func.max(Bill.id)).where(
                    Bill.user_id == user_id, Bill.created_at <= (here.looked_at or now())
                )
            )
            book, found = _book(session, user_id, old or 0)
            asking = Asking(user_id, session.get_one(User, user_id).timezone, now())
            every = _all(session, user_id)
            return (
                last,
                book,
                {
                    "private": found.private,
                    "fresh": found.fresh,
                    "known": [
                        (f"f{one.id}", one.text)
                        for one in every
                        if _open(one, book.today) and one.tool != PERSON
                    ],
                    "dropped": [o.text for o in every if o.dropped_at and o.tool != PERSON],
                    "record": kit.briefs(session, asking, "money").splitlines(),
                },
            )

        gathered = await kit.db.run(gather)
        if gathered is None:
            return
        last, book, material = gathered
        noticed = None
        if len(book.payments) >= ENOUGH:
            try:
                async with asyncio.timeout(SECONDS):
                    noticed = await notice(kit.model, book, **material)
            except Exception as error:
                # No answer, no credit, no connection: that can wait, and nobody is to blame.
                # Anything else would go wrong again, and be paid for each time.
                away = isinstance(error, ModelError) and not error.its_own
                if away or not await kit.db.run(lambda s: _failed(s, user_id, last)):
                    raise
                return
            for text, why in noticed.refused:
                log.info("not borne out: %s, %s", text, why)
        await kit.db.run(lambda s: store(s, user_id, last, noticed))
        kit.hub.tell(user_id)

    async def again(user_id: UUID) -> None:
        await kit.db.run(lambda s: check(s, user_id))
        kit.hub.tell(user_id)

    return [
        Chore("look through the payments", due, look, every=60, limit=SECONDS + 60),
        Chore("check what was noticed", unchecked, again, every=10),
    ]


def _failed(session: Session, user_id: UUID, last: tuple[int, int]) -> bool:
    """Count a failure. True when it is given up until something changes."""
    lock_user(session, user_id)
    here = looking(session, user_id)
    here.failures += 1
    if here.failures < TRIES:
        return False
    here.change, here.notice = last
    here.looked_at, here.failures = now(), 0
    return True


def store(session: Session, user_id: UUID, last: tuple[int, int], noticed: Noticed | None) -> bool:
    """False when the user turned it off meanwhile. When the book changed while the model was
    looking, what it found has to hold in the book as it is now. A bill that came is looked at
    by itself after this: `last` is from before."""
    lock_user(session, user_id)
    here = looking(session, user_id)
    if not here.on:
        return False
    here.change, here.notice = last
    here.looked_at, here.failures = now(), 0
    if noticed is None:
        return True
    book, _ = _book(session, user_id)
    for one in _all(session, user_id):
        gone = f"f{one.id}" not in noticed.keep and one.tool != PERSON
        if gone and not one.confirmed_at and not one.dropped_at:
            session.delete(one)
    session.flush()
    left = MOST - sum(_open(one, book.today) for one in _all(session, user_id))
    texts = {one.text for one in _all(session, user_id)}
    dropped = [one for one in _all(session, user_id) if one.dropped_at]
    for new in noticed.new[: max(left, 0)]:
        seen = shown(new.kind, new.asked, book)
        if new.text in texts or seen is None or any(_same(one, new.kind, seen) for one in dropped):
            continue
        session.add(
            Finding(
                user_id=user_id,
                text=new.text,
                kind=new.kind,
                tool=new.tool,
                asked=new.asked.model_dump(mode="json", exclude_none=True),
                figures=seen.figures,
                entries=list(seen.payments),
                until=seen.until,
            )
        )
    return True


def _same(one: Finding, kind: str, seen: Shown) -> bool:
    """Whether it is what the user wanted to hear no more of, in other words."""
    both = set(one.entries) & set(seen.payments)
    return one.kind == kind and 2 * len(both) > min(len(one.entries), len(seen.payments))


# --- showing them ---


def _all(session: Session, user_id: UUID) -> list[Finding]:
    rows = select(Finding).where(Finding.user_id == user_id).order_by(Finding.id)
    return list(session.scalars(rows))


def _open(one: Finding, today: date) -> bool:
    """Whether it is there to be seen. What the user said themselves stays."""
    if one.dropped_at:
        return False
    return one.confirmed_at is not None or (one.holds and one.until >= today)


def current(session: Session, user_id: UUID, today: date) -> list[Finding]:
    """Those the user confirmed first, the rest by when they were found. Turned off, only those."""
    on = is_on(session, user_id)
    found = [
        one for one in _all(session, user_id) if _open(one, today) and (on or one.confirmed_at)
    ]
    return sorted(found, key=lambda one: one.confirmed_at is None)


def _today(asking: Asking, session: Session) -> date:
    return asking.at.astimezone(zone_of(session, asking.user_id)).date()


def confirmed(session: Session, asking: Asking) -> list[str]:
    """The user's own word, so these are facts."""
    return [
        f"- {one.text}" + (f"：{one.said}" if one.said else "") + f"（{one.figures}）"
        for one in current(session, asking.user_id, _today(asking, session))
        if one.confirmed_at
    ]


def noticed(session: Session, asking: Asking) -> list[str]:
    """What nobody said. Not what goes to a person: that is for the user alone."""
    open_ = current(session, asking.user_id, _today(asking, session))
    mine = [one for one in open_ if not one.confirmed_at and one.tool != PERSON]
    return [f"{one.text}（账单，{one.figures}）" for one in mine[:TOLD]]


# --- what the user does with them ---


def by_ref(session: Session, user_id: UUID, ref: str) -> Finding:
    digits = ref.removeprefix("f")
    one = session.get(Finding, int(digits)) if digits.isdecimal() and len(digits) < 18 else None
    if one is None or one.user_id != user_id or one.dropped_at:
        raise NotDone("这一条已经没有了")
    return one


def confirm(session: Session, one: Finding, said: str | None) -> Change:
    before = {"said": one.said, "confirmed": one.confirmed_at and one.confirmed_at.isoformat()}
    one.confirmed_at = now()
    if said is not None:
        one.said = one_line(said, TEXT) if said.strip() else None
    words = f"确认了：{one.text}" + (f"，{one.said}" if one.said else "")
    return _receipt(session, one, "money.confirmed", words, before)


def drop(session: Session, one: Finding) -> Change:
    one.dropped_at = now()
    return _receipt(session, one, "money.dropped", f"不再留意：{one.text}", {})


def _receipt(session: Session, one: Finding, kind: str, text: str, before: dict) -> Change:
    subject, before = f"finding:{one.id}", {**before, "id": one.id}
    return record(session, one.user_id, None, kind, subject, text, before, news=False)


def undo_confirmed(session: Session, change: Change) -> None:
    one = _of(session, change)
    was = change.before["confirmed"]
    one.confirmed_at = datetime.fromisoformat(was) if was else None
    one.said = change.before["said"]


def undo_dropped(session: Session, change: Change) -> None:
    _of(session, change).dropped_at = None


def _of(session: Session, change: Change) -> Finding:
    one = session.get(Finding, change.before["id"])
    if one is None:
        raise NotDone("这一条已经没有了")
    return one
