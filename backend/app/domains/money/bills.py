"""Takes a bill of WeChat Pay or Alipay into the book.

Most of what is in it may be in the book already: told in the chat, by the phone, or by another
bill. So all lines are matched first, the closest first, and only what is left makes new
entries. Each line is kept, as one of the places its entry comes from; also what does not
count, with the reason: a refund may come in another bill than what it is for."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.text import one_line
from app.domains.money.bill_files import Row, Sheet
from app.domains.money.bill_rules import is_refund, meant, words_of
from app.domains.money.book import category_for, state, zone_of
from app.domains.money.imports import called
from app.domains.money.lines import (
    found_again,
    from_phone,
    in_bills,
    link_refunds,
    paid_back,
    remembered,
    these,
    was_paid,
)
from app.domains.money.models import CHINA, OUT, PAYEE, TEXT, Bill, Entry, PaymentNotice
from app.domains.money.notices import TWICE
from app.domains.money.same import PAID_BACK, SOON, fits, near, same_payment
from app.domains.money.words import learned, ruled
from app.kernel.changes import Change, record

DAY = timedelta(days=1)
LEFT_OUT = {"own": "自己账户之间转的", "closed": "没付成或者全退了的"}


@dataclass(eq=False)
class Line:
    """One payment in a bill, on its way into the book."""

    key: str
    at: datetime
    cents: int
    kind: str
    category: str | None
    left_out: str | None
    person: bool
    payee: str | None
    words: str
    item: str | None
    order_no: str
    shop_order: str
    # Of a refund: the key of what was bought.
    refund_of: str | None = None
    paid: bool = True
    # The same in earlier bills. When those are in the book, so is this.
    earlier: Sequence[PaymentNotice] = ()
    # What it turned out to be, and what the phone told of it.
    entry: Entry | None = None
    told: Sequence[PaymentNotice] = ()
    filled: dict[str, Any] = field(default_factory=dict)

    @property
    def day(self) -> date:
        return self.at.astimezone(CHINA).date()

    @property
    def out(self) -> bool:
        return self.kind in OUT

    @property
    def refund(self) -> bool:
        return self.kind == "refund"

    @property
    def booked(self) -> int | None:
        return next((one.entry_id for one in self.earlier if one.entry_id), None)

    @property
    def open(self) -> bool:
        """Whether it belongs in the book, and nothing there was found to be it."""
        return self.paid and self.entry is None and not self.booked

    def kept(self, bill: Bill) -> PaymentNotice:
        return PaymentNotice(
            user_id=bill.user_id,
            bill_id=bill.id,
            key=self.key,
            app=bill.app,
            cents=self.cents,
            out=self.out,
            at=self.at,
            payee=self.payee,
            words=self.words,
            kind=self.kind,
            category=self.category,
            item=self.item,
            order_no=self.order_no or None,
            shop_order=self.shop_order or None,
            refund_of=self.refund_of,
            left_out=self.left_out,
            person=self.person,
            filled=self.filled or None,
            entry_id=self.entry.id if self.entry else self.booked,
        )


def _again(earlier: Sequence[PaymentNotice]) -> Line:
    """A line that was left out when it came, and does not belong left out any longer."""
    one = earlier[0]
    return Line(
        one.key, one.at, one.cents, one.kind, one.category, one.left_out, True, one.payee,
        one.words, one.item, one.order_no or "", one.shop_order or "", earlier=earlier,
    )  # fmt: skip


def _lines(sheet: Sheet) -> list[Line]:
    lines, seen = [], Counter()
    for row in sheet.rows:
        if not row.cents:
            continue
        what = meant(sheet.app, row)
        key = _key(sheet.app, row)
        seen[key] += 1
        lines.append(
            Line(
                f"bill:{key}:{seen[key]}",
                row.at,
                what.cents or row.cents,
                what.kind,
                what.category,
                what.left_out,
                what.person,
                # Red packets may name nobody, and some shops only what was bought.
                one_line(row.payee, PAYEE) or one_line(row.item or row.type, PAYEE),
                one_line(row.type, 20),
                one_line(words_of(row), TEXT) or None,
                one_line(row.order, 64),
                one_line(row.shop_order, 64),
            )
        )
    return lines


def _key(app: str, row: Row) -> str:
    """The same in every bill that has this payment, whatever has become of it since."""
    if row.order:
        # Several refunds may share the number of what they are for.
        about = [row.order, row.cents, row.at if is_refund(app, row) else ""]
    else:
        about = [row.at, row.cents, row.way, row.payee, row.item]
    return sha256("\n".join(map(str, [app, *about])).encode()).hexdigest()[:32]


def take_in(session: Session, user_id: UUID, sheet: Sheet, name: str = "") -> Change | None:
    """`name`: what the file is called. None when an earlier bill has all of it. The transaction
    has to hold the user's lock."""
    lines = _lines(sheet)
    link_refunds(session, user_id, sheet.app, lines)
    revived = _what_was(session, user_id, lines)
    # Of nothing in it there is anything new to say.
    old = all(
        any(one.left_out == line.left_out or one.left_out is None for one in line.earlier)
        and (line.booked or not line.paid)
        for line in lines
    )
    if old and not revived and _covered(session, user_id, sheet):
        return None
    bill = Bill(
        user_id=user_id,
        app=sheet.app,
        name=one_line(name, 100) or None,
        first=sheet.first,
        last=sheet.last,
        until=max(row.at for row in sheet.rows),
    )
    session.add(bill)
    session.flush()
    unmatched = _match_phone(session, bill, lines)
    for line in revived:  # In the time of the bill it came in.
        _match_phone(session, session.get_one(Bill, line.earlier[0].bill_id), [line])
    both = [*lines, *revived]
    said = _match_said(session, bill, [line for line in both if line.open])
    maybe = _perhaps(session, bill, [line for line in both if line.open], said)
    had = sum(bool(line.entry or line.booked) for line in lines)
    new = sum(line.open for line in lines)
    left = Counter(line.left_out for line in lines if not (line.paid or line.entry or line.booked))
    left["closed"] += len(sheet.rows) - len(lines)
    _write(session, bill, lines, revived, maybe)
    words = _in_words(bill, new, had, len(revived), len(maybe), left, unmatched)
    # The memory is not to be filled with where somebody has lunch.
    return record(
        session,
        user_id,
        None,
        "money.imported",
        f"bill:{bill.id}",
        words,
        {"bill": bill.id},
        news=False,
    )


def _covered(session: Session, user_id: UUID, sheet: Sheet) -> bool:
    found = select(Bill.id).where(
        Bill.user_id == user_id,
        Bill.app == sheet.app,
        Bill.first <= sheet.first,
        Bill.last >= sheet.last,
    )
    return session.scalar(found.limit(1)) is not None


# --- what is in the book already ---


def _what_was(session: Session, user_id: UUID, lines: list[Line]) -> list[Line]:
    """Finds for each line what is known of it: from another bill, from the phone, or because
    this bill was here before. Returned are lines of other bills that a refund in this one shows
    to have been paid after all."""
    keys = {line.key for line in lines}
    bought = {line.refund_of for line in lines if line.refund_of}
    back = bought | paid_back(session, user_id, keys)
    earlier = defaultdict(list)
    every = in_bills(user_id).where(PaymentNotice.key == these(keys | bought))
    for one in session.scalars(every.order_by(PaymentNotice.id)):
        earlier[one.key].append(one)
    was = remembered(session, user_id, keys | bought)
    told = {}
    for one in session.scalars(from_phone(user_id, keys).order_by(PaymentNotice.id)):
        told.setdefault(one.line_key, one)
    revived = [
        _again(earlier[key])
        for key in sorted(bought - keys)
        if earlier[key] and earlier[key][0].left_out == "closed"
    ]
    for line in (*lines, *revived):
        line.earlier = earlier.get(line.key, ())
        line.paid = was_paid(line.left_out, line.key in back)
        if line.booked:
            continue
        line.entry = was.get(line.key)
        if one := told.get(line.key):
            line.told = [one]
            line.entry = session.get(Entry, one.entry_id) if one.entry_id else None
    return [line for line in revived if not line.booked]


def _pairs[T](
    lines: Iterable[Line],
    others: Iterable[T],
    place: Callable[[T], tuple[bool, int, date]],
    days: range,
    apart: Callable[[Line, T], Any],
) -> Iterator[tuple[Line, T]]:
    """Each line and each other at most once, the closest first. `place`: which way, how much
    and on what day, for only those are compared that can fit."""
    there = defaultdict(list)
    for number, other in enumerate(others):
        there[place(other)].append((number, other))
    found = [
        (how, first, second, line, other)
        for first, line in enumerate(lines)
        for step in days
        for second, other in there[line.out, line.cents, line.day + step * DAY]
        if (how := apart(line, other)) is not None
    ]
    seen_lines, seen_others = set(), set()
    for _, first, second, line, other in sorted(found, key=lambda one: one[:3]):
        if first not in seen_lines and second not in seen_others:
            seen_lines.add(first)
            seen_others.add(second)
            yield line, other


def _payments(notices: Iterable[PaymentNotice]) -> list[list[PaymentNotice]]:
    """What the phone told of one payment, once or twice."""
    payments: list[list[PaymentNotice]] = []
    for notice in notices:
        for told in reversed(payments[-5:]):
            if (
                (told[0].entry_id, told[0].cents, told[0].out)
                == (notice.entry_id, notice.cents, notice.out)
                and notice.at - told[0].at <= TWICE
                and notice.words not in {one.words for one in told}
            ):
                told.append(notice)
                break
        else:
            payments.append([notice])
    return payments


def _match_phone(session: Session, bill: Bill, lines: list[Line]) -> int:
    """How many payments the phone told of in this time and the bill does not have."""
    begins = datetime.combine(bill.first, time(), CHINA)
    found = select(PaymentNotice).where(
        PaymentNotice.user_id == bill.user_id,
        PaymentNotice.app == bill.app,
        PaymentNotice.bill_id.is_(None),
        PaymentNotice.line_key.is_(None),
        PaymentNotice.at.between(begins - SOON, bill.until + PAID_BACK),
    )
    payments = _payments(session.scalars(found.order_by(PaymentNotice.at, PaymentNotice.id)))
    ids = {told[0].entry_id for told in payments if told[0].entry_id}
    # Loaded together; asked for one by one below.
    kept = session.scalars(select(Entry).where(Entry.id.in_(ids))).all() if ids else []
    gone = {entry.id for entry in kept if entry.ended_at}

    def place(told: list[PaymentNotice]) -> tuple[bool, int, date]:
        return told[0].out, told[0].cents, told[0].at.astimezone(CHINA).date()

    def apart(line: Line, told: list[PaymentNotice]) -> Any:
        closed = line.left_out == "closed" and not line.paid
        return same_payment(line, closed, bill, told[0], told[0].entry_id in gone)

    unknown = [line for line in lines if not (line.entry or line.told or line.booked)]
    matched = set()
    for line, told in _pairs(unknown, payments, place, range(-1, PAID_BACK.days + 1), apart):
        line.told = told
        line.entry = session.get(Entry, told[0].entry_id) if told[0].entry_id else None
        matched.add(told[0].id)
    spent = {entry.id for entry in kept if not entry.ended_at and entry.kind == "spent"}
    return sum(
        told[0].id not in matched
        and told[0].entry_id in spent
        and begins <= told[0].at <= bill.until
        for told in payments
    )


def _match_said(session: Session, bill: Bill, lines: list[Line]) -> list[Entry]:
    """What the user told of and no notice did; returned is what no line fits."""
    if not lines:
        return []
    zone = zone_of(session, bill.user_id)
    first, last = min(line.day for line in lines), max(line.day for line in lines)
    said = session.scalars(
        select(Entry)
        .where(Entry.user_id == bill.user_id, Entry.ended_at.is_(None), Entry.at.is_(None))
        # Of those with lines it is known which payment they are.
        .where(Entry.lines.is_(None))
        .where(Entry.day.between(first - DAY, last + DAY))
        .order_by(Entry.id)
    ).all()

    def place(entry: Entry) -> tuple[bool, int, date]:
        return entry.kind in OUT, entry.cents, entry.day

    def apart(line: Line, entry: Entry) -> timedelta | None:
        fit = fits(entry.day, entry.created_at, line.at, zone)
        return abs(entry.created_at - line.at) if fit else None

    for line, entry in _pairs(lines, said, place, range(-1, 2), apart):
        line.entry = entry
    taken = {line.entry for line in lines}
    return [entry for entry in said if entry not in taken]


def _perhaps(
    session: Session, bill: Bill, lines: list[Line], said: list[Entry]
) -> dict[Line, Entry]:
    """What may be the same: said with a round amount, or of the evening before."""
    zone = zone_of(session, bill.user_id)
    asked = select(Entry.maybe).where(Entry.maybe.in_([entry.id for entry in said]))
    taken = set(session.scalars(asked.where(Entry.ended_at.is_(None)))) if said else set()
    by_day = defaultdict(list)
    for entry in said:
        by_day[entry.day].append(entry)
    maybe = {}
    for line in lines:
        for entry in (one for step in (0, -1, 1) for one in by_day[line.day + step * DAY]):
            if entry.id in taken or (entry.kind in OUT) != line.out:
                continue
            rounded = near(entry.cents, line.cents) and fits(
                entry.day, entry.created_at, line.at, zone
            )
            if entry.cents == line.cents or rounded:
                maybe[line] = entry
                taken.add(entry.id)
                break
    return maybe


# --- writing ---


def _write(
    session: Session,
    bill: Bill,
    lines: list[Line],
    revived: list[Line],
    maybe: dict[Line, Entry],
) -> None:
    known, rules = learned(session, bill.user_id), ruled(session, bill.user_id)
    by_key = {line.key: line for line in (*lines, *revived)}
    # Refunds last: they are for the same as what was bought.
    for line in sorted(by_key.values(), key=lambda line: line.refund):
        if line.booked:
            continue
        if line.refund:
            line.category = _bought_for(session, by_key, bill, line)
        # What a person gets is each time for another thing, unless the user says that it is not.
        taught = rules.get(line.payee) if line.person else known.get(line.payee)
        line.category = category_for(line.kind, taught or line.category)
        if line.entry is not None:
            if line.entry.ended_at is None:
                line.filled = _fill_in(line.entry, line)
                line.category = line.entry.category
        elif line.paid:
            line.entry = Entry(
                user_id=bill.user_id,
                day=line.day,
                cents=line.cents,
                kind=line.kind,
                category=line.category,
                at=line.at,
                payee=line.payee,
                maybe=maybe[line].id if line in maybe else None,
            )
            session.add(line.entry)
    session.flush()
    session.add_all(line.kept(bill) for line in lines)
    for line in revived:
        line.earlier[0].filled = line.filled or None
    for line in by_key.values():
        for one in line.told:
            one.line_key = line.key
        for one in (*line.earlier, *line.told):
            one.entry_id = line.entry.id if line.entry else one.entry_id
    # A refund that came before what it is for, and did not know what that was.
    of_these = in_bills(bill.user_id, besides=bill).where(PaymentNotice.entry_id.is_not(None))
    for one in session.scalars(of_these.where(PaymentNotice.refund_of == these(by_key))):
        back = session.get_one(Entry, one.entry_id)
        back.category = back.category or category_for(back.kind, by_key[one.refund_of].category)
    session.flush()


def _bought_for(session: Session, by_key: dict[str, Line], bill: Bill, refund: Line) -> str | None:
    """The category of what was paid back."""
    if refund.refund_of is None:
        return None
    if (line := by_key.get(refund.refund_of)) and not line.booked:
        return line.category
    rows = in_bills(bill.user_id).where(PaymentNotice.key == refund.refund_of)
    row = session.scalars(rows.order_by(PaymentNotice.entry_id.nulls_last()).limit(1)).first()
    entry = session.get(Entry, row.entry_id) if row and row.entry_id else None
    return entry.category if entry else row and row.category


def _fill_in(entry: Entry, line: Line) -> dict[str, Any]:
    """What the bill knows better than what was there: the old value and the new one of each."""
    before = state(entry)
    found_again(entry, line.key)
    if not entry.paid:
        entry.at, entry.day, entry.payee = line.at, line.day, line.payee
    entry.payee = entry.payee or line.payee
    plain = ("spent", "received")  # What a notification is as long as nobody says otherwise.
    if entry.text is None and entry.kind in plain and line.kind not in plain:
        entry.kind = line.kind
    entry.category = category_for(entry.kind, entry.category or line.category)
    after = state(entry)
    return {key: [old, after[key]] for key, old in before.items() if after[key] != old}


def _in_words(
    bill: Bill,
    new: int,
    had: int,
    revived: int,
    maybe: int,
    left: Counter[str],
    unmatched: int,
) -> str:
    first = f"新记 {new} 笔" if new else "没有新的要记"
    if had:
        first += f"，{had} 笔账上已经有了"
    said = [f"导入了{called(bill)}：{first}"]
    if revived:
        said.append(f"以前的账单里有 {revived} 笔当时没有记，现在看到了它们的退款，补记上了")
    if maybe:
        said.append(f"其中 {maybe} 笔可能和你说过的是同一笔，先没算进合计")
    if left := {why: count for why, count in left.items() if count}:
        reasons = "，".join(f"{LEFT_OUT[why]} {count} 笔" for why, count in left.items())
        said.append(f"没有记 {sum(left.values())} 笔：{reasons}")
    if unmatched:
        said.append(f"手机记过的 {unmatched} 笔账单里没有，看看是不是多记了")
    return "。".join(said)
