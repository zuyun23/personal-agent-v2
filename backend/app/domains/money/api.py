"""For the phone: payment notices come in here, and the page of the book reads and changes it
with the same functions as the assistant."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.accounts.api import Me
from app.core.clock import now
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.money import book
from app.domains.money.models import TEXT, Entry
from app.domains.money.tools import CATEGORIES, Category, Kind
from app.kernel import changes
from app.kernel.changes import Change

router = APIRouter(prefix="/api/money", tags=["money"])

LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)


class Notice(BaseModel):
    key: str = Field(pattern=r"^[\w.:-]{8,80}$")
    app: str = Field(pattern=r"^[a-z0-9_]{1,20}$")
    cents: int = Field(gt=0, lt=10**11)
    out: bool
    at: AwareDatetime
    payee: str | None = Field(None, max_length=200)
    words: str = Field(pattern=r"^[^\x00-\x1f]{1,20}$")

    @field_validator("at")
    @classmethod
    def _at(cls, at: AwareDatetime) -> AwareDatetime:
        if not LONG_AGO <= at <= now() + timedelta(days=1):
            raise ValueError("手机的时间不对")
        return at


class Changing(BaseModel):
    cents: int | None = Field(None, gt=0, lt=10**11)
    kind: Kind | None = None
    category: Category | None = None
    text: str | None = Field(None, max_length=TEXT)
    day: date | None = None
    separate: bool = False


class Merging(BaseModel):
    ids: list[str] = Field(min_length=2, max_length=10)


def _shown(entry: Entry, waits: dict[int, Entry]) -> dict[str, Any]:
    other = waits.get(entry.id)
    return {
        "id": book.ref(entry),
        "day": entry.day.isoformat(),
        "at": entry.at.isoformat() if entry.at else None,
        "cents": entry.cents,
        "kind": entry.kind,
        "category": entry.category,
        "text": entry.text,
        "payee": entry.payee,
        # Not counted as long as this says what it may be the same as.
        "maybe": book.ref(other) if other else None,
    }


@router.get("")
def month(
    me: Me, db: Db, month: Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]
) -> dict[str, Any]:
    with db.begin() as session:
        days = book.month_of(date.fromisoformat(f"{month}-01"))
        rows = book.between(session, me.user_id, *days)
        waits = book.waiting(session, rows)
        totals = book.add_up(rows, waits)
        return {
            "month": month,
            "spent": totals.net,
            "refunded": totals.refunded,
            "earned": totals.earned,
            "received": totals.received,
            "unexplained": totals.unexplained,
            "waiting": totals.waiting,
            "categories": [{"name": n, "cents": c} for n, c in totals.categories.items()],
            "all_categories": CATEGORIES,
            "entries": [_shown(entry, waits) for entry in rows],
        }


@router.post("/notices")
def notice(new: Notice, me: Me, db: Db, hub: News) -> dict[str, Any]:
    told = book.Told(**new.model_dump())
    with db.begin() as session:
        lock_user(session, me.user_id)
        entry, is_new = book.notice(session, me.user_id, told)
        waits = book.waiting(session, [entry]) if entry else {}
        answer = {"new": is_new, "entry": _shown(entry, waits) if entry else None}
    if is_new:
        hub.tell(me.user_id)
    return answer


def _write(me: Me, db: Database, hub: News, do: Callable[[Session], tuple[Entry, Change | None]]):
    """A change made on the page, with its receipt, so that the page can offer to undo it, and
    with the payments it now looks the same as, to be merged or not."""
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            entry, change = do(session)
            others = [] if entry.ended_at else book.alike(session, entry)
            answer = {
                "receipt": changes.shown(change) if change else None,
                "maybe_the_same": [_shown(other, {}) for other in others],
            }
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return answer


@router.patch("/entries/{ref}")
def change(ref: str, new: Changing, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> tuple[Entry, Change | None]:
        entry = book.by_ref(session, me.user_id, ref)
        return entry, book.change(session, me.user_id, None, entry, **new.model_dump())

    return _write(me, db, hub, do)


@router.delete("/entries/{ref}")
def remove(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> tuple[Entry, Change]:
        entry = book.by_ref(session, me.user_id, ref)
        return entry, book.remove(session, None, entry)

    return _write(me, db, hub, do)


@router.post("/merge")
def merge(these: Merging, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> tuple[Entry, Change]:
        entries = [book.by_ref(session, me.user_id, id) for id in these.ids]
        return book.merge(session, me.user_id, None, entries)

    return _write(me, db, hub, do)
