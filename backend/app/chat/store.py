"""Everything the chat reads and writes. Each function is one transaction's work."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat.models import MESSAGE_SEQ, Message, Turn, TurnEvent
from app.db import now


@dataclass(frozen=True)
class Line:
    """One message as the model will read it."""

    role: str
    text: str
    at: datetime


@dataclass(frozen=True)
class Work:
    """A turn picked up to be answered."""

    turn_id: UUID
    user_id: UUID
    user_name: str
    timezone: str
    question: Line
    earlier: list[Line]
    transcript: list[dict[str, Any]]
    steps: list[dict[str, Any]]
    usage: list[dict[str, Any]]
    started_at: datetime
    last_event: int


def say(session: Session, user_id: UUID, client_id: UUID, text: str) -> tuple[Message, Turn]:
    """Store a message and the turn that will answer it. The same client_id again returns the
    first ones."""
    seq = session.scalar(select(MESSAGE_SEQ.next_value()))
    message_id = session.scalar(
        insert(Message)
        .values(seq=seq, place=seq, user_id=user_id, client_id=client_id, role="user", text=text)
        .on_conflict_do_nothing(index_elements=["user_id", "client_id"])
        .returning(Message.id)
    )
    if message_id is not None:
        session.add(Turn(user_id=user_id, question_id=message_id))
        session.flush()
    row = session.execute(
        select(Message, Turn)
        .join(Turn, Turn.question_id == Message.id)
        .where(Message.user_id == user_id, Message.client_id == client_id)
    ).one()
    return row[0], row[1]


def timeline(
    session: Session, user_id: UUID, before: tuple[int, int] | None, limit: int
) -> list[tuple[Message, Turn | None]]:
    """The newest messages before a point in the chat, oldest first, each with its turn."""
    query = (
        select(Message, Turn)
        .outerjoin(Turn, (Turn.question_id == Message.id) | (Turn.answer_id == Message.id))
        .where(Message.user_id == user_id)
        .order_by(Message.place.desc(), Message.seq.desc())
        .limit(limit)
    )
    if before is not None:
        query = query.where(tuple_(Message.place, Message.seq) < before)
    return [(message, turn) for message, turn in reversed(session.execute(query).all())]


def owned_turn(session: Session, user_id: UUID, turn_id: UUID) -> Turn | None:
    return session.scalar(select(Turn).where(Turn.id == turn_id, Turn.user_id == user_id))


def take_next(session: Session, user_id: UUID, history: int) -> Work | None:
    """Pick up the user's oldest waiting turn."""
    turn = session.scalar(
        select(Turn)
        .where(Turn.user_id == user_id, Turn.status == "queued")
        .order_by(Turn.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if turn is None:
        return None
    turn.status = "running"
    turn.started_at = turn.started_at or now()
    user = session.get_one(User, user_id)
    question = session.get_one(Message, turn.question_id)
    earlier = session.scalars(
        select(Message)
        .where(Message.user_id == user_id, Message.place < question.place)
        .order_by(Message.place.desc(), Message.seq.desc())
        .limit(history)
    ).all()
    last_event = session.scalar(
        select(func.coalesce(func.max(TurnEvent.seq), 0)).where(TurnEvent.turn_id == turn.id)
    )
    return Work(
        turn_id=turn.id,
        user_id=user_id,
        user_name=user.name,
        timezone=user.timezone,
        question=Line("user", question.text, question.created_at),
        earlier=[Line(m.role, m.text, m.created_at) for m in reversed(earlier)],
        transcript=list(turn.transcript),
        steps=list(turn.steps),
        usage=list(turn.usage),
        started_at=turn.started_at,
        last_event=last_event or 0,
    )


def save_progress(
    session: Session,
    turn_id: UUID,
    transcript: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    usage: list[dict[str, Any]],
) -> None:
    session.execute(
        update(Turn)
        .where(Turn.id == turn_id)
        .values(transcript=transcript, steps=steps, usage=usage)
    )


def add_event(session: Session, turn_id: UUID, seq: int, kind: str, data: dict[str, Any]) -> None:
    session.add(TurnEvent(turn_id=turn_id, seq=seq, kind=kind, data=data))


def events_after(session: Session, turn_id: UUID, after: int) -> tuple[list[TurnEvent], bool]:
    """New events, and whether the turn is over (so that no more will come)."""
    # The status first: an event written after it was read is found on the next look.
    over = session.scalar(select(Turn.status).where(Turn.id == turn_id)) in (None, "done", "failed")
    events = session.scalars(
        select(TurnEvent)
        .where(TurnEvent.turn_id == turn_id, TurnEvent.seq > after)
        .order_by(TurnEvent.seq)
    ).all()
    return list(events), over


def finish(
    session: Session, turn_id: UUID, seq: int, text: str, steps: list[dict[str, Any]]
) -> tuple[Message, Turn]:
    """Store the answer. The last event says all the earlier ones did, so they go."""
    turn = session.get_one(Turn, turn_id, with_for_update=True)
    question = session.get_one(Message, turn.question_id)
    answer = Message(
        seq=session.scalar(select(MESSAGE_SEQ.next_value())),
        place=question.place,
        user_id=turn.user_id,
        role="assistant",
        text=text,
    )
    session.add(answer)
    session.flush()
    turn.status, turn.answer_id, turn.error = "done", answer.id, None
    turn.steps, turn.transcript = steps, []
    _close(session, turn)
    add_event(session, turn_id, seq, "done", {"message": shown(answer, turn)})
    return answer, turn


def fail(session: Session, turn_id: UUID, seq: int, error: str, *, start_over: bool) -> None:
    turn = session.get_one(Turn, turn_id, with_for_update=True)
    if turn.status != "running":
        return  # The answer was stored after all; only the word of it was lost.
    turn.status, turn.error = "failed", error
    if start_over:
        turn.transcript, turn.steps = [], []
    _close(session, turn)
    add_event(session, turn_id, seq, "failed", {"error": error})


def _close(session: Session, turn: Turn) -> None:
    turn.finished_at = now()
    turn.seconds = round((turn.finished_at - (turn.started_at or turn.created_at)).total_seconds())
    session.flush()
    session.execute(delete(TurnEvent).where(TurnEvent.turn_id == turn.id))


def retry(session: Session, user_id: UUID, turn_id: UUID) -> Turn | None:
    """Queue a failed turn again. None when it is not this user's or did not fail."""
    turn = session.scalar(
        update(Turn)
        .where(Turn.id == turn_id, Turn.user_id == user_id, Turn.status == "failed")
        .values(status="queued", error=None, started_at=None, finished_at=None)
        .returning(Turn)
    )
    if turn is not None:
        # The failure is no longer how it ends; the numbers go on, so no device misses one.
        last = session.scalar(select(func.max(TurnEvent.seq)).where(TurnEvent.turn_id == turn_id))
        session.execute(delete(TurnEvent).where(TurnEvent.turn_id == turn_id))
        again = [("status", {"state": "waiting", "label": "排队中"})]
        again += [("step", step) for step in turn.steps]  # These are not done again.
        for seq, (kind, data) in enumerate(again, (last or 0) + 1):
            add_event(session, turn_id, seq, kind, data)
    return turn


def put_back(session: Session) -> list[UUID]:
    """After a restart nothing is running: queue what was cut off. Returns whose turns wait."""
    session.execute(update(Turn).where(Turn.status == "running").values(status="queued"))
    return list(session.scalars(select(Turn.user_id).where(Turn.status == "queued").distinct()))


def shown(message: Message, turn: Turn | None) -> dict[str, Any]:
    """A message as the devices get it."""
    line: dict[str, Any] = {
        "id": str(message.id),
        "place": [message.place, message.seq],
        "role": message.role,
        "text": message.text,
        "at": message.created_at.isoformat(),
    }
    if turn is None:
        return line
    if message.role == "assistant":
        line |= {"steps": turn.steps, "seconds": turn.seconds}
    else:
        line |= {
            "client_id": str(message.client_id),
            "turn": {"id": str(turn.id), "status": turn.status, "error": turn.error},
        }
    return line
