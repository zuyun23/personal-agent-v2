"""For the page on the phone and the buttons under a notification: look, tick off, put off,
cancel. Anything else is said in the chat."""

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from app.accounts.api import Me
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.reminders import service
from app.domains.reminders.models import Reminder
from app.kernel import changes
from app.kernel.changes import Change

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


class Seen(BaseModel):
    """What was on the screen when it was touched. It may be old: see `service.answer`."""

    # The notification.
    notice: int | None = None
    # `told` of the reminder, as the page got it.
    told: AwareDatetime | None = None


class End(Seen):
    why: Literal["done", "cancelled"]


class Later(Seen):
    minutes: int = Field(60, ge=1, le=1440)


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
    def do(session: Session, reminder: Reminder) -> Change:
        return service.end(session, me.user_id, None, reminder, done=body.why == "done")

    return _write(me, db, hub, ref, body.why, body, do)


@router.post("/{ref}/later")
def later(ref: str, body: Later, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session, reminder: Reminder) -> Change | None:
        return service.later(session, me.user_id, reminder, body.minutes)

    return _write(me, db, hub, ref, "later", body, do)


def _write(
    me: Me,
    db: Database,
    hub: News,
    ref: str,
    action: str,
    seen: Seen,
    do: Callable[[Session, Reminder], Change | None],
) -> dict[str, Any]:
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            change = service.answer(
                session, me.user_id, ref, action, do, notice=seen.notice, told=seen.told
            )
            receipt = changes.shown(change) if change else None
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return {"receipt": receipt}
