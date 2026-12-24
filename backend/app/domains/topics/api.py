"""For the pages: which sides of the user's life there are, what is where, and doing by hand
what can be said in the chat."""

from collections.abc import Callable, Sequence
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.accounts.api import Me
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.topics import service
from app.domains.topics.models import ABOUT, NAME
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.things import Things


class New(BaseModel):
    name: str = Field(min_length=1, max_length=NAME)


class Other(BaseModel):
    """Only what was changed."""

    name: str = Field("", min_length=1, max_length=NAME)
    about: str = Field("", max_length=ABOUT)


class Place(BaseModel):
    topic: str | None


def router(sources: Sequence[Things]) -> APIRouter:
    router = APIRouter(prefix="/api/topics", tags=["topics"])

    @router.get("")
    def topics(me: Me, db: Db) -> dict[str, Any]:
        with db.begin() as session:
            shown = service.look(session, me.user_id, sources)
        return {
            "topics": [
                {
                    "key": side.key,
                    "name": side.name,
                    # None for those everyone has, or which of the user's own it is.
                    "number": side.number,
                    "about": side.about if side.own else "",
                    "looking": side.key in shown.looking,
                }
                for side in shown.sides
            ],
            "places": shown.places,
        }

    @router.post("")
    def add(new: New, me: Me, db: Db, hub: News) -> dict[str, Any]:
        made: dict[str, Any] = {}

        def do(session: Session) -> Change | None:
            topic, change = service.save(session, me.user_id, None, new.name)
            made["key"] = service.ref(topic)
            return change

        return _write(me, db, hub, do) | made

    @router.patch("/{ref}")
    def change(ref: str, new: Other, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session) -> Change | None:
            topic = service.by_ref(session, me.user_id, ref)
            fields = new.model_dump(exclude_unset=True)
            return service.save(session, me.user_id, None, topic=topic, **fields)[1]

        return _write(me, db, hub, do)

    @router.delete("/{ref}")
    def remove(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session) -> Change:
            return service.remove(session, None, service.by_ref(session, me.user_id, ref))

        return _write(me, db, hub, do)

    @router.put("/things/{ref}")
    def move(ref: str, to: Place, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session) -> Change | None:
            return service.move(session, me.user_id, None, sources, ref, to.topic)

        return {"said": "本来就放在这里"} | _write(me, db, hub, do)

    return router


def _write(
    me: Me, db: Database, hub: News, do: Callable[[Session], Change | None]
) -> dict[str, Any]:
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            change = do(session)
            receipt = changes.shown(change) if change else None
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return {"receipt": receipt}
