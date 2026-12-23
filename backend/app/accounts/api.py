import time
from collections import deque
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.accounts import service
from app.core.text import Sent

COOKIE = "agent_session"
COOKIE_AGE = 60 * 60 * 24 * 365
# Wrong codes the server accepts, over all callers, before it stops listening for a while.
WRONG_CODES, WRONG_WINDOW = 10, 600

router = APIRouter(prefix="/api", tags=["accounts"])


@dataclass(frozen=True)
class SignedIn:
    user_id: UUID
    name: str
    timezone: str
    device_id: UUID


def signed_in(request: Request) -> SignedIn:
    """The phone sends its token in a header; the web page keeps it in a cookie."""
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "bearer" or not token:
        token = request.cookies.get(COOKIE, "")
    if token:
        with request.app.state.db.begin() as session:
            found = service.signed_in(session, token)
            if found is not None:
                user, device_id = found
                return SignedIn(user.id, user.name, user.timezone, device_id)
    raise HTTPException(401, "请先配对这台设备")


Me = Annotated[SignedIn, Depends(signed_in)]


class PairBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    device_name: Sent = Field(default="", max_length=80)
    # A phone asks for the token itself; a browser gets a cookie that scripts cannot read.
    want_token: bool = False


class PairAnswer(BaseModel):
    name: str
    token: str | None = None


class MeAnswer(BaseModel):
    name: str
    timezone: str


class WrongCodes:
    def __init__(self) -> None:
        self._at: deque[float] = deque()

    def too_many(self) -> bool:
        while self._at and time.monotonic() - self._at[0] > WRONG_WINDOW:
            self._at.popleft()
        return len(self._at) >= WRONG_CODES

    def add(self) -> None:
        self._at.append(time.monotonic())


@router.post("/pair")
def pair(body: PairBody, request: Request, response: Response) -> PairAnswer:
    wrong: WrongCodes = request.app.state.wrong_codes
    if wrong.too_many():
        raise HTTPException(429, "试错太多次了，过十分钟再来")
    with request.app.state.db.begin() as session:
        paired = service.pair(session, body.code, body.device_name, body.want_token)
        if paired is None:
            wrong.add()
            raise HTTPException(400, "配对码不对，或者已经过期")
        device, token = paired
        user = session.get_one(service.User, device.user_id)
        name = user.name
    if body.want_token:
        return PairAnswer(name=name, token=token)
    response.set_cookie(
        COOKIE,
        token,
        max_age=COOKIE_AGE,
        httponly=True,
        samesite="strict",
        secure=request.app.state.settings.cookie_secure,
    )
    return PairAnswer(name=name)


@router.get("/me")
def me(me: Me) -> MeAnswer:
    return MeAnswer(name=me.name, timezone=me.timezone)


@router.post("/sign-out", status_code=204)
def sign_out(me: Me, request: Request, response: Response) -> None:
    with request.app.state.db.begin() as session:
        service.sign_out(session, me.device_id)
    response.delete_cookie(COOKIE)
