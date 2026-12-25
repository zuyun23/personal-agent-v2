"""Receipts. Whatever is stored for the user leaves one here, written by the program and shown
under the answer, and most can be undone from it. What the model says it did does not count."""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String, Text, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column

from app.core.clock import now
from app.core.db import Base, lock_user
from app.core.errors import NotDone


class Change(Base):
    __tablename__ = "changes"
    __table_args__ = (Index("ix_changes_user_id_subject", "user_id", "subject"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Where it is shown: under the answer of the turn it came from. No foreign key, so that
    # nothing else has to know of the chat's tables. None: the user did it on a page.
    turn_id: Mapped[UUID | None] = mapped_column(index=True)
    # The domain it belongs to, a dot, and what it did: "memory.note".
    kind: Mapped[str] = mapped_column(String(30))
    # The thing that was changed, such as "note:12". The same for as long as the thing lives,
    # or undoing out of order could not be noticed.
    subject: Mapped[str] = mapped_column(String(60))
    text: Mapped[str] = mapped_column(Text)
    # What undoing needs to know. None when it cannot be undone.
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Whether it says something about the user that other domains may use.
    news: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    undone_at: Mapped[datetime | None]


def record(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    kind: str,
    subject: str,
    text: str,
    before: dict[str, Any] | None = None,
    news: bool = True,
) -> Change:
    """The transaction has to hold the user's lock."""
    change = Change(
        user_id=user_id,
        turn_id=turn_id,
        kind=kind,
        subject=subject,
        text=text,
        before=before,
        news=news,
    )
    session.add(change)
    session.flush()
    session.info.setdefault("receipts", []).append(change.id)
    return change


def made_in(session: Session) -> list[int]:
    """The receipts written in this session so far."""
    return list(session.info.get("receipts", ()))


def of_turns(session: Session, turn_ids: Sequence[UUID]) -> dict[UUID, list[dict[str, Any]]]:
    found: dict[UUID, list[dict[str, Any]]] = {}
    if turn_ids:
        rows = session.scalars(
            select(Change).where(Change.turn_id.in_(turn_ids)).order_by(Change.id)
        )
        for change in rows:
            found.setdefault(change.turn_id, []).append(shown(change))
    return found


def texts(session: Session, ids: Sequence[int]) -> list[str]:
    """What these receipts say, and which of them no longer count."""
    if not ids:
        return []
    found = session.scalars(select(Change).where(Change.id.in_(ids)).order_by(Change.id))
    return [c.text + ("（后来撤销了）" if c.undone_at else "") for c in found]


def taken_back(session: Session, turn_ids: Sequence[UUID]) -> list[str]:
    """What the user undid of what came from these turns."""
    if not turn_ids:
        return []
    undone = select(Change.text).where(Change.turn_id.in_(turn_ids), Change.undone_at.is_not(None))
    return list(session.scalars(undone.order_by(Change.id)))


def changed_since(session: Session, turn_ids: Sequence[UUID]) -> dict[UUID, list[Change]]:
    """For what came from these turns and still counts: the last change that was made to the same
    thing afterwards, on the pages or by another turn."""
    if not turn_ids:
        return {}
    first, later = aliased(Change), aliased(Change)
    same = (later.user_id == first.user_id) & (later.subject == first.subject)
    rows = session.execute(
        select(first.turn_id, first.subject, later)
        .join(later, same & (later.id > first.id) & later.undone_at.is_(None))
        .where(first.turn_id.in_(turn_ids), first.undone_at.is_(None))
        .where(later.turn_id.is_distinct_from(first.turn_id))
        .order_by(later.id)
    )
    last: dict[UUID, dict[str, Change]] = {}
    for turn_id, subject, change in rows:
        last.setdefault(turn_id, {})[subject] = change
    return {turn_id: list(found.values()) for turn_id, found in last.items()}


def since(session: Session, user_id: UUID, after: int, skip: str) -> list[Change]:
    """What was done after a number, by all domains but one. What others may use of it is the
    text; `kind` and `before` are the business of the domain that wrote them."""
    return list(
        session.scalars(
            select(Change)
            .where(Change.user_id == user_id, Change.id > after, Change.news)
            .where(Change.kind.not_like(f"{skip}.%"))
            .order_by(Change.id)
        )
    )


def by_hand(
    session: Session, user_id: UUID, unsaid: Sequence[str], after: datetime, limit: int
) -> list[Change]:
    """What the user did on the pages, not by asking for it: the last ones, oldest first. Not
    what was changed again since, by whatever way."""
    undone, later = aliased(Change), aliased(Change)
    # What was taken back was about the same as the change it took back.
    about = func.coalesce(undone.subject, Change.subject)
    again = (
        select(later.id)
        .where(later.user_id == Change.user_id, later.id > Change.id, later.undone_at.is_(None))
        .where(later.subject.in_([Change.subject, about]))
        .correlate(Change, undone)
    )
    found = session.scalars(
        select(Change)
        .outerjoin(
            undone,
            (undone.user_id == Change.user_id)
            & (Change.subject == func.concat("undo:", undone.id)),
        )
        .where(Change.user_id == user_id, Change.turn_id.is_(None), Change.undone_at.is_(None))
        .where(Change.created_at > after)
        # One that ends with a dot stands for all that begin with it.
        .where(*(Change.kind.not_like(f"{k}%" if k.endswith(".") else k) for k in unsaid))
        .where(~again.exists())
        .order_by(Change.id.desc())
        .limit(limit)
    )
    return list(found)[::-1]


def shown(change: Change) -> dict[str, Any]:
    return {
        "id": change.id,
        "text": change.text,
        "undone": change.undone_at is not None,
        "can_undo": change.before is not None and change.undone_at is None,
    }


def undo(
    session: Session,
    user_id: UUID,
    change_id: int,
    handlers: Mapping[str, Callable[[Session, Change], None]],
) -> Change | None:
    """Take a change back. None when there is no such change of this user. Handlers raise
    NotDone when there is nothing left to put back: it must not look done when it was not."""
    lock_user(session, user_id)
    change = session.scalar(select(Change).where(Change.id == change_id, Change.user_id == user_id))
    if change is None or change.undone_at is not None:
        return change
    if change.before is None or change.kind not in handlers:
        raise NotDone("这一条不能撤销")
    later = session.scalar(
        select(Change.id)
        .where(
            Change.user_id == user_id,
            Change.subject == change.subject,
            Change.id > change.id,
            Change.undone_at.is_(None),
        )
        .limit(1)
    )
    if later is not None:
        raise NotDone("后来又改过，要先撤销后面那次")
    handlers[change.kind](session, change)
    change.undone_at = now()
    # News for the other domains, like the change itself was.
    record(
        session,
        user_id,
        None,
        f"{change.kind}.undone",
        f"undo:{change.id}",
        f"撤销了：{change.text}",
        news=change.news,
    )
    return change
