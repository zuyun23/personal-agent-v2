"""A name that was kept wrong, put right in everything written about that person: their notes and
the portrait. Left with the wrong name, a note was ended for being wrong, with all else it said."""

import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.memory.models import NOTE, Note, OtherName, Person, Portrait

type Swaps = list[list[Any]]  # What it said and what it says now, of a note with its id before.


def put_right(session: Session, person: Person, was: str, name: str) -> dict[str, Swaps]:
    """Returns what `put_back` needs."""
    if len(was) < 2:
        return {}  # 林 is in 园林 and 森林 as well.
    right = _speller(session, person, was, name)
    notes = session.scalars(select(Note).where(Note.person_id == person.id)).all()
    changed = []
    for note in notes:
        old, new = note.text, right(note.text)
        if note.ended_at is None and new != old and len(new) <= NOTE:
            note.text = new
            changed.append([note.id, old, new])
    # It is written anew only some time later, and shows the wrong name until then.
    about, pictured = {note.id for note in notes}, []
    portrait = session.get(Portrait, person.user_id)
    if portrait is not None:
        old = [one["text"] for one in portrait.sentences if about & set(one["notes"])]
        pictured = [[text, right(text)] for text in old if right(text) != text]
        _say_instead(portrait, pictured)
    return {"notes": changed, "portrait": pictured}


def put_back(session: Session, user_id: UUID, before: dict[str, Any]) -> None:
    for id, old, new in before.get("notes", ()):
        note = session.get(Note, id)
        if note is not None and note.text == new:
            note.text = old
    portrait = session.get(Portrait, user_id)
    if portrait is not None:
        _say_instead(portrait, [[new, old] for old, new in before.get("portrait", ())])


def _say_instead(portrait: Portrait, swaps: Swaps) -> None:
    told = dict(swaps)
    portrait.sentences = [
        one | {"text": told.get(one["text"], one["text"])} for one in portrait.sentences
    ]


def _speller(session: Session, person: Person, was: str, name: str) -> Callable[[str], str]:
    """Puts `name` for `was`, but not inside a longer name that is right: 李明明, when 李明 was
    meant to be 李明明, or when 李明明 is somebody else."""
    names = {
        name,
        *session.scalars(select(Person.name).where(Person.user_id == person.user_id)),
        *session.scalars(select(OtherName.name).where(OtherName.user_id == person.user_id)),
    }
    longer = sorted((n for n in names if was in n and n != was), key=len, reverse=True)
    either = re.compile("|".join(map(re.escape, [*longer, was])))
    return lambda text: either.sub(lambda m: name if m[0] == was else m[0], text)
