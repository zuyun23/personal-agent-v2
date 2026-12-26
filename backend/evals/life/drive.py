"""Lets one person live with the whole app while the clock is moved on, and writes down all that
happened, line by line. What is right or wrong is for check.py, which needs no model.

The app is the real one, spoken to like a phone does. Only its background work is done from
here: what is due is looked for every few minutes of that life, and done before time goes on."""

import asyncio
import json
import random
import re
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Hashable
from contextlib import AbstractContextManager, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import uvicorn
from alembic.config import Config
from sqlalchemy import create_engine, func, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import app as app_package
from alembic import command
from app import areas
from app.accounts import service
from app.chat.models import Turn
from app.core import clock
from app.core.config import Settings
from app.core.db import Database
from app.kernel.changes import Change
from app.kernel.domain import Chore, Domain
from app.llm.model import Answer, HttpModel, ModelError
from app.main import create_app
from evals.life.script import Act, Ask, Drop, Edit, End, Event, Pay, Person, Tap, Undo
from evals.reminders import search

STEP = timedelta(minutes=10)
PAGES = {"reminders": "reminders", "memory": "memory", "plans": "plans", "topics": "topics"}
PAGES |= {"overview": "money/overview"}
# Real seconds to wait for a model that is away, and for how often.
AWAY, TRIES = 20.0, 15
BACK = 2  # How often the user answers a question of the assistant in one talk.

type Write = Callable[..., None]


class Time:
    """Moves the clock of this process, and only ever forward."""

    def __init__(self, start: datetime) -> None:
        self._held: AbstractContextManager[None] | None = None
        self.zone = start.tzinfo
        self._go(start)

    def _go(self, to: datetime) -> None:
        self.end()
        self._held = clock.moved_to(to)
        self._held.__enter__()

    def on_to(self, to: datetime) -> None:
        if to > clock.now():
            self._go(to)

    def end(self) -> None:
        if self._held is not None:
            self._held.__exit__(None, None, None)
            self._held = None

    def text(self) -> str:
        return clock.now().astimezone(self.zone).isoformat(timespec="seconds")


class Watched:
    """The model, with what was asked of it counted and what it called written down."""

    def __init__(self, model: Any) -> None:
        self._model, self.calls, self.used, self.cost = model, 0, [0, 0], 0.0
        self.called: list[dict[str, str]] = []

    async def stream(self, *given: Any, **more: Any) -> Answer:
        answer = await self._model.stream(*given, **more)
        self.calls += 1
        self.used[0] += answer.usage.get("prompt_tokens") or 0
        self.used[1] += answer.usage.get("completion_tokens") or 0
        self.cost += float((answer.usage.get("opencode") or {}).get("list_cost") or 0)
        self.called += [{"name": c.name, "arguments": c.arguments} for c in answer.calls]
        return answer

    def taken(self) -> list[dict[str, str]]:
        called, self.called = self.called, []
        return called

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)


class Chores:
    """Does what is due, as the loop of the app would, but in the time of that life."""

    def __init__(self, db: Database, chores: list[Chore], at: Time, write: Write) -> None:
        self._db, self._chores, self._time, self._write = db, chores, at, write
        self._resting: dict[tuple[str, Hashable], tuple[datetime, float]] = {}

    def _due(self, session: Session, at: datetime) -> list[tuple[Chore, Hashable]]:
        rested = (at, 0.0)
        return [
            (chore, key)
            for chore in self._chores
            for key in chore.find(session, at)
            if self._resting.get((chore.name, key), rested)[0] <= at
        ]

    def _queued(self, session: Session, at: datetime) -> bool:
        ready = or_(Turn.rests_until.is_(None), Turn.rests_until <= at)
        waits = or_(Turn.status == "running", (Turn.status == "queued") & ready)
        return bool(session.scalar(select(func.count()).where(waits)))

    def _next(self, session: Session, here: datetime, to: datetime) -> datetime | None:
        """The minute at which something is to be done. Between two looks a thing may have come
        and gone (the hours for reaching out end at some point): so may it for a real server
        that is slow, and it is too short to matter."""
        while here < to:
            there = min(to, here + STEP)
            if self._due(session, there) or self._queued(session, there):
                minute = here.replace(second=1, microsecond=0) + timedelta(minutes=1)
                while minute < there and not (
                    self._due(session, minute) or self._queued(session, minute)
                ):
                    minute += timedelta(minutes=1)
                return min(minute, there)
            here = there
        return None

    async def settle(self) -> None:
        """All that is due now is done, and so are the answers that came of it."""
        for _ in range(30):
            while await self._db.run(lambda s: self._queued(s, clock.now())):  # noqa: ASYNC110
                await asyncio.sleep(0.2)
            due = await self._db.run(lambda s: self._due(s, clock.now()))
            if not due:
                return
            await asyncio.gather(*(self._do(chore, key) for chore, key in due[:4]))
        names = sorted({chore.name for chore, _ in due})
        self._write("trouble", what=f"没完没了地到期：{'、'.join(names)}")

    async def _do(self, chore: Chore, key: Hashable) -> None:
        for _ in range(TRIES):
            try:
                async with asyncio.timeout(chore.limit):
                    await chore.do(key)
                self._resting.pop((chore.name, key), None)
                return
            except ModelError as error:
                if error.its_own:
                    problem = f"ModelError: {error}"
                    break
                problem = f"away: {error}"
                await asyncio.sleep(AWAY)
            except Exception as error:
                problem = f"{type(error).__name__}: {error}"
                break
        self._write("trouble", what=f"后台“{chore.name}”失败：{problem[:300]}")
        _, last = self._resting.get((chore.name, key), (None, 2.5))
        rest = min(last * 4, chore.rest)
        self._resting[chore.name, key] = (clock.now() + timedelta(seconds=rest), rest)

    @property
    def resting(self) -> bool:
        """Whether something went wrong and is to be tried again."""
        return any(until > clock.now() for until, _ in self._resting.values())

    async def until(self, to: datetime, seen: Callable[[], Any]) -> None:
        """Time goes on, and whatever falls due on the way is done at its minute."""
        while there := await self._db.run(lambda s: self._next(s, clock.now(), to)):
            self._time.on_to(there)
            await self.settle()
            await seen()
        self._time.on_to(to)


class Phone:
    def __init__(self, http: httpx.AsyncClient, write: Write, model: Watched) -> None:
        self._http, self._write, self._model = http, write, model
        self._notice = 0
        self._told: list[dict[str, Any]] = []
        self._receipts: list[dict[str, Any]] = []
        self._state: dict[str, Any] = {}

    def holds(self) -> dict[str, Any]:
        """What fingers can touch, for a phone that goes on from here."""
        return {
            "notice": self._notice, "told": self._told,
            "receipts": self._receipts, "state": self._state,
        }  # fmt: skip

    def take(self, held: dict[str, Any]) -> None:
        self._notice, self._told = held["notice"], held["told"]
        self._receipts, self._state = held["receipts"], held["state"]

    async def do(self, act: Act, of: str) -> None:
        """What fingers do. That it could not be done is a finding too: there was nothing to
        touch, or the app said no."""
        problem = ""
        try:
            sent = await self._touch(act)
            if sent.is_error:
                problem = f"{sent.status_code} {sent.text[:200]}"
        except LookupError:
            problem = "没有可以点的"
        self._write("act", of=of, act=repr(act), problem=problem)

    async def _touch(self, act: Act) -> httpx.Response:
        post = self._http.post
        match act:
            case Tap(text, later):
                last = _last(self._told, text, "title", "body")
                body = {"notice": last["id"]} | ({"minutes": later} if later else {"why": "done"})
                how = "later" if later else "end"
                return await post(f"/api/reminders/{last['ref']}/{how}", json=body)
            case End(text):
                there = (await self._http.get("/api/reminders")).json()["reminders"]
                ref = _last(there, text, "text")["id"]
                return await post(f"/api/reminders/{ref}/end", json={"why": "cancelled"})
            case Undo(text):
                return await post(f"/api/changes/{_last(self._receipts, text, 'text')['id']}/undo")
            case Edit(yuan, to):
                entries = [e for e in self._state["entries"] if e["cents"] == round(yuan * 100)]
                url = f"/api/money/entries/{entries[0]['id']}"
                return await self._http.patch(url, json={"cents": round(to * 100)})
            case Drop(text):
                memory = self._state["memory"]
                notes = memory["notes"] + [n for p in memory["people"] for n in p["notes"]]
                ref = _last(notes, text, "text")["id"]
                return await self._http.delete(f"/api/memory/notes/{ref}")
            case Pay(yuan, payee):
                seen = {"key": f"life.{uuid4().hex}", "app": "wechat", "cents": round(yuan * 100)}
                seen |= {"out": True, "at": clock.now().isoformat(), "payee": payee}
                return await post("/api/money/notices", json=seen | {"words": "微信支付"})

    async def say(self, said: str, at: Time, of: str, first: bool) -> str:
        return (await self.say_all((said,), at, of, first))[0]

    async def say_all(self, all_: tuple[str, ...], at: Time, of: str, first: bool) -> list[str]:
        """Sent one after the other, without waiting for what is answered."""
        began, clocked = at.text(), time.monotonic()
        self._model.taken()
        sent = []
        for said in all_:
            message = {"client_id": str(uuid4()), "text": said}
            sent.append(await self._http.post("/api/messages", json=message))
            sent[-1].raise_for_status()
        return [
            await self._heard(said, one.json()["turn"]["id"], of, first, began, clocked)
            for said, one in zip(all_, sent, strict=True)
        ]

    async def _heard(
        self, said: str, turn: str, of: str, first: bool, began: str, clocked: float
    ) -> str:
        shown: dict[str, Any] = {}
        for _ in range(TRIES):
            kind, shown = await self._answer(turn)
            if kind == "done":
                break
            self._write("trouble", what=f"这一轮没答成：{json.dumps(shown, ensure_ascii=False)}")
            await asyncio.sleep(AWAY)
            await self._http.post(f"/api/turns/{turn}/retry")
        message = shown.get("message", {})
        self._receipts += message.get("receipts", [])
        self._write(
            "turn",
            of=of,
            first=first,
            began=began,
            said=said,
            answer=message.get("text", ""),
            message={k: v for k, v in message.items() if k != "text"},
            called=self._model.taken(),
            seconds=round(time.monotonic() - clocked, 1),
        )
        return message.get("text", "")

    async def _answer(self, turn: str) -> tuple[str, dict[str, Any]]:
        kind, data = "", {}
        async with self._http.stream("GET", f"/api/turns/{turn}/events") as events:
            async for line in events.aiter_lines():
                if line.startswith("event: "):
                    kind = line[7:]
                elif line.startswith("data: ") and kind in ("done", "failed"):
                    data = json.loads(line[6:])
        return ("done" if "message" in data else "failed"), data

    async def notices(self) -> None:
        got = (await self._http.get("/api/notices", params={"after": self._notice})).json()
        for notice in got["notices"]:
            self._write("notice", notice=notice)
        self._told += got["notices"]
        self._notice = got["last"]

    async def pages(self, of: str, months: list[str]) -> None:
        state = {name: (await self._http.get(f"/api/{at}")).json() for name, at in PAGES.items()}
        for month in months:
            money = await self._http.get("/api/money", params={"month": month})
            state.setdefault("entries", []).extend(money.json()["entries"])
        self._state = state
        self._write("pages", of=of, state=state)

    async def chat(self) -> None:
        """What nobody asked for is only in the chat itself."""
        place, messages = None, []
        while True:
            more = {"before": place} if place else {}
            got = (await self._http.get("/api/messages", params={"limit": 100} | more)).json()
            messages = got["messages"] + messages
            if not got["more"]:
                break
            place = "-".join(map(str, got["messages"][0]["place"]))
        self._write("chat", messages=messages)


def _last(some: list[dict[str, Any]], text: str, *fields: str) -> dict[str, Any]:
    return [s for s in some if re.search(text, " ".join(str(s[f]) for f in fields))][-1]


async def reply(model: Watched, person: Person, event: Event, talk: list[str]) -> str:
    """What the user says back when asked something. Empty when they just leave it."""
    rules = (
        f"你扮演一个真实的人，在手机上和助手聊天。你是{person.who}。你的说话习惯：{person.style}\n"
        "助手刚才如果在问你，就用一句很短的话回答：答案在“你知道的”里就照着说；里面没有的，"
        "就说“随便”“都行”或者“还不知道”，不要编。助手主动说要多做点什么（再设提醒、记账、"
        "做计划、查东西），就只说“不用”两个字，不要加理由，也不要说以后怎样。"
        "没有在问你，或者只是客气地问还有没有别的事，就只写 END。\n"
        "不提新的要求，不说“你知道的”和对话里都没有的数字、日期、人名，不道谢，不总结。"
        "只写你要发的那句话。"
    )
    known = event.knows or "（没有别的了）"
    asked = f"刚发生的事，你已经说了：{' / '.join(event.say)}\n你知道的：{known}\n\n对话：\n"
    messages = [
        {"role": "system", "content": rules},
        {"role": "user", "content": asked + "\n".join(talk)},
    ]
    allowed = numbers(asked + "\n".join(talk))
    for _ in range(3):
        try:
            answer = await model.stream(messages, think=False, purpose="the user")
            said = answer.text.split("</think>")[-1].strip()
        except ModelError:
            await asyncio.sleep(AWAY)
            continue
        if "END" in said or not said:
            return ""
        if len(said) <= 60 and numbers(said) <= allowed:
            return said
    return "随便"


DIGITS = {c: str(n) for n, c in enumerate("零一二三四五六七八九")} | {"两": "2"}


def numbers(text: str) -> set[str]:
    """Every number in a text, however it is written: 三十五 and 35 are the same."""
    found = set(re.findall(r"\d+(?:\.\d+)?", text))
    for word in re.findall(r"[零一二两三四五六七八九十百千万]+", text):
        total = part = digit = 0
        for c in word:
            if c in DIGITS:
                digit = int(DIGITS[c])
            elif c == "万":
                total, part, digit = (total + part + digit) * 10_000, 0, 0
            else:
                part += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[c]
                digit = 0
        found.add(str(total + part + digit))
    return found


def empty(url: str) -> None:
    to = make_url(url)
    assert to.database and re.fullmatch(r"agent_life_\w+_test", to.database), "not one of ours"
    admin = create_engine(to.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{to.database}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{to.database}"'))
    admin.dispose()


def upgrade(url: str) -> None:
    """To what the version of the app that is loaded knows, which need not be this one."""
    home = Path(app_package.__path__[0]).parent
    config = Config(home / "alembic.ini")
    config.set_main_option("script_location", str(home / "alembic"))
    config.attributes["url"] = url
    command.upgrade(config, "head")


def fresh(url: str) -> None:
    empty(url)
    upgrade(url)


def drop(url: str) -> None:
    to = make_url(url)
    admin = create_engine(to.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{to.database}" WITH (FORCE)'))
    admin.dispose()


type Kept = Callable[[Event | Ask, "Life"], Awaitable[None]]


@dataclass
class Life:
    """The app, running in its own time, with somebody's phone paired to it."""

    db: Database
    at: Time
    work: Chores
    phone: Phone
    token: str
    months: list[str] = field(default_factory=list)


@asynccontextmanager
async def running(
    settings: Settings, model: Any, at: Time, write: Write, token: Callable[[Database], str]
) -> AsyncIterator[Life]:
    db = Database(settings.database_url)
    chores: list[Chore] = []
    domains = [_taken(d, chores) for d in areas.everything(settings) if d.name != "web"]
    # What the web says is of the real today.
    app = create_app(settings, model, [*domains, search([])])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=1,
            # Closed after 5 seconds, a connection was once closed just as it was used.
            timeout_keep_alive=600,
        )
    )
    key = token(db)
    serving = asyncio.create_task(server.serve())
    while not server.started:
        assert not serving.done(), "the server did not start"
        await asyncio.sleep(0.05)
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(300),
        ) as http:
            yield Life(db, at, Chores(db, chores, at, write), Phone(http, write, model), key)
    finally:
        server.should_exit = True
        await serving
        db.close()


async def live(
    person: Person,
    settings: Settings,
    path: Path,
    about: dict[str, Any],
    *,
    fixed: bool = False,
    keep: Kept | None = None,
) -> None:
    """`fixed`: what the user says when asked back is no model's either. `keep` is called at the
    moment something is about to happen, with all that came before it done."""
    zone = ZoneInfo(person.zone)
    at = Time(moment(person.start, zone))
    make = lambda name: Watched(  # noqa: E731
        HttpModel(
            settings.llm_base_url,
            settings.llm_api_key.get_secret_value(),
            name,
            effort=settings.llm_reasoning_effort,
            max_tokens=settings.llm_max_tokens,
        )
    )
    model, playing = make(settings.llm_model), None if fixed else make(person.actor)
    path.parent.mkdir(parents=True, exist_ok=True)
    clocked = time.monotonic()
    with path.open("w", encoding="utf-8") as record:

        def write(line: str, **what: Any) -> None:
            data = {"line": line, "at": at.text(), "real": round(time.monotonic() - clocked, 1)}
            data |= what
            record.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
            record.flush()

        def token(db: Database) -> str:
            with db.begin() as session:
                user = service.add_user(session, person.name)
                user.timezone = person.zone
                return service.pair(session, service.new_code(session, user.id), "手机")[1]

        actor = "fixed" if fixed else person.actor
        write("run", person=person.id, model=settings.llm_model, actor=actor, **about)
        changes: list[dict[str, Any]] = []
        try:
            async with running(settings, model, at, write, token) as life:
                try:
                    await _days(person, zone, life, playing, keep)
                except BaseException as error:
                    write("trouble", what=f"跑到这里断了：{error!r}")
                    raise
                finally:
                    changes = _changes(life.db)
        finally:
            write(
                "end",
                changes=changes,
                seconds=round(time.monotonic() - clocked),
                calls=model.calls,
                tokens=model.used,
                cost=round(model.cost, 4),
                playing=playing.used if playing else [0, 0],
            )
            at.end()


async def _days(
    person: Person, zone: ZoneInfo, life: Life, playing: Watched | None, keep: Kept | None
) -> None:
    for one in person.life:
        await life.work.until(moment(one.at, zone), life.phone.notices)
        if keep is not None:
            await keep(one, life)
        await happen(one, life, person, playing)
    await life.work.until(moment(person.end, zone), life.phone.notices)
    await life.phone.pages("end", life.months)
    await life.phone.chat()


async def happen(one: Event | Ask, life: Life, person: Person, playing: Watched | None) -> None:
    """One thing of a life, until all that comes of it at once is done."""
    at, phone = life.at, life.phone
    month = clock.now().astimezone(at.zone).strftime("%Y-%m")
    if month not in life.months:
        life.months.append(month)
    if isinstance(one, Ask):
        await phone.say(one.say, at, one.id, True)
    else:
        for act in one.does:
            await phone.do(act, one.id)
        talk: list[str] = []
        for some in (one.say,) if one.at_once else ((said,) for said in one.say):
            answers = await phone.say_all(some, at, one.id, True)
            talk += [f"你：{said}" for said in some] + [f"助手：{a}" for a in answers]
        for _ in range(BACK if playing else 1):
            if not (talk and re.search("[?？]", talk[-1])):
                break
            said = await reply(playing, person, one, talk) if playing else plainly(one, talk[-1])
            if not said:
                break
            wait = random.randint(8, 40) if playing else 20
            at.on_to(clock.now() + timedelta(seconds=wait))
            talk += [f"你：{said}", f"助手：{await phone.say(said, at, one.id, False)}"]
    # The minute of quiet after which the notes are written.
    await life.work.until(clock.now() + timedelta(seconds=75), phone.notices)
    await phone.pages(one.id, life.months)


# What it asks to be sure of, and what it offers besides.
SURE = re.compile("停|取消|删|去掉|关掉|改|记(?:到|上|下|账|一笔|进)")
OFFER = re.compile("要|提醒|帮你|加[个上]")


def plainly(event: Event, answer: str) -> str:
    """The same words to the same question. Of 433 replies by the models that played along, nine
    in ten said that more is not needed, or that it does not matter."""
    if event.knows:
        return event.knows
    asked = re.split("[。！!\n]", re.split("[?？]", answer)[-2])[-1]
    if not re.search("要不要|用不用|是不是|[吗么吧]$", asked):
        return "随便"
    return "不用" if OFFER.search(asked) and not SURE.search(asked) else "对"


def _taken(domain: Domain, chores: list[Chore]) -> Domain:
    """The same, but its background work is done from here."""
    if domain.chores is None:
        return domain
    own = domain.chores

    def none(kit: Any) -> list[Chore]:
        chores.extend(own(kit))
        return []

    return replace(domain, chores=none)


def _changes(db: Database) -> list[dict[str, Any]]:
    """All receipts, also of what was done in the background."""
    with db.begin() as session:
        return [
            {"at": c.created_at, "kind": c.kind, "text": c.text, "turn": c.turn_id}
            for c in session.scalars(select(Change).order_by(Change.id))
        ]


def moment(text: str, zone: ZoneInfo) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
