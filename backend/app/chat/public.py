"""What the domains may use of the chat, and all they may import of it. Every function works in
the caller's transaction and returns plain data."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.chat.models import Message, Turn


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
    """In the order in which they ended: the first ones after a number, or the last ones up to
    one. An exchange never changes its number, so whoever reads on misses nothing and reads
    nothing twice."""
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
        query = query.where(Turn.closed_seq <= (up_to or 0)).order_by(Turn.closed_seq.desc())
    found = [
        Exchange(
            turn.closed_seq,
            turn.id,
            asked.text if asked else None,
            said.text if said else None,
            (asked or said).created_at if asked or said else turn.created_at,
        )
        for turn, asked, said in session.execute(query)
    ]
    return found if after is not None else found[::-1]
