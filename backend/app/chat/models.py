from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Sequence, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, now

# Drawn before the row is written, so that a question can use its number for both columns.
MESSAGE_SEQ = Sequence("message_seq", metadata=Base.metadata)


class Message(Base):
    """One message of the user's single, continuous chat.

    An answer sits right after its question even when other questions came in between, so the
    order is by `place`, the `seq` of the question (its own for a question), then by `seq`.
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


class Turn(Base):
    """The work of answering one message.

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
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    question_id: Mapped[UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    answer_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(10), default="queued")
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
