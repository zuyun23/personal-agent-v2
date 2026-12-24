import time
from collections import deque
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.accounts import passwords, service
from app.accounts.models import User
from app.core.db import Database
from app.core.http import Db
from app.core.text import Sent

COOKIE = "agent_session"
COOKIE_AGE = 60 * 60 * 24 * 365
WRONG = "用户名或密码不对"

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
            # All tabs of a browser share the cookie. One still open on the account before must
            # not write into this one: it says whose page it is, and is sent to look again.
            if request.headers.get("x-account", str(user.id)) == str(user.id):
                return SignedIn(user.id, user.name, user.timezone, device_id)
    raise HTTPException(401, "请先登录")


Me = Annotated[SignedIn, Depends(signed_in)]


class Tries:
    """How often something may be tried, over all callers: they cannot be told apart, everyone
    comes through the same tunnel. A try is counted before it is known to be wrong, so that many
    at once do not slip through, and given back when it was right."""

    def __init__(self, most: int = 10, seconds: float = 600) -> None:
        self._most, self._seconds = most, seconds
        self._at: dict[Hashable, deque[float]] = {}

    def take(self, what: Hashable = None) -> None:
        since = time.monotonic() - self._seconds
        for key, at in list(self._at.items()):
            while at and at[0] < since:
                at.popleft()
            if not at:
                del self._at[key]
        at = self._at.setdefault(what, deque())
        if len(at) >= self._most:
            raise HTTPException(429, "试得太多了，过十分钟再来")
        at.append(time.monotonic())

    def give_back(self, what: Hashable = None) -> None:
        if at := self._at.get(what):
            at.pop()


class Limits:
    def __init__(self) -> None:
        self.codes = Tries()
        # By the stored value: a password set anew on the server starts from zero.
        self.passwords = Tries()
        # Apart from those, or a stranger could keep the owner from changing the password.
        self.changes = Tries()
        self.sign_ups = Tries(most=30)


def _limits(request: Request) -> Limits:
    return request.app.state.limits


Limited = Annotated[Limits, Depends(_limits)]


class NameAnswer(BaseModel):
    name: str


class SignInBody(BaseModel):
    name: str = Field(max_length=200)
    password: str = Field(max_length=1000)
    device_name: Sent = Field(default="", max_length=80)


class SignUpBody(SignInBody):
    timezone: str = Field(default="", max_length=80)


async def _remember(request: Request, response: Response, db: Database, token: str) -> None:
    if before := request.cookies.get(COOKIE):
        await db.run(lambda s: service.forget(s, before))
    response.set_cookie(
        COOKIE,
        token,
        max_age=COOKIE_AGE,
        httponly=True,
        samesite="strict",
        secure=request.app.state.settings.cookie_secure,
    )


@router.post("/sign-up")
async def sign_up(
    body: SignUpBody, request: Request, response: Response, db: Db, limits: Limited
) -> NameAnswer:
    if not request.app.state.settings.sign_up_open:
        raise HTTPException(403, "这台服务器没有开放注册，账号要在服务器上建")
    limits.sign_ups.take()
    try:
        secret = await passwords.aside(service.new_password, body.password)
        name, token = await db.run(
            lambda s: service.sign_up(s, body.name, body.timezone, secret, body.device_name)
        )
    except service.Unfit as unfit:
        raise HTTPException(400, str(unfit)) from None
    except service.NameTaken:
        raise HTTPException(409, "这个用户名已经有人用了") from None
    await _remember(request, response, db, token)
    return NameAnswer(name=name)


@router.post("/sign-in")
async def sign_in(
    body: SignInBody, request: Request, response: Response, db: Db, limits: Limited
) -> NameAnswer:
    user = await db.run(lambda s: service.find(s, body.name))
    # That a name exists is no secret: signing up tells as much.
    if user is None or user.password_hash is None:
        raise HTTPException(400, WRONG)
    limits.passwords.take(user.password_hash)
    if not await passwords.aside(passwords.matches, body.password, user.password_hash):
        raise HTTPException(400, WRONG)
    limits.passwords.give_back(user.password_hash)
    token = await db.run(
        lambda s: service.sign_in(s, user.id, user.password_hash, body.device_name)
    )
    if token is None:
        raise HTTPException(400, WRONG)
    await _remember(request, response, db, token)
    return NameAnswer(name=user.name)


class PasswordBody(BaseModel):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


@router.post("/password", status_code=204)
async def change_password(body: PasswordBody, me: Me, db: Db, limits: Limited) -> None:
    was = await db.run(lambda s: s.get_one(User, me.user_id).password_hash)
    limits.changes.take(me.user_id)
    if was is None or not await passwords.aside(passwords.matches, body.current, was):
        raise HTTPException(400, "现在的密码不对")
    limits.changes.give_back(me.user_id)
    try:
        secret = await passwords.aside(service.new_password, body.new)
    except service.Unfit as unfit:
        raise HTTPException(400, str(unfit)) from None
    if not await db.run(
        lambda s: service.set_password(s, me.user_id, secret, was=was, keep=me.device_id)
    ):
        raise HTTPException(409, "密码刚刚在别处改过了")


class PairBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    device_name: Sent = Field(default="", max_length=80)


class PairAnswer(BaseModel):
    name: str
    token: str


@router.post("/pair")
async def pair(body: PairBody, db: Db, limits: Limited) -> PairAnswer:
    """For the phone, which keeps the token itself."""
    limits.codes.take()
    paired = await db.run(lambda s: service.pair(s, body.code, body.device_name))
    if paired is None:
        raise HTTPException(400, "配对码不对，或者已经过期")
    limits.codes.give_back()
    name, token = paired
    return PairAnswer(name=name, token=token)


class CodeAnswer(BaseModel):
    code: str
    minutes: int


@router.post("/pairing-code")
def pairing_code(me: Me, db: Db) -> CodeAnswer:
    with db.begin() as session:
        code = service.code_for(session, me.user_id, me.device_id)
    if code is None:
        raise HTTPException(401, "请先登录")
    return CodeAnswer(code=code, minutes=int(service.CODE_LIFETIME.total_seconds()) // 60)


class DeviceAnswer(BaseModel):
    id: UUID
    name: str
    is_phone: bool
    last_seen_at: datetime
    here: bool


@router.get("/devices")
def devices(me: Me, db: Db) -> list[DeviceAnswer]:
    with db.begin() as session:
        return [
            DeviceAnswer(
                id=device.id,
                name=device.name,
                is_phone=device.is_phone,
                last_seen_at=device.last_seen_at,
                here=device.id == me.device_id,
            )
            for device in service.devices(session, me.user_id)
        ]


@router.delete("/devices/{device_id}", status_code=204)
def remove(device_id: UUID, me: Me, db: Db) -> None:
    """Gone already is as good."""
    with db.begin() as session:
        service.shut_out(session, me.user_id, device_id)


class MeAnswer(BaseModel):
    id: UUID
    name: str
    timezone: str


@router.get("/me")
def me(me: Me) -> MeAnswer:
    return MeAnswer(id=me.user_id, name=me.name, timezone=me.timezone)


@router.post("/sign-out", status_code=204)
def sign_out(me: Me, db: Db, response: Response) -> None:
    with db.begin() as session:
        service.sign_out(session, me.user_id, me.device_id)
    response.delete_cookie(COOKIE)
