"""Runs the turns, one at a time for each user, apart from the requests that asked for them.

A device may leave at any moment and the work goes on. Everything a turn needs is in the
database, so a server that stopped picks its turns up again when it starts.
"""

import asyncio
import logging
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Connection, text

from app.chat import store
from app.chat.context import HISTORY
from app.chat.events import Hub
from app.chat.turn import Turn
from app.db import Database
from app.llm.model import Model
from app.tools import Tool

log = logging.getLogger(__name__)

# Held for as long as this process runs turns. Two at once would answer everything twice.
LOCK = 0x5041_7475_726E  # "PAturn"
# Before looking again when the database did not answer.
PAUSE = 5.0


class Runner:
    def __init__(self, db: Database, hub: Hub, model: Model, tools: Sequence[Tool]) -> None:
        self._db, self._hub, self._model, self._tools = db, hub, model, tools
        self._working: dict[UUID, asyncio.Task[None]] = {}
        self._news: set[UUID] = set()
        self._lock: Connection | None = None
        self._starting: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._starting = asyncio.create_task(self._start())

    async def _start(self) -> None:
        while not await asyncio.to_thread(self._take_lock):
            log.info("another server is still running turns; waiting for it to stop")
            await asyncio.sleep(1)

        for user_id in await self._db.run(store.put_back):
            self.wake(user_id)

    def _take_lock(self) -> bool:
        connection = self._db.engine.connect()
        if connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK}):
            connection.commit()
            self._lock = connection
            return True
        connection.close()
        return False

    def wake(self, user_id: UUID) -> None:
        """There is something new for this user. Before the start, the start will find it."""
        if self._lock is None:
            return
        self._news.add(user_id)
        if user_id not in self._working:
            self._working[user_id] = asyncio.create_task(self._work(user_id))

    async def _work(self, user_id: UUID) -> None:
        try:
            while user_id in self._news:
                # Before looking, so that a message stored while looking is looked for again.
                self._news.discard(user_id)
                try:
                    while work := await self._db.run(
                        lambda s: store.take_next(s, user_id, HISTORY)
                    ):
                        await Turn(self._db, self._hub, self._model, self._tools, work).run()
                except Exception:
                    log.exception("could not look for the turns of %s; trying again", user_id)
                    self._news.add(user_id)
                    await asyncio.sleep(PAUSE)
        finally:
            del self._working[user_id]

    async def stop(self) -> None:
        """Stop at once. What was running is put back in the queue by the next start."""
        tasks = [task for task in (self._starting, *self._working.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._lock is not None:
            self._lock.invalidate()  # Closes the connection for real, which lets the lock go.
            self._lock.close()
            self._lock = None
