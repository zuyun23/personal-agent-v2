import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.accounts.api import Me
from app.chat import store
from app.db import now

# Something is sent at least this often, so that a dead connection is noticed.
KEEP_ALIVE = 15

router = APIRouter(prefix="/api", tags=["chat"])


class Say(BaseModel):
    # Made by the device. Sending the same one again is safe.
    client_id: UUID
    text: str = Field(min_length=1, max_length=8000)

    @field_validator("text")
    @classmethod
    def not_blank(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("消息是空的")
        return text.strip()


@router.get("/messages")
def messages(
    me: Me,
    request: Request,
    before: Annotated[str | None, Query(pattern=r"^\d{1,18}-\d{1,18}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> dict[str, Any]:
    """The chat, oldest first. `before` is the place of the oldest message already shown."""
    place = None
    if before is not None:
        first, second = before.split("-")
        place = (int(first), int(second))
    with request.app.state.db.begin() as session:
        found = store.timeline(session, me.user_id, place, limit + 1)
    more = len(found) > limit
    return {"messages": [store.shown(m, t) for m, t in found[-limit:]], "more": more}


@router.post("/messages", status_code=202)
async def say(body: Say, me: Me, request: Request) -> dict[str, Any]:
    state = request.app.state
    message = await state.db.run(
        lambda s: store.shown(*store.say(s, me.user_id, body.client_id, body.text))
    )
    state.runner.wake(me.user_id)
    return message


@router.post("/turns/{turn_id}/retry", status_code=202)
async def retry(turn_id: UUID, me: Me, request: Request) -> dict[str, Any]:
    state = request.app.state
    turn = await state.db.run(lambda s: store.retry(s, me.user_id, turn_id))
    if turn is None:
        raise HTTPException(409, "这条不需要重试")
    state.runner.wake(me.user_id)
    return {"id": str(turn.id), "status": turn.status, "error": None}


@router.get("/turns/{turn_id}/events")
async def events(
    turn_id: UUID, me: Me, request: Request, after: Annotated[int, Query(ge=0)] = 0
) -> StreamingResponse:
    """What happens in a turn, as server-sent events, from the one numbered `after` on. Ends
    with `done` or `failed`."""
    state = request.app.state
    if await state.db.run(lambda s: store.owned_turn(s, me.user_id, turn_id)) is None:
        raise HTTPException(404, "没有这条")

    async def stream() -> AsyncIterator[str]:
        last = after
        with state.hub.listen(turn_id) as news:
            while True:
                news.clear()
                found, over = await state.db.run(
                    lambda s, last=last: store.events_after(s, turn_id, last)
                )
                for event in found:
                    last = event.seq
                    # How long ago, not when: the device's clock may be off.
                    age = max(0, round((now() - event.created_at).total_seconds() * 1000))
                    data = json.dumps({**event.data, "age": age}, ensure_ascii=False)
                    yield f"id: {event.seq}\nevent: {event.kind}\ndata: {data}\n\n"
                if over:
                    return
                if not found:
                    try:
                        await asyncio.wait_for(news.wait(), KEEP_ALIVE)
                    except TimeoutError:
                        yield ": still here\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
