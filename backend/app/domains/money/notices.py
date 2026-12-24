"""Payments the phone read from the notifications of payment apps, as they come in."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, aliased

from app.core.text import one_line
from app.domains.money.book import zone_of
from app.domains.money.lines import found_again, from_phone, in_bills
from app.domains.money.models import PAYEE, Bill, Entry, PaymentNotice
from app.domains.money.same import FAR, PAID_BACK, SOON, fits, live, near, same_payment
from app.domains.money.words import told_by

TWICE = timedelta(seconds=90)
# So long after an order it may still be paid.
LATE = timedelta(hours=1)


@dataclass(frozen=True)
class Told:
    """A notice as the phone sends it."""

    key: str
    app: str
    cents: int
    out: bool
    at: datetime
    payee: str | None
    words: str


def notice(session: Session, user_id: UUID, told: Told) -> tuple[Entry | None, bool]:
    """The entry of this payment, and whether the notice was new. There is no receipt: the
    notice itself is kept, and what the user pays is no news for the other domains."""
    known = session.scalar(
        select(PaymentNotice).where(
            PaymentNotice.user_id == user_id,
            PaymentNotice.key == told.key,
            PaymentNotice.bill_id.is_(None),
        )
    )
    if known is not None:
        # Also when the user removed the entry since: it does not come back.
        entry = session.get(Entry, known.entry_id) if known.entry_id else None
        return (entry if entry and entry.ended_at is None else None), False
    # The name is written by strangers, and the model reads it.
    told = replace(told, payee=one_line(told.payee, PAYEE) or None)
    row = PaymentNotice(user_id=user_id, **asdict(told))
    line = None
    if twin := _twin(session, row):
        row.entry_id, row.line_key = twin.entry_id, twin.line_key
    elif line := _in_a_bill(session, row):
        row.entry_id, row.line_key = line.entry_id, line.key
    # What the bill calls closed was paid after all, if the phone tells of it.
    if twin or (line and not _closed(line)):
        session.add(row)
        session.flush()
        entry = session.get(Entry, row.entry_id) if row.entry_id else None
        return (entry if entry and entry.ended_at is None else None), True
    zone = zone_of(session, user_id)
    kept = _was_in_a_bill(session, row)
    if kept and kept[0][0] <= SOON:
        _, row.line_key, entry = kept[0]
        found_again(entry, row.line_key)
        if not entry.paid:
            day = row.at.astimezone(zone).date()
            entry.at, entry.payee, entry.day = row.at, entry.payee or row.payee, day
    else:
        entry = _said_already(session, row)
    if entry is None:
        kind, category = told_by(session, row)
        category = category or (line and line.category)
        entry = Entry(
            user_id=user_id,
            day=told.at.astimezone(zone).date(),
            cents=told.cents,
            kind=kind,
            category=category,
            at=told.at,
            payee=told.payee or (line and line.payee),
        )
        # Some minutes away it may be the same, or the next coffee.
        entry.maybe = kept[0][2].id if kept else _perhaps(session, entry, zone)
        session.add(entry)
        session.flush()
    row.entry_id = entry.id
    session.add(row)
    if line:
        same = in_bills(user_id).where(PaymentNotice.key == line.key)
        for one in session.scalars(same):
            one.entry_id = entry.id
    session.flush()
    return entry, True


def _in_a_bill(session: Session, row: PaymentNotice) -> PaymentNotice | None:
    """The line of a bill that told of this payment before the phone did."""
    phone = aliased(PaymentNotice)
    found = session.execute(
        select(PaymentNotice, Bill)
        .join(Bill, Bill.id == PaymentNotice.bill_id)
        .where(
            PaymentNotice.user_id == row.user_id,
            PaymentNotice.app == row.app,
            PaymentNotice.cents == row.cents,
            PaymentNotice.out == row.out,
            PaymentNotice.at.between(row.at - PAID_BACK, row.at + FAR),
            ~exists().where(phone.user_id == row.user_id, phone.line_key == PaymentNotice.key),
        )
    ).all()
    fits = [
        (how, line.id, line)
        for line, bill in found
        if (how := same_payment(line, _closed(line), bill, row))
    ]
    return min(fits)[-1] if fits else None


def _closed(line: PaymentNotice) -> bool:
    return line.left_out == "closed" and line.entry_id is None


def _was_in_a_bill(session: Session, row: PaymentNotice) -> list[tuple[timedelta, str, Entry]]:
    """What stayed in the book when the bill that may have told of this payment was taken out,
    with the key of the line, the closest first."""
    kept = live(row.user_id, "spent" if row.out else "received").where(Entry.lines.is_not(None))
    fits = [
        (abs(datetime.fromisoformat(line["at"]) - row.at), entry.id, key, entry)
        for entry in session.scalars(kept)
        for key, line in entry.lines.items()
        if (line["app"], line["cents"]) == (row.app, row.cents)
    ]
    fits = [one for one in fits if one[0] <= LATE]
    known = session.scalars(from_phone(row.user_id, {key for _, _, key, _ in fits}))
    taken = {one.line_key for one in known} if fits else set()
    return [(gap, key, entry) for gap, _, key, entry in sorted(fits) if key not in taken]


def _twin(session: Session, row: PaymentNotice) -> PaymentNotice | None:
    """One payment is sometimes told of twice, in other words: 已支付 and 付款成功. The same
    words twice are two payments."""
    found = session.scalars(
        select(PaymentNotice)
        .where(
            PaymentNotice.user_id == row.user_id,
            PaymentNotice.app == row.app,
            PaymentNotice.cents == row.cents,
            PaymentNotice.out == row.out,
            PaymentNotice.at.between(row.at - TWICE, row.at + TWICE),
            # The names in a bill are written otherwise.
            PaymentNotice.bill_id.is_(None),
        )
        .order_by(PaymentNotice.id)
    ).all()
    by_entry: dict[tuple[int | None, ...], list[PaymentNotice]] = {}
    for other in found:
        by_entry.setdefault((other.entry_id, other.line_key), []).append(other)
    for others in by_entry.values():
        words = {other.words for other in others}
        payees = {other.payee for other in others if other.payee}
        if row.words not in words and (not row.payee or not payees or row.payee in payees):
            return others[0]
    return None


def _said_already(session: Session, row: PaymentNotice) -> Entry | None:
    zone = zone_of(session, row.user_id)
    day = row.at.astimezone(zone).date()
    found = session.scalars(
        live(row.user_id, "spent" if row.out else "received")
        # Of those with lines it is known which payment they are.
        .where(Entry.cents == row.cents, Entry.at.is_(None), Entry.lines.is_(None))
        .where(Entry.day.between(day, day + timedelta(days=1)))
    )
    for entry in sorted(found, key=lambda entry: abs(entry.created_at - row.at)):
        if fits(entry.day, entry.created_at, row.at, zone):
            entry.at, entry.payee, entry.day = row.at, row.payee, day
            return entry
    return None


def _perhaps(session: Session, new: Entry, zone: ZoneInfo) -> int | None:
    """What the user said with a round amount, if no other notice waits for it already."""
    found = session.scalars(
        live(new.user_id, new.kind)
        .where(Entry.at.is_(None), Entry.day.between(new.day, new.day + timedelta(days=1)))
        .where(Entry.lines.is_(None))
        .order_by(Entry.id)
    ).all()
    waits = select(Entry.maybe).where(Entry.maybe.in_([entry.id for entry in found]))
    taken = set(session.scalars(waits.where(Entry.ended_at.is_(None))))
    for entry in found:
        if (
            entry.id not in taken
            and near(entry.cents, new.cents)
            and fits(entry.day, entry.created_at, new.at, zone)
        ):
            return entry.id
    return None
