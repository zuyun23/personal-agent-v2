"""Old talk by what it is about. A question and its answer are one piece; what it means is worked
out in the background, the latest first, and kept in the database: years of talk take the small
model many minutes, too long to do again at each start."""

import asyncio
import logging
import time
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.accounts.models import User
from app.chat.models import Message, TalkMeaning
from app.kernel.domain import Chore, Kit
from app.llm.meanings import Meanings

# Characters read of the question and of the answer. More takes longer and blurs what it is about.
QUESTION, ANSWER = 300, 200
AT_ONCE = 8
log = logging.getLogger(__name__)
# Seconds one round goes on. What is left then is done in the next one.
ROUND = 60


def _made_by(meanings: Meanings) -> str:
    return f"{meanings.name} {QUESTION}+{ANSWER}"


def closest(
    session: Session,
    meanings: Meanings,
    user_id: UUID,
    asked: str,
    when: Sequence[ColumnElement[bool]],
    most: int,
) -> list[list[Message]]:
    """The talks nearest to it, best first, each with question and answer. `when` is about
    Message. Those not worked out yet are left out: the latest are the first to be there."""
    rows = session.execute(
        select(Message.place, TalkMeaning.vector)
        .join(TalkMeaning, TalkMeaning.question_id == Message.id)
        .where(TalkMeaning.user_id == user_id, TalkMeaning.made_by == _made_by(meanings), *when)
        .where(TalkMeaning.vector != b"")
        .order_by(Message.seq.desc())
    ).all()
    near = meanings.closest([vector for _, vector in rows], asked, most) or ()
    places = [rows[i].place for i in near]
    talks: dict[int, list[Message]] = {place: [] for place in places}
    for message in session.scalars(
        select(Message)
        .where(Message.user_id == user_id, Message.place.in_(places))
        .order_by(Message.seq)
    ):
        talks[message.place].append(message)
    return list(talks.values())


def _left(session: Session, meanings: Meanings, most: int) -> Sequence[Any]:
    """Only what has been answered. What the assistant said unasked is not in it: that is about
    how things were on that day."""
    answer = aliased(Message)
    done = exists().where(
        TalkMeaning.question_id == Message.id, TalkMeaning.made_by == _made_by(meanings)
    )
    return session.execute(
        select(
            Message.id,
            Message.user_id,
            func.left(Message.text, QUESTION).label("question"),
            func.left(answer.text, ANSWER).label("answer"),
        )
        .join(
            answer,
            and_(
                answer.user_id == Message.user_id,
                answer.place == Message.place,
                answer.role == "assistant",
            ),
        )
        .where(Message.role == "user", Message.text != "", ~done)
        .order_by(Message.seq.desc())
        .limit(most)
    ).all()


def chores(kit: Kit, meanings: Meanings) -> Sequence[Chore]:
    made_by = _made_by(meanings)

    async def work_out(_: str) -> None:
        until = time.monotonic() + ROUND
        while time.monotonic() < until:
            some = await kit.db.run(lambda s: _left(s, meanings, AT_ONCE))
            if not some:
                return
            texts = [f"{one.question}\n{one.answer}" for one in some]
            vectors = await asyncio.to_thread(_read, meanings, texts)
            await kit.db.run(lambda s: _keep(s, some, vectors, made_by))  # noqa: B023

    def due(session: Session, _: Any) -> list[str]:
        return ["talks"] if _left(session, meanings, 1) else []

    return [Chore("what talks mean", due, work_out, every=30, limit=ROUND * 3)]


def _read(meanings: Meanings, texts: Sequence[str]) -> list[bytes]:
    """One that cannot be read must not keep the others from it: it is passed over for good."""
    try:
        return meanings.read(texts)
    except Exception as error:
        found = []
        for text in texts:
            try:
                found += meanings.read([text])
            except Exception:
                found.append(b"")
        if not any(found):
            raise  # Then it is the model.
        log.warning("%d talks passed over: %s", found.count(b""), type(error).__name__)
        return found


def _keep(session: Session, some: Sequence[Any], vectors: Sequence[bytes], made_by: str) -> None:
    # An account may have been deleted meanwhile, with all it said. It goes before its messages.
    users = {one.user_id for one in some}
    session.execute(
        select(User.id).where(User.id.in_(users)).with_for_update(read=True, key_share=True)
    )
    there = set(
        session.scalars(
            select(Message.id)
            .where(Message.id.in_([one.id for one in some]))
            .with_for_update(read=True, key_share=True)
        )
    )
    rows = [
        {"question_id": one.id, "user_id": one.user_id, "made_by": made_by, "vector": vector}
        for one, vector in zip(some, vectors, strict=True)
        if one.id in there
    ]
    if rows:
        new = insert(TalkMeaning).values(rows)
        same = {"made_by": new.excluded.made_by, "vector": new.excluded.vector}
        session.execute(new.on_conflict_do_update(index_elements=["question_id"], set_=same))
