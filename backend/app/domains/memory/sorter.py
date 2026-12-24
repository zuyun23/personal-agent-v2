"""Puts each note about the user under the side of life it belongs to, for the pages to show.

Apart from reading the chat, so that notes that came another way, or were kept before there were
topics, are sorted all the same."""

import logging
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.core.db import lock_user
from app.domains.memory.models import Note
from app.domains.memory.prompts import SORT
from app.kernel.domain import Chore, Kit
from app.kernel.topics import TOPICS, Topic
from app.llm.ask import ask_json
from app.llm.model import Model, ModelError

log = logging.getLogger(__name__)

AT_ONCE = 40
# One condition for finding, asking and writing: were they different, the same notes could be
# due for ever.
WAITING = (Note.sorted_by.is_(None), Note.ended_at.is_(None), Note.person_id.is_(None))


class _Place(BaseModel):
    id: int
    topic: str | None = None


class _Places(BaseModel):
    notes: list[_Place]


async def places(model: Model, texts: Sequence[str], topics: Sequence[Topic]) -> list[str | None]:
    """The key of a topic, or none, for each text."""
    asked = {
        "topics": [
            {"key": topic.key, "name": topic.name, "about": topic.about} for topic in topics
        ],
        "notes": [{"id": n, "text": text} for n, text in enumerate(texts, 1)],
    }
    found = await ask_json(model, "sort notes", SORT, asked, _Places)
    keys = {topic.key for topic in topics}
    chosen = {place.id: place.topic for place in found.notes if place.topic in keys}
    return [chosen.get(n) for n in range(1, len(texts) + 1)]


def chores(kit: Kit) -> Sequence[Chore]:
    def due(session, at: datetime) -> Sequence[UUID]:
        return session.scalars(select(Note.user_id).where(*WAITING).distinct()).all()

    def gather(session, user_id: UUID) -> list[tuple[int, str]]:
        rows = select(Note.id, Note.text).where(Note.user_id == user_id, *WAITING)
        return [tuple(row) for row in session.execute(rows.order_by(Note.id).limit(AT_ONCE))]

    def put(session, user_id: UUID, found: dict[int, str | None]) -> None:
        lock_user(session, user_id)
        # The user may have moved one meanwhile, or it may be gone.
        for note in session.scalars(select(Note).where(Note.id.in_(found), *WAITING)):
            note.topic, note.sorted_by = found[note.id], "model"

    async def do(user_id: UUID) -> None:
        waiting = await kit.db.run(lambda s: gather(s, user_id))
        if not waiting:
            return
        try:
            topics = await places(kit.model, [text for _, text in waiting], TOPICS)
        except (ModelError, ValidationError) as error:
            if isinstance(error, ModelError) and not error.its_own:
                raise  # The model is away: later.
            # Not worth asking again and again: they are among all notes, and can be moved.
            log.warning("could not sort %d notes: %s", len(waiting), type(error).__name__)
            topics = [None] * len(waiting)
        found = {id: topic for (id, _), topic in zip(waiting, topics, strict=True)}
        await kit.db.run(lambda s: put(s, user_id, found))
        kit.hub.tell(user_id)

    return [Chore("sort notes", due, do)]
