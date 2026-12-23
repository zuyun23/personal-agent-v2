"""What the user is told without having asked: a reminder, someone's birthday, a finished task.

Numbered, so that a phone that was away asks for what came after the last one it showed. The
key names the occasion, so that nothing is told twice however often the program tries."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String, Text, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.clock import now
from app.core.db import Base

TITLE, BODY = 60, 300


class Notice(Base):
    __tablename__ = "notices"
    __table_args__ = (
        Index("uq_notices_user_id_key", "user_id", "key", unique=True),
        Index("ix_notices_ref", "user_id", "ref", postgresql_where="ref IS NOT NULL"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(120))
    # What it is about, which is also what a tap opens: chat, reminder or day.
    kind: Mapped[str] = mapped_column(String(20))
    # The very thing, as its own page calls it: r12. For what can be done from the notice.
    ref: Mapped[str | None] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(TITLE))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=now)


def notify(
    session: Session,
    user_id: UUID,
    key: str,
    kind: str,
    title: str,
    body: str,
    ref: str | None = None,
) -> bool:
    """False when this occasion was told already. The transaction has to hold the user's lock;
    tell the hub after it."""
    title = title if len(title) <= TITLE else title[: TITLE - 1] + "…"
    body = body if len(body) <= BODY else body[: BODY - 1] + "…"
    stored = session.scalar(
        insert(Notice)
        .values(user_id=user_id, key=key, kind=kind, ref=ref, title=title, body=body)
        .values(created_at=now())
        .on_conflict_do_nothing(index_elements=["user_id", "key"])
        .returning(Notice.id)
    )
    return stored is not None


def after(session: Session, user_id: UUID, number: int, limit: int) -> Sequence[Notice]:
    """The first ones after a number."""
    return session.scalars(
        select(Notice)
        .where(Notice.user_id == user_id, Notice.id > number)
        .order_by(Notice.id)
        .limit(limit)
    ).all()


def since(session: Session, user_id: UUID, at: datetime) -> Sequence[Notice]:
    return session.scalars(
        select(Notice).where(Notice.user_id == user_id, Notice.created_at >= at).order_by(Notice.id)
    ).all()


def latest_about(session: Session, user_id: UUID, ref: str) -> int | None:
    return session.scalar(
        select(func.max(Notice.id)).where(Notice.user_id == user_id, Notice.ref == ref)
    )


def last(session: Session, user_id: UUID) -> int:
    return session.scalar(select(func.max(Notice.id)).where(Notice.user_id == user_id)) or 0


def shown(notice: Notice) -> dict[str, Any]:
    return {
        "id": notice.id,
        "kind": notice.kind,
        "ref": notice.ref,
        "title": notice.title,
        "body": notice.body,
        "at": notice.created_at.isoformat(),
    }


def missing(session: Session, user_id: UUID, keys: Sequence[str]) -> set[str]:
    """Which of these occasions nobody was told of."""
    if not keys:
        return set()
    told = select(Notice.key).where(Notice.user_id == user_id, Notice.key.in_(keys))
    return set(keys) - set(session.scalars(told))
