"""For the pages: what is known, striking out what is wrong, and moving it to where it belongs.
Anything else is said in the chat."""

from collections.abc import Callable
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.api import Me
from app.core import dates
from app.core.clock import now
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.memory import notes, people, portrait
from app.domains.memory.models import Note, OtherName, Person, PersonDay
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.topics import TOPICS

router = APIRouter(prefix="/api/memory", tags=["memory"])


@router.get("")
def known(me: Me, db: Db) -> dict[str, Any]:
    zone = ZoneInfo(me.timezone)
    today = now().astimezone(zone).date()

    def said(note: Note) -> dict[str, Any]:
        return {
            "id": notes.ref(note),
            "text": note.text,
            "said": note.said_at.astimezone(zone).date().isoformat(),
            "until": note.until.isoformat() if note.until else None,
            "doubted": note.doubted_at is not None,
            "quote": note.quote,
            "topic": note.topic,
        }

    with db.begin() as session:
        about: dict[UUID | None, list[dict[str, Any]]] = {}
        for note in reversed(notes.current(session, me.user_id, today)):
            about.setdefault(note.person_id, []).append(said(note))
        dated: dict[UUID, list[dict[str, Any]]] = {}
        for when, day, _ in people.coming(session, me.user_id, today):
            dated.setdefault(day.person_id, []).append(
                {
                    "id": str(day.id),
                    "what": day.what,
                    "date": str(day.yearly),
                    "next": when.isoformat(),
                    "away": dates.away(when, today),
                }
            )
        others: dict[UUID, list[str]] = {}
        for name in session.scalars(select(OtherName).where(OtherName.user_id == me.user_id)):
            others.setdefault(name.person_id, []).append(name.name)
        everyone = session.scalars(
            select(Person).where(Person.user_id == me.user_id).order_by(Person.created_at)
        )
        return {
            "people": [
                {
                    "id": str(person.id),
                    "name": person.name,
                    "relation": person.relation,
                    "other_names": others.get(person.id, []),
                    "days": dated.get(person.id, []),
                    "notes": about.get(person.id, []),
                }
                for person in everyone
                if person.relation or person.id in dated or person.id in about
            ],
            "notes": about.get(None, []),
            "portrait": portrait.shown(session, me.user_id, today),
            "topics": [{"key": topic.key, "name": topic.name} for topic in TOPICS],
        }


class Moving(BaseModel):
    topic: str | None


@router.patch("/notes/{ref}")
def move_note(ref: str, to: Moving, me: Me, db: Db, hub: News) -> dict[str, Any]:
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            note = notes.by_ref(session, me.user_id, ref)
            notes.move(note, to.topic)
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return {}


def _write(me: Me, db: Database, hub: News, do: Callable[[Session], Change]) -> dict[str, Any]:
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            receipt = changes.shown(do(session))
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return {"receipt": receipt}


@router.delete("/notes/{ref}")
def end_note(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        return notes.end(session, me.user_id, None, notes.by_ref(session, me.user_id, ref))

    return _write(me, db, hub, do)


@router.delete("/days/{id}")
def drop_day(id: UUID, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        day = session.get(PersonDay, id)
        if day is None or day.user_id != me.user_id:
            raise NotDone("没有记过这个日子")
        person = session.get_one(Person, day.person_id)
        return people.drop_day(session, me.user_id, None, person, day.what)

    return _write(me, db, hub, do)
