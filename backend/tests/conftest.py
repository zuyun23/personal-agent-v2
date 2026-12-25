"""Tests run against a real Postgres and, where streams matter, a real server."""

import asyncio
import json
import os
import re
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
import uvicorn
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from alembic import command
from app.accounts import service
from app.core.config import Settings
from app.core.db import Base, Database
from app.kernel.domain import Domain
from app.llm.model import Answer, ModelError, ToolCall
from app.main import create_app


def _url() -> str:
    url = os.environ.get("AGENT_TEST_DATABASE_URL")
    if url:
        return url
    # The same server as development, another database.
    name = os.environ.get("AGENT_TEST_DATABASE", "agent_test")
    if worker := os.environ.get("PYTEST_XDIST_WORKER"):
        name = name.replace("_test", f"_{worker}_test")
    return make_url(Settings().database_url).set(database=name).render_as_string(False)


def pytest_terminal_summary(terminalreporter) -> None:
    """On GitHub the log is only for who is signed in; these lines are on the page of the check."""
    if os.environ.get("GITHUB_ACTIONS"):
        for kind in ("failed", "error"):
            for report in terminalreporter.stats.get(kind, []):
                why = str(report.longrepr).strip().splitlines()[-25:]
                text = "%0A".join(line.replace("%", "%25") for line in why)
                terminalreporter.write_line(f"::error title={report.nodeid}::{text}")


@pytest.fixture(scope="session")
def database_url() -> str:
    url = make_url(_url())
    assert url.database.endswith("_test"), "tests empty their database"
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()
    config = Config("alembic.ini")
    config.attributes["url"] = url.render_as_string(False)
    command.upgrade(config, "head")
    return url.render_as_string(False)


@pytest.fixture
def db(database_url):
    database = Database(database_url)
    with database.begin() as session:
        names = ", ".join(f'"{table}"' for table in Base.metadata.tables)
        session.execute(text(f"TRUNCATE {names} CASCADE"))
    yield database
    database.close()


@pytest.fixture
def settings(database_url) -> Settings:
    return Settings(_env_file=None, database_url=database_url)


@pytest.fixture(autouse=True)
def quick_passwords(monkeypatch):
    monkeypatch.setattr("app.accounts.passwords.COST", 2**4)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def call(name: str, arguments: dict | str, id: str | None = None) -> ToolCall:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    return ToolCall(id or f"call_{uuid4().hex[:8]}", name, raw)


class Says:
    """One scripted answer of the model. With `hold`, it stops halfway until that is set; with
    `error`, it breaks there."""

    def __init__(
        self, text="", *calls, hold: asyncio.Event | None = None, error=None, finish="stop"
    ):
        self.text, self.calls, self.hold, self.error = text, list(calls), hold, error
        self.finish = finish


class FakeModel:
    def __init__(self, *script: Says | ModelError) -> None:
        self.script = list(script)
        self.asked: list[list[dict]] = []
        self.may_call: list[bool] = []
        # What it answers when it is asked for data, by purpose.
        self.finds: dict[str, list[dict]] = {}
        self.judged: list[tuple[str, dict]] = []
        # What it sees on pictures, and how it was asked.
        self.sees: list[str | Says | ModelError] = []
        self.looked: list[list[dict]] = []
        # What it finds said to be done in each answer, and what it was given to look at. By
        # itself it finds nothing.
        self.claims: list[list[dict] | ModelError] = []
        self.checked: list[dict] = []

    async def stream(
        self,
        messages,
        tools=(),
        *,
        may_call=True,
        on_text=None,
        as_json=False,
        think=True,
        purpose="",
    ):
        if purpose == "read picture":
            assert not think
            self.looked.append(messages)
            seen = self.sees.pop(0) if self.sees else "一张图"
            if isinstance(seen, ModelError):
                raise seen
            return await self.say(seen if isinstance(seen, Says) else Says(seen), on_text)
        if purpose == "check answer":
            assert as_json and not think
            self.checked.append(json.loads(messages[-1]["content"]))
            found = self.claims.pop(0) if self.claims else []
            if isinstance(found, ModelError):
                raise found
            return Answer(json.dumps({"claims": found}), "", [], "stop", {})
        if as_json:
            return self.judge(purpose, json.loads(messages[-1]["content"]))
        self.asked.append(json.loads(json.dumps(list(messages))))
        self.may_call.append(may_call)
        says = self.script.pop(0) if self.script else Says("好的。")
        if isinstance(says, ModelError):
            raise says
        return await self.say(says, on_text)

    async def say(self, says: Says, on_text) -> Answer:
        half = max(1, len(says.text) // 2)
        for piece in (says.text[:half], None, says.text[half:]):
            if piece is None:
                if says.hold:
                    await says.hold.wait()
                if says.error:
                    raise says.error
            elif piece and on_text:
                await on_text(piece)
        if not says.text.strip() and not says.calls:
            raise ModelError("empty answer", again=True, its_own=True)
        return Answer(says.text, "", says.calls, says.finish, {"total_tokens": 1})

    def judge(self, purpose: str, material: dict) -> Answer:
        self.judged.append((purpose, material))
        answers = self.finds.get(purpose)
        if answers is None:
            raise ModelError("nothing scripted", again=False)
        found = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(found, ModelError):
            raise found
        return Answer(json.dumps(found, ensure_ascii=False), "", [], "stop", {})


class Reads(FakeModel):
    """Puts each thing where the name of the side is in its words, the first that fits. `during`
    is done while it thinks, once."""

    def __init__(self, *script):
        super().__init__(*script)
        self.during = None
        self.shy_of = None

    def judge(self, purpose, material):
        self.judged.append((purpose, material))
        if self.during:
            during, self.during = self.during, None
            during()
        if self.shy_of and any(self.shy_of in thing["text"] for thing in material["things"]):
            raise ModelError("no", again=False, its_own=True)
        found = [
            {
                "id": thing["id"],
                "topic": next(
                    (one["key"] for one in material["topics"] if one["name"] in thing["text"]), None
                ),
            }
            for thing in material["things"]
        ]
        return Answer(json.dumps({"things": found}), "", [], "stop", {})


class Device:
    """A signed-in device talking to a running server."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http

    async def say(self, text: str, client_id=None) -> dict:
        response = await self.http.post(
            "/api/messages", json={"client_id": str(client_id or uuid4()), "text": text}
        )
        assert response.status_code == 202, response.text
        return response.json()

    async def events(self, message: dict, after=0, until=None) -> list[dict]:
        """What the stream says, to its end or up to the first event `until` agrees to."""
        seen, event = [], {}
        url = f"/api/turns/{message['turn']['id']}/events"
        async with asyncio.timeout(10), self.http.stream("GET", url, params={"after": after}) as r:
            assert r.status_code == 200
            async for line in r.aiter_lines():
                if line:
                    key, _, value = line.partition(": ")
                    event[key] = value
                elif "event" in event:
                    seen.append(
                        {
                            "seq": int(event["id"]),
                            "kind": event["event"],
                            **json.loads(event["data"]),
                        }
                    )
                    event = {}
                    if until and until(seen[-1]):
                        break
        return seen

    async def ask(self, text: str) -> list[dict]:
        return await self.events(await self.say(text))

    async def chat(self, **params) -> dict:
        return (await self.http.get("/api/messages", params=params)).json()


def written(events: list[dict]) -> str:
    """The answer as a device would have it on screen after these events."""
    shown = ""
    for event in events:
        if event["kind"] == "text":
            shown += event["add"]
        elif event["kind"] == "text_is":
            shown = event["text"]
        elif event["kind"] == "done":
            shown = event["message"]["text"]
    return shown


@pytest.fixture
def pause(monkeypatch):
    """Repeats without the wait."""
    monkeypatch.setattr("app.chat.engine.PAUSES", (0.01, 0.01))
    monkeypatch.setattr("app.chat.turn.STORE_PAUSE", 0.01)
    monkeypatch.setattr("app.chat.runner.PAUSE", 0.01)


@pytest.fixture
def serve(db, settings, pause):
    """`async with serve(model, tools) as device:` a real server, and a device signed in to it.
    Instead of tools it takes whole domains too.
    Starting another one with the same name is the same user after a restart."""

    @asynccontextmanager
    async def running(model, tools=(), name="小林", port=0) -> AsyncIterator[Device]:
        with db.begin() as session:
            user = service.find(session, name) or service.add_user(session, name)
            _, token = service.pair(session, service.new_code(session, user.id), "手机")
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            port = sock.getsockname()[1]
        domains = [d for d in tools if isinstance(d, Domain)]
        if loose := [t for t in tools if not isinstance(t, Domain)]:
            domains.append(Domain("test", tools=loose))
        config = uvicorn.Config(
            create_app(settings, model, domains),
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=1,
        )
        server = uvicorn.Server(config)
        serving = asyncio.create_task(server.serve())
        while not server.started:
            assert not serving.done(), "the server did not start"
            await asyncio.sleep(0.01)
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
                http.headers["Authorization"] = f"Bearer {token}"
                yield Device(http)
        finally:
            server.should_exit = True
            await serving

    return running


CHINESE = re.compile(r"[\u4e00-\u9fff]")
