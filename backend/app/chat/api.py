import json
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app.accounts.api import Me
from app.chat import pictures, store
from app.core.clock import now
from app.core.http import STILL_HERE, Db, News, event_stream, heard
from app.core.text import Sent

router = APIRouter(prefix="/api", tags=["chat"])


class Say(BaseModel):
    # Made by the device. Sending the same one again is safe.
    client_id: UUID
    text: Sent = Field(default="", max_length=8000)
    # Sent before, see `send_picture`. A picture says enough without words.
    pictures: list[UUID] = Field(default_factory=list, max_length=pictures.MOST_AT_ONCE)

    @model_validator(mode="after")
    def not_empty(self) -> "Say":
        self.text = self.text.strip()
        if not self.text and not self.pictures:
            raise ValueError("消息是空的")
        if len(set(self.pictures)) < len(self.pictures):
            raise ValueError("同一张图片写了两次")
        return self


@router.get("/messages")
def messages(
    me: Me,
    db: Db,
    before: Annotated[str | None, Query(pattern=r"^\d{1,18}-\d{1,18}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> dict[str, Any]:
    """The chat, oldest first. `before` is the place of the oldest message already shown."""
    place = None
    if before is not None:
        first, second = before.split("-")
        place = (int(first), int(second))
    with db.begin() as session:
        found = store.timeline(session, me.user_id, place, limit + 1)
    more = len(found) > limit
    return {"messages": found[-limit:], "more": more}


@router.post("/messages", status_code=202)
async def say(body: Say, me: Me, request: Request, db: Db, hub: News) -> Any:
    try:
        message = await db.run(
            lambda s: store.told(s, me.user_id, body.client_id, body.text, body.pictures)
        )
    except pictures.Missing as missing:
        ids = [str(id) for id in missing.ids]
        return JSONResponse({"detail": "图片要重新上传", "missing": ids}, 409)
    request.app.state.runner.wake(me.user_id)
    hub.tell(me.user_id)  # The user's other devices show it too.
    return message


@router.post("/pictures", status_code=201)
async def send_picture(id: UUID, me: Me, request: Request, db: Db) -> dict[str, Any]:
    """The body is the picture. The device names it, and then names it in a message."""
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > pictures.MOST_BYTES:
            raise HTTPException(413, "图片太大了，最大 8 MB")
    try:
        ready = await pictures.opened(pictures.prepare, bytes(body))
    except pictures.Unreadable:
        raise HTTPException(422, "这张图打不开") from None
    return await db.run(lambda s: pictures.shown(pictures.keep(s, me.user_id, id, *ready)))


@router.get("/pictures/{id}")
def picture(id: UUID, me: Me, db: Db) -> Response:
    with db.begin() as session:
        jpeg = pictures.content(session, me.user_id, id)
    if jpeg is None:
        raise HTTPException(404, "没有这张图")
    headers = {"Cache-Control": "private, max-age=31536000, immutable"}
    return Response(jpeg, media_type="image/jpeg", headers=headers)


@router.post("/turns/{turn_id}/retry", status_code=202)
async def retry(turn_id: UUID, me: Me, request: Request, db: Db) -> dict[str, Any]:
    turn = await db.run(lambda s: store.retry(s, me.user_id, turn_id))
    if turn is None:
        raise HTTPException(409, "这条不需要重试")
    request.app.state.runner.wake(me.user_id)
    return {"id": str(turn.id), "status": turn.status, "error": None}


@router.get("/turns/{turn_id}/events")
async def events(
    turn_id: UUID, me: Me, db: Db, hub: News, after: Annotated[int, Query(ge=0)] = 0
) -> StreamingResponse:
    """What happens in a turn, as server-sent events, from the one numbered `after` on. Ends
    with `done` or `failed`."""
    if await db.run(lambda s: store.owned_turn(s, me.user_id, turn_id)) is None:
        raise HTTPException(404, "没有这条")

    async def stream() -> AsyncIterator[str]:
        last = after
        with hub.listen(turn_id) as news:
            while True:
                news.clear()
                found, over = await db.run(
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
                if not found and not await heard(news):
                    yield STILL_HERE

    return event_stream(stream())
