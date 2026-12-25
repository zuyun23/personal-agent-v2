"""Payment notices from the phone and bills come in here, and the page of the book reads and
changes it with the same functions as the assistant."""

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Annotated, Any
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.accounts.api import Me
from app.core.clock import now
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.money import balances, bill_files, bills, book, findings, imports, months, notices
from app.domains.money.models import APPS, TEXT, Entry
from app.domains.money.notices import Told
from app.domains.money.same import waiting
from app.domains.money.tools import CATEGORIES, Category, Kind
from app.domains.money.totals import add_up, between, month_of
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


class Sorting(BaseModel):
    id: str
    category: Category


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
        days = month_of(date.fromisoformat(f"{month}-01"))
        rows = between(session, me.user_id, *days)
        waits = waiting(session, rows)
        totals, told = add_up(rows, waits), imports.sources(session, rows)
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
            "entries": [_shown(entry, waits) | told[entry.id] for entry in rows],
            "bills": imports.kept(session, me.user_id),
        }


@router.get("/overview")
def overview(me: Me, db: Db) -> dict[str, Any]:
    with db.begin() as session:
        today = now().astimezone(book.zone_of(session, me.user_id)).date()
        found = months.look(session, me.user_id, today)
        mean = months.usual(found)
        return {
            "places": [_place(one) for one in balances.held(session, me.user_id)],
            "month": _going(found) if found.looked_at else None,
            "usual": mean
            and {
                "months": [f"{first:%Y-%m}" for first in mean.months],
                "spent": mean.spent,
                "earned": mean.earned,
                "left": mean.left,
            },
            "months": [
                {
                    "month": f"{one.first:%Y-%m}",
                    "entries": one.entries,
                    "spent": one.totals.net,
                    "earned": one.totals.earned,
                    "fair": one.fair,
                    "reason": months.reason(one, mean, today),
                }
                for one in found.all
            ],
        }


def _place(one: balances.Held) -> dict[str, Any]:
    return {
        "id": balances.ref(one.place),
        "name": one.place.name,
        "owed": one.place.owed,
        "cents": one.cents,
        "day": one.day.isoformat(),
    }


def _going(found: months.Months) -> dict[str, Any]:
    """The month that is looked at, day by day, beside the one before."""
    this, course = found.looked_at, months.course(found)
    return {
        "month": f"{this.first:%Y-%m}",
        "days": this.last.day,
        "spent": this.totals.net,
        "earned": this.totals.earned,
        "received": this.totals.received,
        "waiting": this.totals.waiting,
        "categories": [{"name": n, "cents": c} for n, c in this.totals.categories.items()],
        "ends": [{"app": APPS[app], "day": day.isoformat()} for app, day in found.ends],
        "line": course.line,
        "before": course.before,
        "compared": course.compared
        and dict(zip(("day", "now", "before"), course.compared, strict=True)),
    }


class Telling(BaseModel):
    cents: int = Field(ge=0, lt=10**11)


@router.patch("/places/{ref}")
def tell(ref: str, new: Telling, me: Me, db: Db, hub: News) -> dict[str, Any]:
    """How much there is now."""

    def do(session: Session) -> Change | None:
        today = now().astimezone(book.zone_of(session, me.user_id)).date()
        place = balances.by_ref(session, me.user_id, ref)
        _, change = balances.tell(session, me.user_id, None, today, place=place, cents=new.cents)
        return change

    return _receipt(me, db, hub, do)


@router.delete("/places/{ref}")
def no_longer(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        return balances.remove(session, None, balances.by_ref(session, me.user_id, ref))

    return _receipt(me, db, hub, do)


def _receipt(me: Me, db: Database, hub: News, do: Callable[[Session], Change | None]):
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            change = do(session)
            answer = {"receipt": changes.shown(change) if change else None}
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return answer


class Switch(BaseModel):
    on: bool


class Confirming(BaseModel):
    said: str | None = Field(None, max_length=TEXT)


@router.get("/findings")
def noticed(me: Me, db: Db) -> dict[str, Any]:
    """What the payments show, each with those that show it."""
    with db.begin() as session:
        today = now().astimezone(book.zone_of(session, me.user_id)).date()
        found = findings.current(session, me.user_id, today)
        ids = {id for one in found for id in one.entries}
        rows = {e.id: e for e in book.by_ids(session, me.user_id, ids)}
        return {
            "on": findings.is_on(session, me.user_id),
            "findings": [
                {
                    "id": f"f{one.id}",
                    "text": one.text,
                    "figures": one.figures,
                    "said": one.said,
                    "confirmed": one.confirmed_at is not None,
                    "entries": [_shown(rows[id], {}) for id in reversed(one.entries) if id in rows],
                }
                for one in found
            ],
        }


@router.put("/findings")
def turn(this: Switch, me: Me, db: Db, hub: News) -> dict[str, bool]:
    with db.begin() as session:
        lock_user(session, me.user_id)
        findings.switch(session, me.user_id, this.on)
    hub.tell(me.user_id)
    return {"on": this.on}


@router.post("/findings/{ref}/confirm")
def confirm(ref: str, this: Confirming, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        return findings.confirm(session, findings.by_ref(session, me.user_id, ref), this.said)

    return _receipt(me, db, hub, do)


@router.delete("/findings/{ref}")
def drop(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> Change:
        return findings.drop(session, findings.by_ref(session, me.user_id, ref))

    return _receipt(me, db, hub, do)


@router.post("/notices")
def notice(new: Notice, me: Me, db: Db, hub: News) -> dict[str, Any]:
    told = Told(**new.model_dump())
    with db.begin() as session:
        lock_user(session, me.user_id)
        entry, is_new = notices.notice(session, me.user_id, told)
        waits = waiting(session, [entry]) if entry else {}
        answer = {"new": is_new, "entry": _shown(entry, waits) if entry else None}
    if is_new:
        hub.tell(me.user_id)
    return answer


# A long one takes seconds: one at a time, and not on the threads that everything else needs.
_reading = ThreadPoolExecutor(1, "bills")


@router.post("/bills")
async def bill(
    me: Me,
    request: Request,
    db: Db,
    hub: News,
    x_name: Annotated[str, Header()] = "",
    x_password: Annotated[str, Header()] = "",
) -> dict[str, Any]:
    """The body is the file. What it is called and the password of the zip come in headers, so
    that they stand in no address and no log, written like one, for they may be any text."""
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > bill_files.MOST_BYTES:
            raise HTTPException(413, "文件超过 10 MB。分几段时间导出，再一份一份导入")
    read = partial(bill_files.read, bytes(body), unquote(x_password))
    try:
        sheet = await asyncio.get_running_loop().run_in_executor(_reading, read)
    except bill_files.Unreadable as reason:
        raise HTTPException(422, str(reason)) from None

    def take_in(session: Session) -> dict[str, Any]:
        lock_user(session, me.user_id)
        change = bills.take_in(session, me.user_id, sheet, unquote(x_name))
        if change is None:
            return {"receipt": None, "said": "这份账单里的都已经导入过了，没有新的"}
        return {"receipt": changes.shown(change), "bill": change.before["bill"]}

    answer = await db.run(take_in)
    if answer["receipt"]:
        hub.tell(me.user_id)
    newest = max(row.at for row in sheet.rows)
    return {**answer, "month": f"{newest:%Y-%m}"}


class Going(BaseModel):
    also: list[str] = Field([], max_length=20_000)


@router.get("/bills/{id}")
def effects(id: int, me: Me, db: Db) -> dict[str, Any]:
    """What would become of the book without this bill."""
    try:
        with db.begin() as session:
            bill, change = imports.by_id(session, me.user_id, id)
            found = imports.effects(session, bill, change)
            return {
                "called": imports.called(bill),
                "go": len(found.go),
                "changed": [_shown(entry, {}) for entry in found.changed],
                "said": len(found.said),
                "others": len(found.others),
            }
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None


@router.post("/bills/{id}/undo")
def take_out(id: int, this: Going, me: Me, db: Db, hub: News) -> dict[str, Any]:
    """`also`: which of those that the user changed since are to go too."""
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            bill, change = imports.by_id(session, me.user_id, id)
            imports.let_go(session, imports.effects(session, bill, change).changed, this.also)
            undoing = {change.kind: imports.undo_imported}
            answer = changes.shown(changes.undo(session, me.user_id, change.id, undoing))
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return {"receipt": answer}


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


@router.post("/sort")
def sort(this: Sorting, me: Me, db: Db, hub: News) -> dict[str, Any]:
    """All that was paid to the same one as this."""

    def do(session: Session) -> tuple[Entry, Change]:
        entry = book.by_ref(session, me.user_id, this.id)
        return entry, book.sort_payee(session, entry, this.category)

    return _write(me, db, hub, do)


@router.post("/merge")
def merge(these: Merging, me: Me, db: Db, hub: News) -> dict[str, Any]:
    def do(session: Session) -> tuple[Entry, Change]:
        entries = [book.by_ref(session, me.user_id, id) for id in these.ids]
        return book.merge(session, me.user_id, None, entries)

    return _write(me, db, hub, do)
