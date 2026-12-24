from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    SmallInteger,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base

NAME, UNIT, TEXT = 20, 10, 60
# Up to 99,999,999,999.999 of anything, which is exact for amounts of money too.
Number = Numeric(14, 3)


class Plan(Base):
    """Something the user has decided to bring about. It may have a number to reach, or so many
    days a week on which to do it, or steps, or none of these."""

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("target IS NULL OR weekly IS NULL", name="counted"),
        CheckConstraint("(target IS NULL) = (unit IS NULL)", name="unit"),
        CheckConstraint("follows IS NULL OR target IS NOT NULL", name="follows"),
        CheckConstraint("(ended_at IS NULL) = (ended_as IS NULL)", name="ended"),
        # The same money cannot be saved for two things.
        Index(
            "uq_plans_user_id_follows",
            "user_id",
            "follows",
            unique=True,
            postgresql_where="ended_at IS NULL AND follows IS NOT NULL",
        ),
        Index("ix_plans_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(NAME))
    # A key of kernel/topics.py. One that is not known there counts as none.
    topic: Mapped[str | None] = mapped_column(String(20))
    # The last day on which it is still in time.
    until: Mapped[date | None]
    target: Mapped[Decimal | None] = mapped_column(Number)
    unit: Mapped[str | None] = mapped_column(String(UNIT))
    # Whether it is to become less, as far as that is known when the plan is made: who has saved
    # more than they meant to has reached it, who weighs more has not. Else the first number says.
    down: Mapped[bool | None]
    weekly: Mapped[int | None] = mapped_column(SmallInteger)
    # A number of another domain, "money:p3": then this is where it stands, not in the marks.
    follows: Mapped[str | None] = mapped_column(String(60))
    # What that one was when the plan was made. Without it, the first mark says so.
    start: Mapped[Decimal | None] = mapped_column(Number)
    created_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]
    # done, dropped, or undone: never meant.
    ended_as: Mapped[str | None] = mapped_column(String(10))


class Step(Base):
    __tablename__ = "plan_steps"
    __table_args__ = (Index("ix_plan_steps_plan_id", "plan_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(String(TEXT))
    place: Mapped[int]
    done_on: Mapped[date | None]
    ended_at: Mapped[datetime | None]


class Mark(Base):
    """How far it was on a day, or that it was done on that day."""

    __tablename__ = "plan_marks"
    __table_args__ = (Index("ix_plan_marks_plan_id", "plan_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"))
    day: Mapped[date]
    value: Mapped[Decimal] = mapped_column(Number)
    # All there is by then, or so much more. By day, and on one day in the order told, they add
    # up to the present number, whichever of them is taken out again.
    sets: Mapped[bool]
    text: Mapped[str | None] = mapped_column(String(TEXT))
    ended_at: Mapped[datetime | None]
