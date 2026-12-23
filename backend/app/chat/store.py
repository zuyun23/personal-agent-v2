"""Everything the chat reads and writes. Each function is one transaction's work, or part of
one of the caller's."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, exists, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.chat.models import MESSAGE_SEQ, Message, Turn, TurnEvent
from app.core.clock import now
from app.core.db import lock_user
from app.kernel import changes

# Taken up this often without an end, it is given up: it may be what stops the server.
MOST_ATTEMPTS = 5


class TakenOver(Exception):
    """Another server has taken this turn up; what this one does no longer counts."""


@dataclass(frozen=True)
class Line:
    """One message as the model will read it. The role "task" is an instruction of the program."""

    role: str
    text: str
    at: datetime
    # Said by the assistant without a question before it.
    unasked: bool = False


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
    attempt: int
    last_event: int
    # What this turn had stored before the model refused to go on. Not to be done again.
    already_done: list[str]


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
) -> list[dict[str, Any]]:
    """The newest messages before a point in the chat, oldest first, as the devices get them."""
    query = (
        select(Message, Turn)
        .outerjoin(Turn, (Turn.question_id == Message.id) | (Turn.answer_id == Message.id))
        .where(Message.user_id == user_id)
        .order_by(Message.place.desc(), Message.seq.desc())
        .limit(limit)
    )
    if before is not None:
        query = query.where(tuple_(Message.place, Message.seq) < before)
    found = session.execute(query).all()[::-1]
    receipts = changes.of_turns(session, [turn.id for _, turn in found if turn is not None])
    return [shown(m, turn, receipts.get(turn.id, []) if turn else []) for m, turn in found]


def owned_turn(session: Session, user_id: UUID, turn_id: UUID) -> Turn | None:
    return session.scalar(select(Turn).where(Turn.id == turn_id, Turn.user_id == user_id))


def waiting(session: Session) -> list[tuple[UUID, bool]]:
    """Whose turns wait, and whether they are answers (True) or done in the background."""
    asked = Turn.question_id.is_not(None)
    found = select(Turn.user_id, asked).where(Turn.status == "queued").distinct()
    return [(user_id, answers) for user_id, answers in session.execute(found)]


def take_next(session: Session, user_id: UUID, answers: bool, history: int) -> Work | None:
    """Take up the user's oldest waiting turn of one of the two sorts."""
    asked = Turn.question_id.is_not(None)
    turn = session.scalar(
        select(Turn)
        .where(Turn.user_id == user_id, Turn.status == "queued", asked if answers else ~asked)
        .order_by(Turn.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if turn is None:
        return None
    turn.status = "running"
    turn.started_at = turn.started_at or now()
    turn.attempts += 1
    user = session.get_one(User, user_id)
    earlier = (
        select(Message, Turn.origin)
        .outerjoin(Turn, Turn.answer_id == Message.id)
        .where(Message.user_id == user_id)
        .order_by(Message.place.desc(), Message.seq.desc())
        .limit(history)
    )
    if answers:
        asked_with = session.get_one(Message, turn.question_id)
        question = Line("user", asked_with.text, asked_with.created_at)
        earlier = earlier.where(Message.place < asked_with.place)
    else:
        question = Line("task", turn.instruction or "", now())
        # A question that is still open is for its own turn to answer.
        its = aliased(Turn)
        still_open = select(its.id).where(its.question_id == Message.id, its.status != "done")
        earlier = earlier.where(~exists(still_open))
    last_event = session.scalar(
        select(func.coalesce(func.max(TurnEvent.seq), 0)).where(TurnEvent.turn_id == turn.id)
    )
    return Work(
        turn_id=turn.id,
        user_id=user_id,
        user_name=user.name,
        timezone=user.timezone,
        question=question,
        earlier=[
            Line(m.role, m.text, m.created_at, origin not in (None, "user"))
            for m, origin in reversed(session.execute(earlier).all())
        ],
        transcript=list(turn.transcript),
        steps=list(turn.steps),
        usage=list(turn.usage),
        attempt=turn.attempts,
        last_event=last_event or 0,
        already_done=[] if turn.transcript else changes.texts(session, _receipts(turn)),
    )


def _receipts(turn: Turn) -> list[int]:
    """Of what the turn itself stored. Others may be shown with it, from reading it later."""
    return [id for step in turn.steps for id in step.get("receipts", ())]


def save_progress(
    session: Session,
    work: Work,
    transcript: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    usage: list[dict[str, Any]],
) -> None:
    stored = session.execute(
        update(Turn)
        .where(Turn.id == work.turn_id, Turn.attempts == work.attempt, Turn.status == "running")
        .values(transcript=transcript, steps=steps, usage=usage)
    )
    if stored.rowcount == 0:
        raise TakenOver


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


def finish(session: Session, work: Work, seq: int, text: str) -> None:
    """Store the answer. The last event says all the earlier ones did, so they go."""
    lock_user(session, work.user_id)
    turn = session.get_one(Turn, work.turn_id, with_for_update=True)
    if turn.status != "running" or turn.attempts != work.attempt:
        raise TakenOver
    answer = _say_for(session, turn, text)
    turn.status, turn.error, turn.transcript = "done", None, []
    _close(session, turn)
    receipts = changes.of_turns(session, [turn.id]).get(turn.id, [])
    add_event(session, turn.id, seq, "done", {"message": shown(answer, turn, receipts)})


def _say_for(session: Session, turn: Turn, text: str) -> Message:
    """The assistant's message that ends a turn: after its question, or where the chat is now."""
    seq = session.scalar(select(MESSAGE_SEQ.next_value()))
    question = session.get_one(Message, turn.question_id) if turn.question_id else None
    answer = Message(
        seq=seq,
        place=question.place if question else seq,
        user_id=turn.user_id,
        role="assistant",
        text=text,
    )
    session.add(answer)
    session.flush()
    turn.answer_id = answer.id
    return answer


def fail(session: Session, work: Work, seq: int, error: str, *, start_over: bool) -> None:
    lock_user(session, work.user_id)
    turn = session.get_one(Turn, work.turn_id, with_for_update=True)
    if turn.status != "running" or turn.attempts != work.attempt:
        return  # The answer was stored after all; only the word of it was lost.
    if start_over:
        turn.transcript = []
        # Steps that stored something stay: a retry only tells of them, see `already_done`.
        turn.steps = turn.steps if _receipts(turn) else []
    _end_badly(session, turn, seq, error)


def _end_badly(session: Session, turn: Turn, seq: int, error: str) -> None:
    turn.status, turn.error = "failed", error
    _close(session, turn)
    add_event(session, turn.id, seq, "failed", {"error": error})


def _close(session: Session, turn: Turn) -> None:
    turn.finished_at = now()
    turn.seconds = round((turn.finished_at - (turn.started_at or turn.created_at)).total_seconds())
    turn.closed_seq = turn.closed_seq or session.scalar(select(MESSAGE_SEQ.next_value()))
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


def put_back(session: Session) -> None:
    """After a restart nothing is running: queue again what was cut off. The one writer without
    the user's lock: nobody else is at work yet."""
    running = session.scalars(select(Turn).where(Turn.status == "running").with_for_update()).all()
    for turn in running:
        if turn.attempts < MOST_ATTEMPTS:
            turn.status = "queued"
            continue
        last = session.scalar(select(func.max(TurnEvent.seq)).where(TurnEvent.turn_id == turn.id))
        _end_badly(session, turn, (last or 0) + 1, "internal")


def shown(
    message: Message, turn: Turn | None, receipts: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A message as the devices get it. Receipts are under the answer; if there is none, with
    the question."""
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
        line |= {
            "steps": turn.steps,
            "seconds": turn.seconds,
            "origin": turn.origin,
            "receipts": receipts or [],
        }
    else:
        line |= {
            "client_id": str(message.client_id),
            "turn": {"id": str(turn.id), "status": turn.status, "error": turn.error},
            "receipts": receipts or [] if turn.answer_id is None else [],
        }
    return line
