from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base

NAME, ABOUT = 12, 60


class Topic(Base):
    """A side of their life that the user made: the plans, reminders and notes that have to do
    with one matter, in one place."""

    __tablename__ = "topics"
    __table_args__ = (Index("ix_topics_user_id", "user_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(NAME))
    # What belongs there, where the name does not say it.
    about: Mapped[str] = mapped_column(String(ABOUT), default="")
    # When it became what it is. What was placed before that is compared with it.
    since: Mapped[datetime] = mapped_column(default=now)
    created_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]


class Placement(Base):
    """Where one thing of any domain is shown. Only for showing it: the assistant always knows
    everything. No row: nobody looked yet."""

    __tablename__ = "placements"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # `key` of a kernel/things.py Thing.
    key: Mapped[str] = mapped_column(String(20), primary_key=True)
    # "money", "health" or "t12". One that is not there any more counts as none.
    topic: Mapped[str | None] = mapped_column(String(20))
    # "model", or "user", who has the last word.
    by: Mapped[str] = mapped_column(String(10))
    # The `since` of the newest side it was compared with.
    seen: Mapped[datetime]
    # What it said then, as a digest. When it says something else, it is looked at again.
    text: Mapped[str] = mapped_column(String(32))
