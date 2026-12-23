"""What every page needs whatever it shows: news that something changed, and taking a change
back."""

import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.accounts import service as accounts
from app.accounts.api import Me
from app.core.errors import NotDone
from app.core.http import KEEP_ALIVE, STILL_HERE, Db, News, event_stream, heard
from app.kernel import changes, notices

router = APIRouter(prefix="/api", tags=["shared"])

MOST_NOTICES = 50
CHECK_SECONDS = 300


@router.get("/updates")
async def updates(
    me: Me, db: Db, hub: News, every: Annotated[int, Query(ge=5, le=120)] = KEEP_ALIVE
) -> StreamingResponse:
    """Says that something changed, not what: a new message, an answer, a receipt. The device
    then reads again what it shows. `every`: something comes at least that often, in seconds.
    A phone in a pocket wants it less often than a page, to save its battery."""

    async def stream() -> AsyncIterator[str]:
        with hub.listen(me.user_id) as news:
            # What changed between the last look and now was told to nobody.
            news.set()
            checked = time.monotonic()
            while True:
                # One that was shut out meanwhile hears no more.
                if time.monotonic() - checked > CHECK_SECONDS:
                    if not await db.run(lambda s: accounts.let_in(s, me.device_id)):
                        return
                    checked = time.monotonic()
                if await heard(news, every):
                    news.clear()
                    yield "event: changed\ndata: {}\n\n"
                else:
                    yield STILL_HERE

    return event_stream(stream())


@router.get("/notices")
def told(
    me: Me, db: Db, after: Annotated[int | None, Query(ge=0)] = None
) -> dict[str, list[dict[str, Any]] | int]:
    """What came after the notice numbered `after`. Without it, only the number to go on from:
    a new device does not want to hear of everything there ever was."""
    with db.begin() as session:
        if after is None:
            return {"notices": [], "last": notices.last(session, me.user_id)}
        found = notices.after(session, me.user_id, after, MOST_NOTICES)
        return {
            "notices": [notices.shown(notice) for notice in found],
            "last": found[-1].id if found else after,
        }


@router.post("/changes/{change_id}/undo")
async def undo(change_id: int, me: Me, request: Request, db: Db, hub: News) -> dict[str, Any]:
    handlers = request.app.state.undo
    try:
        change = await db.run(lambda s: changes.undo(s, me.user_id, change_id, handlers))
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    if change is None:
        raise HTTPException(404, "没有这条")
    hub.tell(me.user_id)
    return changes.shown(change)
