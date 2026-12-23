"""For the page on the phone: look, tick off, cancel. Anything else is said in the chat."""

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.accounts.api import Me
from app.core.db import lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.reminders import service
from app.domains.reminders.models import Reminder
from app.kernel import changes

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


class End(BaseModel):
    why: Literal["done", "cancelled"]


def _shown(reminder: Reminder) -> dict[str, Any]:
    when = reminder.schedule
    return {
        "id": service.ref(reminder),
        "kind": "task" if reminder.instruction else "reminder" if when else "todo",
        "text": reminder.text,
        "instruction": reminder.instruction,
        "repeats": str(when) if when and when.repeat != "once" else None,
        "next": reminder.next_at.isoformat() if reminder.next_at else None,
        "told": reminder.told_at.isoformat() if reminder.told_at else None,
    }


@router.get("")
def reminders(me: Me, db: Db) -> dict[str, list[dict[str, Any]]]:
    with db.begin() as session:
        return {"reminders": [_shown(r) for r in service.current(session, me.user_id)]}


@router.post("/{ref}/end")
def end(ref: str, body: End, me: Me, db: Db, hub: News) -> dict[str, Any]:
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            reminder = service.by_ref(session, me.user_id, ref)
            change = service.end(session, me.user_id, None, reminder, done=body.why == "done")
            receipt = changes.shown(change)
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return receipt
