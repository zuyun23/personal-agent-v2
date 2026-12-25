"""What the book adds up to. Always worked out on reading, and stored nowhere."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from app.domains.money.models import SPENDING, Entry, PaymentNotice


def yuan(cents: int) -> str:
    sign, cents = "-" if cents < 0 else "", abs(cents)
    return f"{sign}{cents // 100:,}.{cents % 100:02d}"


@dataclass
class Totals:
    """In cents. Refunds are taken off what was spent, on the day they came."""

    spent: int = 0
    refunded: int = 0
    earned: int = 0
    # Came in, and nobody said what it was.
    received: int = 0
    # Of what was spent, what nobody knows the reason of.
    unexplained: int = 0
    # Not counted: each may be the same as something that is.
    waiting: int = 0
    categories: dict[str, int] = field(default_factory=dict)

    @property
    def net(self) -> int:
        return self.spent - self.refunded


def between(
    session: Session,
    user_id: UUID,
    first: date,
    last: date,
    words: str | None = None,
    category: str | None = None,
) -> list[Entry]:
    """Newest first."""
    query = select(Entry).where(
        Entry.user_id == user_id, Entry.ended_at.is_(None), Entry.day.between(first, last)
    )
    if words:
        like = "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(or_(Entry.text.ilike(like), Entry.payee.ilike(like), _bought(like)))
    if category:
        query = query.where(Entry.category == category)
    return list(session.scalars(query.order_by(Entry.day.desc(), Entry.id.desc())))


def _bought(like: str) -> ColumnElement[bool]:
    """What was bought, as a bill has it. The entry may only say where."""
    lines = select(PaymentNotice.id).where(
        PaymentNotice.entry_id == Entry.id, PaymentNotice.item.ilike(like)
    )
    return lines.exists()


def items(session: Session, entries: Iterable[Entry]) -> dict[int, str]:
    lines = select(PaymentNotice.entry_id, PaymentNotice.item).where(
        PaymentNotice.entry_id.in_([entry.id for entry in entries]),
        PaymentNotice.item.is_not(None),
    )
    return {id: item for id, item in session.execute(lines) if id is not None and item}


def add_up(entries: Iterable[Entry], waits: Collection[int]) -> Totals:
    totals = Totals()
    for entry in entries:
        if entry.id in waits:
            totals.waiting += entry.cents
        elif entry.kind in SPENDING:
            signed = entry.cents if entry.kind == "spent" else -entry.cents
            if signed > 0:
                totals.spent += entry.cents
                totals.unexplained += 0 if entry.explained else entry.cents
            else:
                totals.refunded += entry.cents
            name = entry.category or "未分类"
            totals.categories[name] = totals.categories.get(name, 0) + signed
        elif entry.kind == "earned":
            totals.earned += entry.cents
        elif entry.kind == "received":
            totals.received += entry.cents
    totals.categories = dict(sorted(totals.categories.items(), key=lambda item: -item[1]))
    return totals


def month_of(day: date) -> tuple[date, date]:
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
