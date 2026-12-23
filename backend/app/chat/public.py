"""What the domains may use of the chat, and all they may import of it. Every function works in
the caller's transaction and returns plain data."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.chat.models import Message, Turn
from app.chat.store import SILENT, post
from app.core.clock import now

# What stands for a message without words. What is on the pictures is not what the user said.
ONLY_PICTURES = "（发来图片，没有写字）"

__all__ = ["SILENT", "Exchange", "ask", "exchanges", "last_said", "post"]


@dataclass(frozen=True)
class Exchange:
    """A turn that has ended: what the user said, if it began with that, and the answer, if
    there was one."""

    number: int  # Read on from here.
    turn_id: UUID
    question: str | None
    answer: str | None
    at: datetime


def exchanges(
    session: Session,
    user_id: UUID,
    *,
    after: int | None = None,
    up_to: int | None = None,
    limit: int,
) -> list[Exchange]:
    """In the order in which they ended: the first ones after a number, or the last ones, up to
    one if that is given. An exchange never changes its number, so whoever reads on misses
    nothing and reads nothing twice."""
    question, answer = aliased(Message), aliased(Message)
    query = (
        select(Turn, question, answer)
        .outerjoin(question, question.id == Turn.question_id)
        .outerjoin(answer, answer.id == Turn.answer_id)
        .where(Turn.user_id == user_id, Turn.closed_seq.is_not(None))
        .limit(limit)
    )
    if after is not None:
        query = query.where(Turn.closed_seq > after).order_by(Turn.closed_seq)
    else:
        if up_to is not None:
            query = query.where(Turn.closed_seq <= up_to)
        query = query.order_by(Turn.closed_seq.desc())
    found = [
        Exchange(
            turn.closed_seq,
            turn.id,
            (asked.text or ONLY_PICTURES) if asked else None,
            said.text if said else None,
            (asked or said).created_at if asked or said else turn.created_at,
        )
        for turn, asked, said in session.execute(query)
    ]
    return found if after is not None else found[::-1]


def last_said(session: Session, user_id: UUID) -> datetime | None:
    """When the user last wrote."""
    return session.scalar(
        select(Message.created_at)
        .where(Message.user_id == user_id, Message.role == "user")
        .order_by(Message.place.desc())
        .limit(1)
    )


def ask(
    session: Session,
    user_id: UUID,
    *,
    key: str,
    origin: str,
    title: str,
    instruction: str,
    expires_at: datetime,
) -> bool:
    """Have the assistant do something and say the result in the chat, with a notice. It can
    look things up but change nothing. When it ends with SILENT, nothing is said at all. Not
    begun by `expires_at`, it is not done any more, and that is said. False when there is one
    for this occasion already. The runner finds it by itself."""
    made = session.scalar(
        insert(Turn)
        .values(
            user_id=user_id,
            key=key,
            origin=origin,
            title=title[:60],
            instruction=instruction,
            expires_at=expires_at,
            created_at=now(),
        )
        .on_conflict_do_nothing(index_elements=["user_id", "key"])
        .returning(Turn.id)
    )
    return made is not None
