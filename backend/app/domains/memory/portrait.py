"""What is known about the user in a few sentences, each with the notes it rests on.

It is written again in the background some time after the notes changed. What is no longer true
does not wait for that: a sentence is shown only as long as all its notes hold."""

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.core.clock import now
from app.core.db import lock_user
from app.domains.memory import notes, people
from app.domains.memory.models import Note, Person, Portrait
from app.domains.memory.prompts import PORTRAIT
from app.kernel.domain import Chore, Kit
from app.llm.ask import ask_json
from app.llm.model import Model, ModelError

log = logging.getLogger(__name__)

# Fewer notes say more by themselves.
ENOUGH = 3
MOST, LONGEST = 4, 60
# Between two versions, unless there is nothing left to show of the last one.
REST = timedelta(hours=2)


@dataclass(frozen=True)
class Known:
    id: int
    text: str
    said: date
    about: str | None = None


class _Sentence(BaseModel):
    text: str
    notes: list[int] = Field(default_factory=list)


class _Sentences(BaseModel):
    sentences: list[_Sentence]


async def write(model: Model, known: Sequence[Known]) -> list[dict[str, Any]]:
    asked = {
        "notes": [
            {"id": n, "text": one.text, "said": one.said}
            | ({"about": one.about} if one.about else {})
            for n, one in enumerate(known, 1)
        ]
    }
    found = await ask_json(model, "portrait", PORTRAIT, asked, _Sentences)
    sound = []
    for sentence in found.sentences:
        text = " ".join(sentence.text.split()).rstrip("。；，;,") + "。"
        cited = sorted(set(sentence.notes))
        if len(text) < 2 or len(text) > LONGEST or not cited:
            continue
        if not all(1 <= n <= len(known) for n in cited):
            continue
        rests_on = [known[n - 1] for n in cited]
        if _added(text, " ".join(f"{one.about or ''} {one.text}" for one in rests_on)):
            continue
        sound.append({"text": text, "notes": [one.id for one in rests_on]})
    return sound[:MOST]


# Slips that can be found without understanding a word: a figure, a reason, or a day counted from
# today, which is wrong tomorrow.
_TELLING = re.compile(
    r"\d+(?:\.\d+)?|因为|所以|为了|由于|[今明去后]年|[今明昨后]天|[上下本这]个?(?:月|周|星期)"
)


def _added(text: str, said: str) -> bool:
    """Whether it has something of that kind that nobody said."""
    return not set(_TELLING.findall(text.replace(",", ""))) <= set(
        _TELLING.findall(said.replace(",", ""))
    )


def shown(session: Session, user_id: UUID, today: date) -> list[dict[str, Any]]:
    """The sentences that are still true, with the refs of their notes."""
    portrait = session.get(Portrait, user_id)
    if portrait is None:
        return []
    return _true(portrait, notes.holding(session, user_id, today))


def _true(portrait: Portrait, holding: Sequence[Note]) -> list[dict[str, Any]]:
    refs = {note.id: notes.ref(note) for note in holding}
    return [
        {"text": sentence["text"], "notes": [refs[id] for id in sentence["notes"]]}
        for sentence in portrait.sentences
        if all(id in refs for id in sentence["notes"])
    ]


def _known(session: Session, user: User, holding: Sequence[Note]) -> list[Known]:
    zone = ZoneInfo(user.timezone)
    names = {
        person.id: people.called(session, person)
        for person in session.scalars(select(Person).where(Person.user_id == user.id))
    }
    return [
        Known(note.id, note.text, note.said_at.astimezone(zone).date(), names.get(note.person_id))
        for note in holding
    ]


def _mark(known: Sequence[Known]) -> str:
    whole = "\n".join(f"{one.id} {one.about or ''}" for one in known)
    return hashlib.sha256(whole.encode()).hexdigest()


def _due(session: Session, user: User, at: datetime) -> list[Known]:
    """What to write it from, if it is to be written now."""
    today = at.astimezone(ZoneInfo(user.timezone)).date()
    holding = notes.holding(session, user.id, today)
    if len(holding) < ENOUGH:
        return []
    known = _known(session, user, holding)
    portrait = session.get(Portrait, user.id)
    if portrait is None:
        return known
    if portrait.of == _mark(known):
        return []
    empty = not _true(portrait, holding)
    return known if empty or at - portrait.made_at >= REST else []


def chores(kit: Kit) -> Sequence[Chore]:
    def due(session: Session, at: datetime) -> list[UUID]:
        return [user.id for user in session.scalars(select(User)) if _due(session, user, at)]

    def gather(session: Session, user_id: UUID) -> list[Known]:
        user = session.get(User, user_id)
        return _due(session, user, now()) if user else []

    def put(session: Session, user_id: UUID, mark: str, sentences: list[dict[str, Any]]) -> None:
        lock_user(session, user_id)
        portrait = session.get(Portrait, user_id) or Portrait(user_id=user_id)
        # Also when nothing came of it: then it waits until something is different.
        portrait.sentences, portrait.of, portrait.made_at = sentences, mark, now()
        session.add(portrait)

    async def do(user_id: UUID) -> None:
        known = await kit.db.run(lambda s: gather(s, user_id))
        if not known:
            return
        try:
            sentences = await write(kit.model, known)
        except (ModelError, ValidationError) as error:
            if isinstance(error, ModelError) and not error.its_own:
                raise  # The model is away: later.
            log.warning("no portrait: %s", type(error).__name__)
            sentences = []
        # The mark is of what it was written from, not of what there is by now.
        await kit.db.run(lambda s: put(s, user_id, _mark(known), sentences))
        kit.hub.tell(user_id)

    return [Chore("portrait", due, do, every=20)]
