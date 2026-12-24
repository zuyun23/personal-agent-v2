from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base
from app.domains.reminders.schedule import Schedule

TEXT, INSTRUCTION = 60, 1000


class Reminder(Base):
    """Something to be told at a time, something to do some time, or, with an `instruction`,
    something the assistant itself does at a time."""

    __tablename__ = "reminders"
    __table_args__ = (
        CheckConstraint("(first IS NULL) = (at IS NULL)", name="when"),
        Index("ix_reminders_next_at", "next_at", postgresql_where="next_at IS NOT NULL"),
        Index("ix_reminders_user_id", "user_id", postgresql_where="ended_at IS NULL"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(String(TEXT))
    instruction: Mapped[str | None] = mapped_column(Text)
    # The schedule, on the user's clock. Without one it is just to be done some time.
    first: Mapped[date | None]
    at: Mapped[time | None]
    repeat: Mapped[str] = mapped_column(String(10), default="once")
    every: Mapped[int] = mapped_column(default=1)
    weekdays: Mapped[str] = mapped_column(String(7), default="")
    last: Mapped[date | None]
    # [["2027-03-29", "2027-04-04"]]: see Schedule.off. Gone once it is over.
    off: Mapped[list[list[str]]] = mapped_column(JSONB, default=list)
    # The next time by the schedule. Kept here so that what is due can be looked up.
    next_at: Mapped[datetime | None]
    # The last time the user was told, while they have not said that it is done.
    told_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]

    @property
    def schedule(self) -> Schedule | None:
        if self.first is None:
            return None
        off = tuple((date.fromisoformat(a), date.fromisoformat(b)) for a, b in self.off or ())
        return Schedule(self.first, self.at, self.repeat, self.every, self.weekdays, self.last, off)

    @schedule.setter
    def schedule(self, new: Schedule | None) -> None:
        self.first, self.at = (new.first, new.at) if new else (None, None)
        self.repeat, self.every = (new.repeat, new.every) if new else ("once", 1)
        self.weekdays, self.last = (new.weekdays, new.last) if new else ("", None)
        self.off = [[a.isoformat(), b.isoformat()] for a, b in new.off] if new else []
