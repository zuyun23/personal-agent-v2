"""Everything the chat reads and writes. Each function is one transaction's work, or part of
one of the caller's."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, delete, exists, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.chat import pictures
from app.chat.models import MESSAGE_SEQ, Message, Turn, TurnEvent
from app.core.clock import now
from app.core.db import lock_user
from app.kernel import changes, notices

# Taken up this often without an end, it is given up: it may be what stops the server.
MOST_ATTEMPTS = 5
# Before what nobody waits for is tried again.
RESTS = [timedelta(minutes=m) for m in (2, 5, 15, 30)]
# What the model answers when an instruction leaves it to it whether there is anything to say.
SILENT = "没有要说的"
EARLIER_PICTURES, EARLIER_PICTURE_CHARS = 6, 800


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
    # What is on the pictures sent with it, as `pictures.words` has it.
    pictures: tuple[str, ...] = ()


@dataclass(frozen=True)
class Work:
    """A turn picked up to be answered."""

    turn_id: UUID
    user_id: UUID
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
    unasked: bool = False
    # The question, when it came with pictures. They may still have to be read.
    with_pictures: UUID | None = None


def say(
    session: Session, user_id: UUID, client_id: UUID, text: str, with_pictures: Sequence[UUID] = ()
) -> tuple[Message, Turn]:
    """Store a message and the turn that will answer it. The same client_id again returns the
    first ones, whatever became of the pictures. Raises pictures.Missing."""
    lock_user(session, user_id)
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
        pictures.bind(session, user_id, message_id, with_pictures)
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
    sent = pictures.of_messages(session, [m.id for m, _ in found if m.role == "user"])
    return [
        shown(m, turn, receipts.get(turn.id, []) if turn else [], sent.get(m.id, ()))
        for m, turn in found
    ]


def told(
    session: Session, user_id: UUID, client_id: UUID, text: str, with_pictures: Sequence[UUID] = ()
) -> dict[str, Any]:
    """`say`, and the message as the device gets it back."""
    message, turn = say(session, user_id, client_id, text, with_pictures)
    return shown(message, turn, [], pictures.of_messages(session, [message.id])[message.id])


def owned_turn(session: Session, user_id: UUID, turn_id: UUID) -> Turn | None:
    return session.scalar(select(Turn).where(Turn.id == turn_id, Turn.user_id == user_id))


def waiting(session: Session) -> list[tuple[UUID, bool]]:
    """Whose turns wait, and whether they are answers (True) or done in the background."""
    asked = Turn.question_id.is_not(None)
    found = select(Turn.user_id, asked).where(Turn.status == "queued", _rested()).distinct()
    return [(user_id, answers) for user_id, answers in session.execute(found)]


def _rested() -> ColumnElement[bool]:
    return or_(Turn.rests_until.is_(None), Turn.rests_until <= now())


def take_next(session: Session, user_id: UUID, answers: bool, history: int) -> Work | None:
    """Take up the user's oldest waiting turn of one of the two sorts."""
    if not answers:
        lock_user(session, user_id)  # It may turn out to be too late, and that is said.
    asked = Turn.question_id.is_not(None)
    turn = session.scalar(
        select(Turn)
        .where(Turn.user_id == user_id, Turn.status == "queued", asked if answers else ~asked)
        .where(_rested())
        .order_by(Turn.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if turn is None:
        return None
    if turn.expires_at and turn.expires_at < now():
        _end_badly(session, turn, 1, "late")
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
    before = session.execute(earlier).all()
    sent = pictures.of_messages(session, [m.id for m, _ in before] + [turn.question_id])
    seen = _pictures_before([m.id for m, _ in before], sent)
    return Work(
        turn_id=turn.id,
        user_id=user_id,
        timezone=user.timezone,
        question=question,
        earlier=[
            Line(m.role, m.text, m.created_at, origin not in (None, "user"), seen.get(m.id, ()))
            for m, origin in reversed(before)
        ],
        transcript=list(turn.transcript),
        steps=list(turn.steps),
        usage=list(turn.usage),
        attempt=turn.attempts,
        last_event=last_event or 0,
        unasked=not answers,
        already_done=[] if turn.transcript else changes.texts(session, _receipts(turn)),
        with_pictures=turn.question_id if turn.question_id in sent else None,
    )


def _pictures_before(
    latest_first: Sequence[UUID], sent: dict[UUID, list[pictures.Picture]]
) -> dict[UUID, tuple[str, ...]]:
    """The last few of the chat with what is on them, shortened, and the others by name."""
    left, seen = EARLIER_PICTURES, {}
    for id in latest_first:
        for picture in reversed(sent.get(id, ())):
            most = EARLIER_PICTURE_CHARS if left > 0 else 0
            seen[id] = (pictures.words(picture, most), *seen.get(id, ()))
            left -= 1
    return seen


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
    turn.status, turn.error, turn.transcript = "done", None, []
    if not turn.question_id and _nothing_to_say(text):
        _close(session, turn)
        return
    answer = _say_for(session, turn, text)
    _close(session, turn)
    if not turn.question_id:
        notices.notify(session, turn.user_id, turn.key, "chat", turn.title or "", plain(text))
    receipts = changes.of_turns(session, [turn.id]).get(turn.id, [])
    add_event(session, turn.id, seq, "done", {"message": shown(answer, turn, receipts)})


def post(session: Session, user_id: UUID, *, key: str, origin: str, text: str) -> bool:
    """The assistant says something unasked, in the chat and with a notice. A turn of its own,
    already done: so it is read, found and shown like any other answer. The caller holds the
    user's lock. False when there is one for this occasion already."""
    turn_id = session.scalar(
        insert(Turn)
        .values(user_id=user_id, key=key, origin=origin, status="done")
        .values(created_at=now(), started_at=now())
        .on_conflict_do_nothing(index_elements=["user_id", "key"])
        .returning(Turn.id)
    )
    if turn_id is None:
        return False
    turn = session.get_one(Turn, turn_id)
    _say_for(session, turn, text)
    _close(session, turn)
    notices.notify(session, user_id, key, "chat", plain(text), "")
    return True


def _nothing_to_say(text: str) -> bool:
    """The answer also holds what was said along the way ("我先查一下"), and sometimes a reason,
    so one line that says it is enough."""
    lines = (line.strip(" 。.*") for line in text.splitlines())
    return any(line.endswith(SILENT) and len(line) <= len(SILENT) + 5 for line in lines)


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


def fail(
    session: Session,
    work: Work,
    seq: int,
    error: str,
    *,
    start_over: bool,
    back_in: timedelta | None = None,
) -> None:
    """`back_in` is how long the model will be away, when that is known."""
    lock_user(session, work.user_id)
    turn = session.get_one(Turn, work.turn_id, with_for_update=True)
    if turn.status != "running" or turn.attempts != work.attempt:
        return  # The answer was stored after all; only the word of it was lost.
    back = _full_minute(now() + back_in) if back_in else None
    too_late = back and turn.expires_at and back > turn.expires_at
    may_wait = not start_over and not too_late and turn.attempts < MOST_ATTEMPTS
    if not turn.question_id and may_wait:
        # Nobody is waiting: the model may be back in a while.
        turn.status, turn.rests_until = "queued", back or now() + RESTS[turn.attempts - 1]
        return
    turn.rests_until = back
    if start_over:
        turn.transcript = []
        # Steps that stored something stay: a retry only tells of them, see `already_done`.
        turn.steps = turn.steps if _receipts(turn) else []
    _end_badly(session, turn, seq, error)


def _end_badly(session: Session, turn: Turn, seq: int, error: str) -> None:
    turn.status, turn.error = "failed", error
    if not turn.question_id:
        # There is no question to show it under.
        text = f"{turn.title}这次没有做成。"
        if error == "late":
            text = f"{turn.title}这次没有做：等到能做的时候，已经太晚了。"
        elif error == "model" and turn.rests_until:
            text = f"{turn.title}这次没有做：模型额度用完了。"
        _say_for(session, turn, text)
        notices.notify(session, turn.user_id, turn.key, "chat", turn.title or "", text)
    _close(session, turn)
    add_event(session, turn.id, seq, "failed", {"error": error, "until": _until(turn)})


def _full_minute(at: datetime) -> datetime:
    """The next one: said without the seconds, it is not to be too early."""
    return (at + timedelta(seconds=59)).replace(second=0, microsecond=0)


def _until(turn: Turn) -> str | None:
    """Before this it is no use to try a failed one again."""
    failed = turn.status == "failed" and turn.rests_until
    return turn.rests_until.isoformat() if failed else None


def plain(text: str) -> str:
    """Without the marks that only make sense on a page."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^[ \t]*(#+|>|\|?[-:| ]{3,}$)[ \t]*", "", text, flags=re.MULTILINE)
    return re.sub(r"\n{2,}", "\n", re.sub(r"[*`]", "", text)).strip()


def _close(session: Session, turn: Turn) -> None:
    turn.finished_at = now()
    turn.seconds = round((turn.finished_at - (turn.started_at or turn.created_at)).total_seconds())
    turn.closed_seq = turn.closed_seq or session.scalar(select(MESSAGE_SEQ.next_value()))
    session.flush()
    session.execute(delete(TurnEvent).where(TurnEvent.turn_id == turn.id))


def retry(session: Session, user_id: UUID, turn_id: UUID) -> Turn | None:
    """Queue a failed turn again. None when it is not this user's or did not fail."""
    lock_user(session, user_id)
    turn = session.scalar(
        update(Turn)
        .where(Turn.id == turn_id, Turn.user_id == user_id, Turn.status == "failed")
        .where(Turn.question_id.is_not(None))
        .values(status="queued", error=None, rests_until=None, started_at=None, finished_at=None)
        .returning(Turn)
    )
    if turn is not None:
        pictures.read_again(session, turn.question_id)
        # The failure is no longer how it ends; the numbers go on, so no device misses one.
        last = session.scalar(select(func.max(TurnEvent.seq)).where(TurnEvent.turn_id == turn_id))
        session.execute(delete(TurnEvent).where(TurnEvent.turn_id == turn_id))
        again = [("status", {"state": "waiting", "label": "排队中"})]
        again += [("step", step) for step in turn.steps]  # These are not done again.
        for seq, (kind, data) in enumerate(again, (last or 0) + 1):
            add_event(session, turn_id, seq, kind, data)
    return turn


def put_back(session: Session) -> None:
    """After a restart nothing is running: queue again what was cut off. It needs no user's
    lock: nobody else is at work yet."""
    running = session.scalars(select(Turn).where(Turn.status == "running").with_for_update()).all()
    for turn in running:
        if turn.attempts < MOST_ATTEMPTS:
            turn.status = "queued"
            continue
        last = session.scalar(select(func.max(TurnEvent.seq)).where(TurnEvent.turn_id == turn.id))
        _end_badly(session, turn, (last or 0) + 1, "internal")


def shown(
    message: Message,
    turn: Turn | None,
    receipts: list[dict[str, Any]] | None = None,
    sent: Sequence[pictures.Picture] = (),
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
            "title": turn.title,
            "receipts": receipts or [],
        }
    else:
        line |= {
            "client_id": str(message.client_id),
            "turn": {
                "id": str(turn.id),
                "status": turn.status,
                "error": turn.error,
                "until": _until(turn),
            },
            "receipts": receipts or [] if turn.answer_id is None else [],
            "pictures": [pictures.shown(picture) for picture in sent],
        }
    return line
