"""A real server with a scripted model, for the tests of the phone app (scripts/test-phone.sh).
They say what it should do next by asking /test/…, which only this program has."""

import asyncio
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

import uvicorn
from fastapi import APIRouter, Body
from sqlalchemy import delete, select, text, update

from app import areas
from app.accounts import service
from app.accounts.models import Device, User
from app.chat.models import Picture
from app.core.config import Settings
from app.core.db import lock_user
from app.domains.reminders.models import Reminder
from app.kernel import notices
from app.main import create_app
from app.phone import oldest
from tests import conftest
from tests.conftest import FakeModel, Says, call


class Stage:
    """What the tests can set up. One user after another, each with a name of its own."""

    def __init__(self, settings: Settings) -> None:
        self.model = FakeModel()
        # What is asked in the background finds nothing. Without an answer it would be asked again
        # and again, and a new block would go on looking for what belongs to it.
        self.model.finds |= {"sort things": [{"things": []}], "read notes": [{}]}
        self.model.finds |= {"listen for interests": [{"heard": []}]}
        self.holds: list[asyncio.Event] = []
        self.releases = settings.phone_releases
        self.app = create_app(settings, self.model, areas.everything(settings))
        router = APIRouter(prefix="/test")
        for what in (self.new, self.code, self.says, self.go, self.due, self.tell, self.lose):
            router.post(f"/{what.__name__}")(what)
        for what in (self.sign_out, self.publish, self.oldest, self.said):
            router.post(f"/{what.__name__}")(what)
        # Before the web page, which answers everything that is left.
        self.app.include_router(router)
        self.app.router.routes.insert(0, self.app.router.routes.pop())

    async def run(self, work):
        return await self.app.state.db.run(work)

    async def new(self) -> dict:
        oldest.OLDEST = 1
        self.model.script.clear()
        self.go()
        name = f"小林{uuid4().hex[:6]}"
        await self.run(lambda s: service.add_user(s, name) and None)
        return {"name": name, **await self.code(name)}

    async def code(self, name: str = Body(embed=True)) -> dict:
        return {"code": await self.run(lambda s: service.new_code(s, service.find(s, name).id))}

    async def says(self, answers: list[dict]) -> dict:
        for one in answers:
            hold = asyncio.Event() if one.get("hold") else None
            self.holds += [hold] if hold else []
            calls = [call(c["name"], c["with"]) for c in one.get("calls", [])]
            self.model.script.append(Says(one.get("text", ""), *calls, hold=hold))
        return {}

    def go(self) -> dict:
        """What was held goes on."""
        for hold in self.holds:
            hold.set()
        self.holds.clear()
        return {}

    async def due(self) -> dict:
        """Every reminder that is waiting for its time has it now."""
        await self.run(lambda s: s.execute(update(Reminder).values(next_at=text("now()"))) and None)
        return {}

    async def tell(
        self,
        name: str = Body(),
        count: int = Body(1),
        kind: str = Body("day"),
        hours: int = Body(0),
        title: str = Body("消息"),
    ) -> dict:
        def told(session) -> UUID:
            user_id = session.scalar(select(User.id).where(User.name == name))
            lock_user(session, user_id)
            for i in range(count):
                notices.notify(session, user_id, uuid4().hex, kind, f"{title}{i}", "")
            old = update(notices.Notice).where(notices.Notice.user_id == user_id)
            if hours:
                session.execute(old.values(created_at=text(f"now() - interval '{hours} hours'")))
            return user_id

        self.app.state.hub.tell(await self.run(told))
        return {}

    async def lose(self) -> dict:
        """The pictures that no message has yet."""
        await self.run(
            lambda s: s.execute(delete(Picture).where(Picture.message_id.is_(None))) and None
        )
        return {}

    async def sign_out(self) -> dict:
        await self.run(lambda s: s.execute(delete(Device)) and None)
        return {}

    def publish(self, code: int = Body(), good: bool = Body(True)) -> dict:
        package = b"package" * 20_000
        (self.releases / f"app-{code}.apk").write_bytes(package)
        sha = hashlib.sha256(package if good else b"").hexdigest()
        about = {"code": code, "name": f"1.{code}", "size": len(package), "sha256": sha}
        about |= {"file": f"app-{code}.apk", "news": "更快"}
        (self.releases / "latest.json").write_text(json.dumps(about))
        return {}

    def oldest(self, version: int = Body(embed=True)) -> dict:
        oldest.OLDEST = version
        return {}

    def said(self) -> dict:
        """What the model was asked last."""
        return {"last": self.model.asked[-1][-1]["content"] if self.model.asked else None}


def main(port: int) -> None:
    # Never the one the other tests use: it is emptied, and they may be running.
    os.environ.pop("AGENT_TEST_DATABASE_URL", None)
    os.environ["AGENT_TEST_DATABASE"] = "agent_phone_test"
    url = conftest.database_url.__wrapped__()
    with tempfile.TemporaryDirectory() as folder:
        settings = Settings(_env_file=None, database_url=url, phone_releases=Path(folder))
        uvicorn.run(
            Stage(settings).app, port=port, log_level="warning", timeout_graceful_shutdown=1
        )


if __name__ == "__main__":
    main(int(sys.argv[1]))
