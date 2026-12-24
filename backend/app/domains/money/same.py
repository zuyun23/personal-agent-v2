"""Which of the things told are one payment. The rules are the same whichever came first."""

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.money.models import CHINA, IN, OUT, Bill, Entry, PaymentNotice

# Said a moment before the notice says it happened; an hour before is another payment.
SAID_BEFORE = timedelta(minutes=5)
# Said after midnight of what was paid before it.
SAID_AFTER = timedelta(hours=6)
NEAR = 0.1
# Between what a bill gives as the time of a payment and when the phone told of it.
SOON = timedelta(minutes=5)
FAR = timedelta(days=1)
# A refund is on its way for days.
PAID_BACK = timedelta(days=7)


class ALine(Protocol):
    """A line of a bill, before it is kept or after."""

    at: datetime
    kind: str


def day_of(notice: PaymentNotice, zone: ZoneInfo) -> date:
    """As the bill has it, or where the user is."""
    return notice.at.astimezone(CHINA if notice.bill_id else zone).date()


def fits(entry_day: date, said: datetime, paid: datetime, zone: ZoneInfo) -> bool:
    """Whether what was said at a moment, about a day, can be the payment made at another. The
    one rule for both, whichever came first. The day may be meant where the user is, or be the
    one in China, as a bill has it."""

    def fit(where: ZoneInfo) -> bool:
        if paid.astimezone(where).date() == entry_day and said >= paid - SAID_BEFORE:
            return True
        today = said.astimezone(where).date()
        return entry_day == today and timedelta(0) <= said - paid <= SAID_AFTER

    return fit(zone) or fit(CHINA)


def near(said: int, paid: int) -> bool:
    """People round: 30 for 28.50. Whoever says 28.50 means it."""
    return said % 100 == 0 and said != paid and abs(said - paid) <= NEAR * max(said, paid)


def same_payment(
    line: ALine,
    closed: bool,
    bill: Bill,
    told: PaymentNotice,
    gone: bool = False,
) -> tuple[bool, bool, bool, timedelta] | None:
    """Whether a line of a bill and a notification of the same app and amount can be of one
    payment: how good a match it is, less is better, or None. A bill has every payment of its
    time, so there even one hours away is the same rather than another one. `closed`: the line
    looks as if it was never paid. `gone`: the user removed what the notification had made."""
    gap = told.at - line.at
    begins = datetime.combine(bill.first, time(), CHINA)
    fit = (
        abs(gap) <= SOON
        or (abs(gap) <= FAR and begins <= told.at <= bill.until)
        or (line.kind == "refund" and "退" in told.words and timedelta(0) <= gap <= PAID_BACK)
    )
    far = abs(gap) > SOON
    # At the very time the phone knows better than the bill, but only then.
    return (gone, far, closed, abs(gap)) if fit and not (closed and far) else None


def same_way(kind: str) -> tuple[str, ...]:
    return OUT if kind in OUT else IN


def waiting(session: Session, entries: Iterable[Entry]) -> dict[int, Entry]:
    """Those that do not count yet, because each may be the same as another one, with that one.
    Looked up afresh each time: when the other one is gone, or has found its own notice, there
    is nothing left to wait for."""
    asked = [entry for entry in entries if entry.maybe and entry.ended_at is None]
    if not asked:
        return {}
    ids = {entry.maybe for entry in asked}
    found = session.scalars(select(Entry).where(Entry.id.in_(ids), Entry.ended_at.is_(None)))
    others = {other.id: other for other in found if not other.paid}
    return {
        entry.id: other
        for entry in asked
        if (other := others.get(entry.maybe))
        and (other.cents == entry.cents or near(other.cents, entry.cents))
        and entry.kind in same_way(other.kind)
        and abs(other.day - entry.day) <= timedelta(days=1)
    }


def live(user_id: UUID, kind: str):
    return select(Entry).where(
        Entry.user_id == user_id, Entry.ended_at.is_(None), Entry.kind.in_(same_way(kind))
    )
