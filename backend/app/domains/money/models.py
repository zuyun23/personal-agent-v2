from datetime import date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base

TEXT, PAYEE, PLACE = 60, 40, 20
# Which way the money went.
OUT = ("spent", "moved_out")
IN = ("earned", "refund", "moved_in", "received")
# These go with a category.
SPENDING = ("spent", "refund")
# WeChat Pay and Alipay write their bills in the time of China.
CHINA = ZoneInfo("Asia/Shanghai")
# Whose bills and notices are read.
APPS = {"wechat": "微信", "alipay": "支付宝"}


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
    # The user said which category, and it was not worked out from the shop's name.
    chosen: Mapped[bool] = mapped_column(default=False)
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
    # What it was in bills that were taken out again: app, time and amount of each line, by its
    # key. It stayed, because the user had a part in it, and is found by these when such a bill
    # comes back, or when the phone tells of it late.
    lines: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]

    @property
    def paid(self) -> bool:
        """Whether a notice says so, and not only the user."""
        return self.at is not None

    @property
    def explained(self) -> bool:
        """Whether it is known what it was for, if only from the kind of shop."""
        return bool(self.text or self.category)


class Place(Base):
    """Where the user has money, or to whom they owe some: a card, 余额宝, 花呗, a loan. Nothing
    here is worked out from the payments: it is what the user said, and when."""

    __tablename__ = "places"
    __table_args__ = (
        Index(
            "uq_places_user_id_name",
            "user_id",
            "name",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(PLACE))
    owed: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]


class Balance(Base):
    """How much it was on one day. The latest day counts; the ones before stay, to see how it
    went."""

    __tablename__ = "balances"
    __table_args__ = (CheckConstraint("cents >= 0", name="cents"),)

    place_id: Mapped[int] = mapped_column(
        ForeignKey("places.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)
    cents: Mapped[int] = mapped_column(BigInteger)


class Bill(Base):
    """A file that WeChat Pay or Alipay made of all payments of some days. The file itself is
    not kept, and neither is its password."""

    __tablename__ = "bills"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    app: Mapped[str] = mapped_column(String(20))
    # What the file was called.
    name: Mapped[str | None] = mapped_column(String(100))
    # The days it says it is of, in China.
    first: Mapped[date]
    last: Mapped[date]
    # When its newest payment was. What came after may be missing, although it was that day.
    until: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=now)


class PaymentNotice(Base):
    """What a payment app said of one payment: in a notification the phone read, or in a line of
    a bill. Kept for good, also when its entry was removed: it may be told again."""

    __tablename__ = "payment_notices"
    __table_args__ = (
        # Two bills may have the same line, and both are where its entry comes from.
        Index(
            "uq_payment_notices_user_id_key",
            "user_id",
            "key",
            unique=True,
            postgresql_where=text("bill_id IS NULL"),
        ),
        Index("uq_payment_notices_bill_id_key", "bill_id", "key", unique=True),
        Index("ix_payment_notices_user_id_key", "user_id", "key"),
        Index("ix_payment_notices_user_id_at", "user_id", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Made by the phone from the app, the time and the words of the notification, so that it is
    # the same after the app was installed anew; or from the number of the order in the bill.
    key: Mapped[str] = mapped_column(String(80))
    app: Mapped[str] = mapped_column(String(20))
    cents: Mapped[int] = mapped_column(BigInteger)
    out: Mapped[bool]
    at: Mapped[datetime]
    payee: Mapped[str | None] = mapped_column(String(PAYEE))
    # The words that told the phone what it is, 已支付 or 退款; the type of payment in a bill.
    words: Mapped[str] = mapped_column(String(20))
    # None for a line that is not in the book.
    entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("entries.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=now)

    # Of a notification: the key of the lines in bills that tell of the same payment.
    line_key: Mapped[str | None] = mapped_column(String(80))

    # The rest is only there for a line of a bill.
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("bills.id", ondelete="CASCADE"))
    # What it is by the rules, whatever became of it in the book.
    kind: Mapped[str | None] = mapped_column(String(10))
    category: Mapped[str | None] = mapped_column(String(20))
    item: Mapped[str | None] = mapped_column(String(TEXT))
    # These lead from a refund to what was bought.
    order_no: Mapped[str | None] = mapped_column(String(64))
    shop_order: Mapped[str | None] = mapped_column(String(64))
    # Of a refund: the key of what was bought, once a bill had that too.
    refund_of: Mapped[str | None] = mapped_column(String(80))
    # What the bill says against it. own: from one pocket of the user to another. closed: not
    # paid, or paid back in full. Whether it is in the book is another matter, see lines.py.
    left_out: Mapped[str | None] = mapped_column(String(10))
    # A person was paid and not a shop. None: read before this was kept.
    person: Mapped[bool | None]
    # What it changed in an entry that was there before: the old value and the new one of each.
    filled: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class Finding(Base):
    """Something the payments show that nobody said: a habit, or that it changed. The question
    that shows it is kept with it, and asked again whenever the book changes."""

    __tablename__ = "findings"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(10))
    # The tool and what it was asked, see patterns.py. person: a sum somebody gets every month,
    # found without the model, and told to nobody but the user until they say what it is.
    tool: Mapped[str] = mapped_column(String(10))
    asked: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # As of the last time it was asked.
    figures: Mapped[str] = mapped_column(String(200))
    entries: Mapped[list[int]] = mapped_column(JSONB)
    until: Mapped[date]
    holds: Mapped[bool] = mapped_column(default=True)
    made_at: Mapped[datetime] = mapped_column(default=now)
    # The user said that it is so, and maybe what it is. From then on it is their word.
    confirmed_at: Mapped[datetime | None]
    said: Mapped[str | None] = mapped_column(String(TEXT))
    # The user does not want it noticed. Kept, so that it is not found again.
    dropped_at: Mapped[datetime | None]


class Looking(Base):
    """Whether the payments of a user are looked through, and how far that is."""

    __tablename__ = "lookings"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    on: Mapped[bool] = mapped_column(default=False)
    # The last receipt and the last notice there were when the model looked, and when the
    # findings were last checked against the book.
    change: Mapped[int] = mapped_column(BigInteger, default=0)
    notice: Mapped[int] = mapped_column(BigInteger, default=0)
    checked_change: Mapped[int] = mapped_column(BigInteger, default=0)
    checked_notice: Mapped[int] = mapped_column(BigInteger, default=0)
    looked_at: Mapped[datetime | None]
    failures: Mapped[int] = mapped_column(default=0)
