"""The bills that were taken in: which they are, what of the book comes from where, and taking
one of them out again."""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.errors import NotDone
from app.domains.money.bill_files import NAMES
from app.domains.money.book import put_back, state
from app.domains.money.lines import from_phone, in_bills, paid_back, these, these_ids, was_paid
from app.domains.money.models import CHINA, Bill, Entry, PaymentNotice
from app.kernel.changes import Change


def days(bill: Bill) -> str:
    def named(day: date) -> str:
        year = "" if day.year == now().astimezone(CHINA).year else f"{day.year}年"
        return f"{year}{day.month}月{day.day}日"

    return f"{named(bill.first)}到{named(bill.last)}"


def called(bill: Bill) -> str:
    return f"{NAMES[bill.app]}账单（{days(bill)}）"


def kept(session: Session, user_id: UUID) -> list[dict[str, Any]]:
    """The bills there are, the latest first."""
    lines = func.count(PaymentNotice.id), func.count(PaymentNotice.entry_id)
    found = session.execute(
        select(Bill, *lines)
        .outerjoin(PaymentNotice, PaymentNotice.bill_id == Bill.id)
        .where(Bill.user_id == user_id)
        .group_by(Bill.id)
        .order_by(Bill.id.desc())
    )
    return [
        {
            "id": bill.id,
            "called": called(bill),
            "name": bill.name,
            "lines": count,
            "in_the_book": booked,
        }
        for bill, count, booked in found
    ]


def sources(session: Session, entries: Sequence[Entry]) -> dict[int, dict[str, Any]]:
    """Where each entry comes from, and what the bill says was bought."""
    found = session.execute(
        select(PaymentNotice, Bill)
        .outerjoin(Bill, Bill.id == PaymentNotice.bill_id)
        .where(PaymentNotice.entry_id == these_ids(entry.id for entry in entries))
        .order_by(PaymentNotice.id)
    ).all()
    told = defaultdict(list)
    for notice, bill in found:
        told[notice.entry_id].append((notice, bill))
    shown = {}
    for entry in entries:
        own = told[entry.id]
        names = [called(bill) for _, bill in own if bill]
        names += ["手机上的付款通知"] if any(bill is None for _, bill in own) else []
        names += ["你说的"] if entry.text else []
        items = (notice.item for notice, _ in own if notice.item and notice.item != entry.payee)
        shown[entry.id] = {"from": list(dict.fromkeys(names)), "item": next(items, None)}
    return shown


# --- taking one out again ---


@dataclass(frozen=True)
class Effects:
    """What becomes of the entries of a bill when it is taken out."""

    # Nothing else tells of these.
    go: list[Entry]
    # Nor of these, but the user changed them since: they stay, unless the user says otherwise.
    changed: list[Entry]
    # The user told of these before the bill did, and they become what they were.
    said: list[Entry]
    # Another bill or the phone tells of these too.
    others: list[Entry]


def by_id(session: Session, user_id: UUID, id: int) -> tuple[Bill, Change]:
    """A bill and its receipt."""
    bill = session.get(Bill, id)
    if bill is None or bill.user_id != user_id:
        raise NotDone("这份账单已经撤销了")
    receipt = select(Change).where(
        Change.user_id == user_id, Change.subject == f"bill:{id}", Change.kind == "money.imported"
    )
    return bill, session.scalars(receipt).one()


@dataclass(frozen=True)
class _Rest:
    """What still tells of the payments of a bill when it is taken out."""

    # The lines of the bill.
    own: Sequence[PaymentNotice]
    # Lines of other bills that by themselves say that nothing was paid.
    lost: Sequence[PaymentNotice]
    # Another line of the same payment, by key.
    same: dict[str, PaymentNotice]
    # The keys of payments that something else tells of, and the entries.
    keys: set[str]
    entries: set[int]


def _without(session: Session, bill: Bill) -> _Rest:
    user_id = bill.user_id
    own = session.scalars(select(PaymentNotice).where(PaymentNotice.bill_id == bill.id)).all()
    # A refund in this bill may be all that says of a line in another one that it was paid.
    keys = {line.key for line in own} | {line.refund_of for line in own if line.refund_of}
    same = session.scalars(in_bills(user_id, bill).where(PaymentNotice.key == these(keys))).all()
    back = paid_back(session, user_id, keys, bill)
    known = {line.key for line in same if was_paid(line.left_out, line.key in back)}
    known |= {told.line_key for told in session.scalars(from_phone(user_id, keys))}
    lost = [line for line in same if line.entry_id and line.key not in known]
    ids = {line.entry_id for line in (*own, *lost) if line.entry_id}
    every = session.scalars(select(PaymentNotice).where(PaymentNotice.entry_id == these_ids(ids)))
    still = {
        one.entry_id
        for one in every
        if one.bill_id != bill.id
        and (one.bill_id is None or one.key not in keys or one.key in known)
    }
    return _Rest(own, lost, {line.key: line for line in same if line.key in known}, known, still)


def effects(session: Session, bill: Bill, change: Change) -> Effects:
    return _effects(session, bill, change, _without(session, bill))


def _effects(session: Session, bill: Bill, change: Change, rest: _Rest) -> Effects:
    ids = {line.entry_id for line in (*rest.own, *rest.lost) if line.entry_id}
    entries = session.scalars(
        select(Entry)
        .where(Entry.id == these_ids(ids), Entry.ended_at.is_(None))
        .order_by(Entry.day.desc(), Entry.id.desc())
    ).all()
    hands = select(Change.subject, Change.id).where(
        Change.user_id == bill.user_id,
        Change.kind.in_(("money.changed", "money.merged")),
        Change.undone_at.is_(None),
    )
    changed: dict[str, int] = {}
    for subject, id in session.execute(hands.order_by(Change.id)):
        changed[subject] = id
    found = Effects([], [], [], [])
    for entry in entries:
        # What the user said may have been changed before there was a bill. Without their words,
        # it came with one, if not with this one.
        since = change.id if entry.text else 0
        if entry.id in rest.entries:
            found.others.append(entry)
        elif changed.get(f"entry:{entry.id}", 0) > since:
            found.changed.append(entry)
        elif entry.text:
            found.said.append(entry)
        else:
            found.go.append(entry)
    return found


def let_go(session: Session, entries: Sequence[Entry], refs: Collection[str]) -> None:
    """Those of the changed ones that the user wants to go along with the bill."""
    for entry in entries:
        if f"e{entry.id}" in refs:
            entry.ended_at = now()
    session.flush()


def undo_imported(session: Session, change: Change) -> None:
    bill = session.get(Bill, change.before["bill"])
    if bill is None:
        raise NotDone("这份账单已经撤销了")
    rest = _without(session, bill)
    found = _effects(session, bill, change, rest)
    for entry in found.go:
        entry.ended_at = now()
    stay = {entry.id: entry for entry in (*found.changed, *found.said, *found.others)}
    going = {entry.id for entry in found.go}
    for line in (*rest.own, *rest.lost):
        if line.entry_id and line.key not in rest.keys and line.entry_id not in going:
            # Also when the user has removed it, which they may take back.
            entry = session.get_one(Entry, line.entry_id)
            told = {"app": line.app, "at": line.at.isoformat(), "cents": line.cents}
            entry.lines = {**(entry.lines or {}), line.key: told}
        if entry := stay.get(line.entry_id):
            if line.filled and (same := rest.same.get(line.key)):
                # That one tells it too, and it goes when that one goes.
                same.filled = same.filled or line.filled
            elif line.filled:
                _empty(entry, line.filled, entry.id in rest.entries)
    for line in rest.lost:
        line.entry_id, line.filled = None, None
    for entry in (*found.changed, *found.said):
        entry.at = None  # The name stays, or nobody would know what it was.
    session.flush()
    session.execute(delete(Bill).where(Bill.id == bill.id))
    # The database has taken its lines along.
    session.expire_all()


def _empty(entry: Entry, filled: dict[str, list[Any]], paid: bool) -> None:
    """Take out again what the bill filled in, but not what was changed once more since."""
    here = state(entry)
    old = {key: was for key, (was, now_) in filled.items() if here[key] == now_}
    if paid and "at" in old:
        # The phone told of what the user had only said: it was paid, then and to them.
        old = {key: was for key, was in old.items() if key not in ("at", "day", "payee")}
    put_back(entry, old)
