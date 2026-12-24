"""The lines of bills that are kept, and what they come to.

A line is kept as its bill has it. Whether its payment belongs in the book follows from all that
tells of it, for the rest may come later, with another bill or from the phone, and go again.
Whatever has one key is one payment: the same line in several bills, and the notifications that
were found to tell of it. All of them point to one entry, or none does."""

from collections.abc import Collection, Iterable

from sqlalchemy import ARRAY, BigInteger, String, Text, any_, literal, select
from sqlalchemy.orm import Session

from app.domains.money.models import Bill, Entry, PaymentNotice

# So much of the number of a refund has to be that of what was bought.
LEAST = 8


def was_paid(left_out: str | None, paid_back: bool) -> bool:
    """Whether money moved. When all of it was paid back, what was bought is called closed, as if
    it had never been paid. Only the refund tells that it was, and then both are in the book."""
    return left_out is None or (left_out == "closed" and paid_back)


def these(values: Iterable[str]):
    """One parameter, however many they are."""
    return any_(literal(list(values), ARRAY(String)))


def these_ids(ids: Iterable[int]):
    return any_(literal(list(ids), ARRAY(BigInteger)))


def in_bills(user_id, besides: Bill | None = None):
    """The lines of all bills, or of all but one."""
    query = select(PaymentNotice).where(
        PaymentNotice.user_id == user_id, PaymentNotice.bill_id.is_not(None)
    )
    return query.where(PaymentNotice.bill_id != besides.id) if besides else query


def from_phone(user_id, keys: Collection[str]):
    return select(PaymentNotice).where(
        PaymentNotice.user_id == user_id,
        PaymentNotice.bill_id.is_(None),
        PaymentNotice.line_key == these(keys),
    )


def paid_back(session: Session, user_id, keys: Collection[str], besides: Bill | None = None):
    """Those of the purchases that the bills have a refund for."""
    refunds = in_bills(user_id, besides).where(PaymentNotice.refund_of == these(keys))
    return set(session.scalars(refunds.with_only_columns(PaymentNotice.refund_of)))


def told_of(session: Session, user_id, keys: Collection[str]) -> bool:
    """Whether a bill that is here, or the phone, tells of one of these payments."""
    line = in_bills(user_id).where(PaymentNotice.key == these(keys)).limit(1)
    return bool(session.scalar(line) or session.scalar(from_phone(user_id, keys).limit(1)))


def remembered(session: Session, user_id, keys: Collection[str]) -> dict[str, Entry]:
    """Entries that stayed when the bill they came from was taken out, by the lines they were."""
    found = session.scalars(
        select(Entry).where(
            Entry.user_id == user_id,
            Entry.ended_at.is_(None),
            Entry.lines.has_any(literal(list(keys), ARRAY(Text))),
        )
    )
    return {key: entry for entry in found for key in entry.lines}


def found_again(entry: Entry, key: str) -> None:
    """The entry has this line again, from a bill or from the phone."""
    if not entry.lines or key not in entry.lines:
        return
    if not entry.paid and len(entry.lines) == 1:
        # The amount was free to be changed since, but is known again.
        entry.cents = entry.lines[key]["cents"]
    entry.lines = {one: line for one, line in entry.lines.items() if one != key} or None


def link_refunds(session: Session, user_id, app: str, lines: Collection) -> None:
    """Write down with each refund the key of what it is for. Either may have come first."""
    bought: dict[str, str] = {}
    by_shop: dict[str, str | None] = {}

    def add(one) -> None:
        if one.order_no:
            bought[one.order_no] = one.key
        if one.shop_order:
            # Of two with the same number, nobody knows which.
            same = by_shop.setdefault(one.shop_order, one.key) == one.key
            by_shop[one.shop_order] = one.key if same else None

    refunds = [line for line in lines if line.refund]
    starts = {
        line.order_no[:end] for line in refunds for end in range(LEAST, len(line.order_no) + 1)
    }
    shops = {line.shop_order for line in refunds if line.shop_order}
    of_app = in_bills(user_id).where(PaymentNotice.app == app)
    for column, values in ((PaymentNotice.order_no, starts), (PaymentNotice.shop_order, shops)):
        for one in session.scalars(of_app.where(column == these(values), PaymentNotice.out)):
            add(one)
    for line in lines:
        if line.out:
            add(line)
    waiting = of_app.where(PaymentNotice.kind == "refund", PaymentNotice.refund_of.is_(None))
    for refund in (*refunds, *session.scalars(waiting)):
        number = refund.order_no or ""
        starts_with = (number[:end] for end in range(len(number), LEAST - 1, -1))
        found = next((bought[start] for start in starts_with if start in bought), None)
        refund.refund_of = found or by_shop.get(refund.shop_order or "")
