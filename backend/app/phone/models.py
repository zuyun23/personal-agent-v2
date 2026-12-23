from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base

MOST_TRACE = 8000


class Crash(Base):
    """The app stopped on its own. Where in the code, never what the user was looking at."""

    __tablename__ = "crashes"
    __table_args__ = (Index("ix_crashes_user_id_at", "user_id", "at"),)

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Named by the phone, which sends it again until it hears back.
    id: Mapped[UUID] = mapped_column(primary_key=True)
    at: Mapped[datetime]
    version: Mapped[str] = mapped_column(String(40))
    # The kind of phone and of Android.
    system: Mapped[str] = mapped_column(String(80))
    trace: Mapped[str] = mapped_column(Text)
    told_at: Mapped[datetime] = mapped_column(default=now)
