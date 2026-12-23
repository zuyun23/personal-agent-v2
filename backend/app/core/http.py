"""What the endpoints of every layer share: the database and the hub, and event streams."""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.responses import StreamingResponse

from app.core.db import Database
from app.core.hub import Hub

# Something is sent at least this often, so that a dead connection is noticed.
KEEP_ALIVE = 15
STILL_HERE = ": still here\n\n"


def _db(request: Request) -> Database:
    return request.app.state.db


def _hub(request: Request) -> Hub:
    return request.app.state.hub


Db = Annotated[Database, Depends(_db)]
News = Annotated[Hub, Depends(_hub)]


async def heard(news: asyncio.Event, every: float = KEEP_ALIVE) -> bool:
    """Wait for news, but no longer than the connection may stay silent."""
    try:
        await asyncio.wait_for(news.wait(), every)
        return True
    except TimeoutError:
        return False


def event_stream(stream: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
