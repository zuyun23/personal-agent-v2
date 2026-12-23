"""What every page needs whatever it shows: news that something changed, and taking a change
back."""

from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.accounts.api import Me
from app.core.errors import NotDone
from app.core.http import STILL_HERE, Db, News, event_stream, heard
from app.kernel import changes

router = APIRouter(prefix="/api", tags=["shared"])


@router.get("/updates")
async def updates(me: Me, hub: News) -> StreamingResponse:
    """Says that something changed, not what: a new message, an answer, a receipt. The device
    then reads again what it shows."""

    async def stream() -> AsyncIterator[str]:
        with hub.listen(me.user_id) as news:
            # What changed between the last look and now was told to nobody.
            news.set()
            while True:
                if await heard(news):
                    news.clear()
                    yield "event: changed\ndata: {}\n\n"
                else:
                    yield STILL_HERE

    return event_stream(stream())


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
