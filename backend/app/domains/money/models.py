from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base

TEXT, PAYEE = 60, 40
# Which way the money went.
OUT = ("spent", "moved_out")
IN = ("earned", "refund", "moved_in", "received")


class Entry(Base):
    """One payment, once, however many ways it was heard of. Totals are always added up from
    these and stored nowhere.

    spent, refund, earned: count. moved_out, moved_in: between the user's own accounts, lent,
    borrowed or paid back, so they do not. received: came in, and nobody said yet what for."""

    __tablename__ = "entries"
    __table_args__ = (
        CheckConstraint("cents > 0", name="cents"),
        CheckConstraint(
            "kind IN ('spent','refund','earned','moved_out','moved_in','received')", name="kind"
        ),
        Index("ix_entries_user_id_day", "user_id", "day"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    day: Mapped[date]
    cents: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(10))
    category: Mapped[str | None] = mapped_column(String(20))
    # In the user's words. None as long as only a notice told of it.
    text: Mapped[str | None] = mapped_column(String(TEXT))
    # From the notice. No time means that there was none.
    at: Mapped[datetime | None]
    payee: Mapped[str | None] = mapped_column(String(PAYEE))
    # It may be the same payment as this other entry. Until somebody says, it does not count,
    # and is shown beside the total: too little that is seen is better than too much.
    maybe: Mapped[int | None] = mapped_column(
        ForeignKey("entries.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]

    @property
    def paid(self) -> bool:
        """Whether a notice says so, and not only the user."""
        return self.at is not None


class PaymentNotice(Base):
    """What the phone read from a notification of a payment app, as it came. Kept for good, also
    when its entry was removed: the phone may send it again."""

    __tablename__ = "payment_notices"
    __table_args__ = (Index("uq_payment_notices_user_id_key", "user_id", "key", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Made by the phone from the app, the time and the words of the notification, so that it is
    # the same after the app was installed anew.
    key: Mapped[str] = mapped_column(String(80))
    app: Mapped[str] = mapped_column(String(20))
    cents: Mapped[int] = mapped_column(BigInteger)
    out: Mapped[bool]
    at: Mapped[datetime]
    payee: Mapped[str | None] = mapped_column(String(PAYEE))
    # The words that told the phone what it is: 已支付, 退款.
    words: Mapped[str] = mapped_column(String(20))
    entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("entries.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=now)
