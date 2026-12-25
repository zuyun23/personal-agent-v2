"""For the pages: what is known, and striking out what is wrong. Anything else is said in the
chat."""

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
from app.domains.memory import interests, notes, people, portrait
from app.domains.memory.models import REMOVED, Note, OtherName, Person, PersonDay
from app.kernel import changes
from app.kernel.changes import Change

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
            "idea": note.idea,
            "quote": note.quote,
        }

    with db.begin() as session:
        about: dict[UUID | None, list[dict[str, Any]]] = {}
        for note in reversed(notes.current(session, me.user_id, today)):
            about.setdefault(note.person_id, []).append(said(note))
        dated: dict[UUID | None, list[dict[str, Any]]] = {}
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
            "days": dated.get(None, []),
            "portrait": portrait.shown(session, me.user_id, today),
        }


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
        note = notes.by_ref(session, me.user_id, ref)
        return notes.end(session, me.user_id, None, note, how=REMOVED)

    return _write(me, db, hub, do)


@router.post("/notes/{ref}/still")
def still(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        return notes.still(session, None, notes.by_ref(session, me.user_id, ref))

    return _write(me, db, hub, do)


@router.delete("/days/{id}")
def drop_day(id: UUID, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        day = session.get(PersonDay, id)
        if day is None or day.user_id != me.user_id:
            raise NotDone("没有记过这个日子")
        person = session.get_one(Person, day.person_id) if day.person_id else None
        return people.drop_day(session, me.user_id, None, person, day.what)

    return _write(me, db, hub, do)


class Switch(BaseModel):
    on: bool


@router.get("/interests")
def talked_about(me: Me, db: Db) -> dict[str, Any]:
    with db.begin() as session:
        today = now().astimezone(ZoneInfo(me.timezone)).date()
        found = interests.current(session, me.user_id, today)
        return {
            "on": interests.is_on(session, me.user_id),
            "interests": [
                {
                    "id": one.ref,
                    "name": one.area,
                    "days": len(one.days),
                    "last": one.last.isoformat(),
                    "things": [{"name": name, "days": days} for name, days in one.in_order()],
                    "said": [{"day": day.isoformat(), "quote": quote} for day, quote in one.said],
                }
                for one in found
            ],
        }


@router.put("/interests")
def turn(this: Switch, me: Me, db: Db, hub: News) -> dict[str, bool]:
    with db.begin() as session:
        lock_user(session, me.user_id)
        interests.switch(session, me.user_id, this.on)
    hub.tell(me.user_id)
    return {"on": this.on}


@router.delete("/interests/{ref}")
def unhear(ref: str, me: Me, db: Db, hub: News, thing: str | None = None) -> dict[str, Any]:
    """`thing`: only this one of it."""

    def do(session: Session) -> Change:
        return interests.unhear(session, me.user_id, None, ref, thing)

    return _write(me, db, hub, do)
