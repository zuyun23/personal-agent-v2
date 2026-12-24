"""Puts each note about the user under the side of life it belongs to, for the pages to show.

Apart from reading the chat, so that notes that came another way, or were kept before there were
topics, are sorted all the same."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select

from app.core.db import lock_user
from app.domains.memory.models import Note
from app.domains.memory.prompts import SORT
from app.kernel.domain import Chore, Kit
from app.kernel.topics import TOPICS, Topic
from app.llm.ask import ask_json, attempt
from app.llm.model import Model

AT_ONCE = 40
# One condition for finding, asking and writing: were they different, the same notes could be
# due for ever.
WAITING = (Note.sorted_by.is_(None), Note.ended_at.is_(None), Note.person_id.is_(None))


class _Place(BaseModel):
    id: int
    topic: str | None = None


class _Places(BaseModel):
    notes: list[_Place]


async def places(
    model: Model, texts: dict[int, str], topics: Sequence[Topic]
) -> dict[int, str | None]:
    """The key of a topic, or none, for each text the model said something about."""
    numbered = dict(enumerate(texts, 1))
    asked = {
        "topics": [
            {"key": topic.key, "name": topic.name, "about": topic.about} for topic in topics
        ],
        "notes": [{"id": n, "text": texts[id]} for n, id in numbered.items()],
    }
    found = await ask_json(model, "sort notes", SORT, asked, _Places)
    keys = {topic.key for topic in topics}
    return {
        numbered[place.id]: place.topic if place.topic in keys else None
        for place in found.notes
        if place.id in numbered
    }


def chores(kit: Kit) -> Sequence[Chore]:
    def due(session, at: datetime) -> Sequence[UUID]:
        return session.scalars(select(Note.user_id).where(*WAITING).distinct()).all()

    def gather(session, user_id: UUID) -> dict[int, str]:
        rows = select(Note.id, Note.text).where(Note.user_id == user_id, *WAITING)
        found = session.execute(rows.order_by(Note.id).limit(AT_ONCE))
        return {id: text for id, text in found}

    def put(session, user_id: UUID, asked: dict[int, str], found: dict[int, str | None]) -> None:
        lock_user(session, user_id)
        # The user may have moved one meanwhile, or it may be gone. One without an answer stays
        # where it was before it was reworded, and is not asked about again: it can be moved.
        for note in session.scalars(select(Note).where(Note.id.in_(asked), *WAITING)):
            note.topic, note.sorted_by = found.get(note.id, note.topic), "model"

    async def do(user_id: UUID) -> None:
        waiting = await kit.db.run(lambda s: gather(s, user_id))
        if not waiting:
            return
        found = await attempt(places(kit.model, waiting, TOPICS), "sort notes")
        await kit.db.run(lambda s: put(s, user_id, waiting, found or {}))
        kit.hub.tell(user_id)

    return [Chore("sort notes", due, do)]
