from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    Sequence,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.db import Base

# Drawn before the row is written, so that a question can use its number for both columns.
# Starts high: the numbers below are for older messages brought in from elsewhere.
MESSAGE_SEQ = Sequence("message_seq", start=10_000_000, metadata=Base.metadata)


class Message(Base):
    """One message of the user's single, continuous chat.

    An answer sits right after its question even when other questions came in between, so the
    order is by `place`, the `seq` of the question (its own for a question, and for what the
    assistant says unasked), then by `seq`.
    """

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="role"),
        Index("ix_messages_user_id_place", "user_id", "place", "seq"),
        # The device names each message it sends, so sending it again changes nothing.
        Index("uq_messages_user_id_client_id", "user_id", "client_id", unique=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    seq: Mapped[int] = mapped_column(BigInteger, unique=True)
    place: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text)
    client_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class TalkMeaning(Base):
    """What a question and its answer are about, as numbers, to find them again by it. Made from
    the messages at any time, so nothing is lost with it."""

    __tablename__ = "talk_meanings"
    __table_args__ = (Index("ix_talk_meanings_user_id", "user_id"),)

    question_id: Mapped[UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The model, and which part of the talk it read. Made by another one, it is made anew.
    made_by: Mapped[str] = mapped_column(String(80))
    vector: Mapped[bytes] = mapped_column(LargeBinary)


class Picture(Base):
    """A picture the user sent, or has chosen and not sent yet."""

    __tablename__ = "pictures"
    __table_args__ = (
        # Named by the device, like a message.
        Index("uq_pictures_user_id_id", "user_id", "id", unique=True),
        Index("ix_pictures_message_id", "message_id"),
        Index("ix_pictures_unread", "number", postgresql_where="text IS NULL"),
    )

    # What the model calls it: p12.
    number: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    id: Mapped[UUID]
    message_id: Mapped[UUID | None] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(default=0, server_default="0")
    # Only read when it is asked for.
    jpeg: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    width: Mapped[int]
    height: Mapped[int]
    # What is on it, once the model has read it.
    text: Mapped[str | None] = mapped_column(Text)
    tries: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(default=now)


class Turn(Base):
    """The work of answering one message, or of doing one thing nobody asked for just now, such
    as a scheduled task. That one has an `instruction` instead of a question, and a `key`, so
    that the same occasion makes only one.

    `transcript` holds the model's tool calls and their results so far, so that a turn cut
    off by a restart goes on from there instead of doing everything again.
    """

    __tablename__ = "turns"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status"),
        Index(
            "ix_turns_open",
            "user_id",
            "created_at",
            postgresql_where="status IN ('queued', 'running')",
        ),
        CheckConstraint("question_id IS NOT NULL OR key IS NOT NULL", name="reason"),
        Index("uq_turns_user_id_key", "user_id", "key", unique=True),
        Index("ix_turns_user_id_closed_seq", "user_id", "closed_seq"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    question_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    answer_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    # Who began it: "user", or what the assistant did it for, such as "task".
    origin: Mapped[str] = mapped_column(String(20), default="user")
    key: Mapped[str | None] = mapped_column(String(120))
    title: Mapped[str | None] = mapped_column(String(60))
    instruction: Mapped[str | None] = mapped_column(Text)
    # Tried again after a failure, but not before this.
    rests_until: Mapped[datetime | None]
    # What nobody asked for is of no use later than this.
    expires_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(10), default="queued")
    # Counts the times it was taken up. Whoever took it up last may write to it, nobody else.
    attempts: Mapped[int] = mapped_column(default=0)
    # Drawn when it first ended, well or badly, and kept: read in this order, no turn is
    # missed and none comes twice.
    closed_seq: Mapped[int | None] = mapped_column(BigInteger)
    transcript: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    usage: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    seconds: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class TurnEvent(Base):
    """What the user sees while waiting, numbered so a device can pick up where it left off."""

    __tablename__ = "turn_events"

    turn_id: Mapped[UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=now)
