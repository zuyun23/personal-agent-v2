from datetime import date, datetime
from uuid import UUID

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base


class OutreachLook(Base):
    """One time that the assistant thought about saying something unasked. Without a text it had
    nothing to say, which is how most of them end."""

    __tablename__ = "outreach_looks"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)  # On the user's calendar.
    look: Mapped[str] = mapped_column(String(10), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    # The line it was about, as it read then.
    about: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
