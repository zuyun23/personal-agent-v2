from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    String,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.dates import Yearly
from app.core.db import Base

NAME, WHAT, NOTE, QUOTE = 40, 20, 200, 500

# Why a note ended. Only what is known for sure is stored: what the user no longer wants to see
# must not come back as something that was so once.
REMOVED = "removed"  # The user struck it out on a page.
UNDONE = "undone"  # The user took it back.
MERGED = "merged"  # Another note says the very same.


class Person(Base):
    """Someone in the user's life: what the user calls them and how they are related."""

    __tablename__ = "people"
    __table_args__ = (Index("uq_people_user_id_name", "user_id", text("lower(name)"), unique=True),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(NAME))
    relation: Mapped[str | None] = mapped_column(String(NAME))
    created_at: Mapped[datetime] = mapped_column(default=now)


class OtherName(Base):
    """Another name the user has for a person, such as the one they had before a rename."""

    __tablename__ = "other_names"
    __table_args__ = (
        Index("uq_other_names_user_id_name", "user_id", text("lower(name)"), unique=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    person_id: Mapped[UUID] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(NAME))


class PersonDay(Base):
    """A day that comes back every year, of someone or, without a person, of the user. Month and
    day are as the user said them, in the lunar calendar when `lunar`."""

    __tablename__ = "person_days"
    __table_args__ = (
        CheckConstraint("month BETWEEN 1 AND 12 AND day BETWEEN 1 AND 31", name="day"),
        Index("uq_person_days_person_id_what", "person_id", "what", unique=True),
        Index(
            "uq_person_days_own",
            "user_id",
            "what",
            unique=True,
            postgresql_where="person_id IS NULL",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[UUID | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    what: Mapped[str] = mapped_column(String(WHAT))
    month: Mapped[int]
    day: Mapped[int]
    year: Mapped[int | None]
    lunar: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=now)
    # Kept when dropped: told again, it is the same day, with the same receipts.
    ended_at: Mapped[datetime | None]

    @property
    def yearly(self) -> Yearly:
        return Yearly(self.month, self.day, self.lunar, self.year)

    @yearly.setter
    def yearly(self, day: Yearly) -> None:
        self.month, self.day, self.lunar, self.year = day.month, day.day, day.lunar, day.year


class Note(Base):
    """One thing the user said that matters later, in one short sentence."""

    __tablename__ = "notes"
    __table_args__ = (Index("ix_notes_open", "user_id", postgresql_where="ended_at IS NULL"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Whom it is about, when that is not the user.
    person_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), index=True
    )
    text: Mapped[str] = mapped_column(String(NOTE))
    # The first of the notes this one came from by changes. Receipts go by it.
    root: Mapped[int | None] = mapped_column(BigInteger)
    # The user's own words it rests on.
    quote: Mapped[str] = mapped_column(String(QUOTE), default="")
    said_at: Mapped[datetime]
    # When it was told once more. For what is shown first, and how long an idea is kept: whether
    # later words can end the note, and how long it is shown after its day, goes by when it was made.
    last_said_at: Mapped[datetime | None]
    # For something with a time: its last day.
    until: Mapped[date | None]
    # That day is when something is due, not when the note has served its purpose: money that was
    # lent is still lent after it.
    stays: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Said in passing: they would like to do it some day, and nothing is settled. Forgotten when it
    # does not come up again.
    idea: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Something happened that makes it likely, but not certain, that it no longer holds.
    doubted_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    # One of the above. None: it is not known whether it changed, was wrong or is to be forgotten.
    ended_as: Mapped[str | None] = mapped_column(String(12))
    # The note that took its place, and the user's words that ended it.
    replaced_by: Mapped[int | None] = mapped_column(BigInteger)
    end_quote: Mapped[str] = mapped_column(String(QUOTE), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(default=now)


class Portrait(Base):
    """What is known about the user in a few sentences, for the user to see. The assistant
    does not get it: it has the notes themselves."""

    __tablename__ = "portraits"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Each with the ids of the notes it rests on: {"text": "...", "notes": [12, 15]}. Changing
    # a note makes a new one, so an id stands for exactly these words; only a name that is put
    # right (people.introduce) changes in place, in here too.
    sentences: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # Which notes there were when it was written.
    of: Mapped[str] = mapped_column(String(64))
    made_at: Mapped[datetime]


class Reading(Base):
    """How far the chat has been read for notes."""

    __tablename__ = "readings"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # The number of the last exchange, and of the last thing done in the app, looked at.
    exchange: Mapped[int] = mapped_column(BigInteger, default=0)
    change: Mapped[int] = mapped_column(BigInteger, default=0)
    # Tries at what comes next that failed. After a few it is passed over.
    failures: Mapped[int] = mapped_column(default=0)


class Mention(Base):
    """That the user talked about something of an area in one message, and in which words. How
    often is counted when it is read."""

    __tablename__ = "mentions"
    __table_args__ = (Index("ix_mentions_user_id_day", "user_id", "day"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    area: Mapped[str] = mapped_column(String(10))
    things: Mapped[list[str]] = mapped_column(JSONB)
    quote: Mapped[str] = mapped_column(String(QUOTE))
    # Where the user was.
    day: Mapped[date]


class Unheard(Base):
    """An area, or one thing in it, that the user does not want counted."""

    __tablename__ = "unheard"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    area: Mapped[str] = mapped_column(String(10))
    # None: all of the area.
    thing: Mapped[str | None] = mapped_column(String(20))


class Hearing(Base):
    """Whether what a user talks about is counted, and how far the chat was read for it."""

    __tablename__ = "hearings"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    on: Mapped[bool] = mapped_column(default=False)
    exchange: Mapped[int] = mapped_column(BigInteger, default=0)
    failures: Mapped[int] = mapped_column(default=0)
