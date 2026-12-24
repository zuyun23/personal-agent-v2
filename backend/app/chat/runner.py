"""Runs the turns apart from the requests that asked for them: for each user one answer at a
time, and next to it one thing in the background, so that a briefing holds up no question.

A device may leave at any moment and the work goes on. Everything a turn needs is in the
database, so a server that stopped picks its turns up again when it starts.
"""

import asyncio
import logging
import os
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Connection, text

from app.chat import store
from app.chat.context import HISTORY
from app.chat.turn import Turn
from app.core.db import Database, to_its_end
from app.core.hub import Hub
from app.kernel.domain import Domain
from app.llm.model import Model

log = logging.getLogger(__name__)

# Held for as long as this process runs turns. Two at once would answer everything twice.
LOCK = 0x5041_7475_726E  # "PAturn"
# Before looking again when the database did not answer.
PAUSE = 5.0
# How often to look for turns that nobody announced, and whether the lock is still held.
LOOK_EVERY, LOCK_SECONDS = 3.0, 10.0

type Lane = tuple[UUID, bool]  # Whose, and whether they are answers


def _lock_lost() -> None:
    """Another server may be running the turns by now. Docker starts this one again."""
    log.critical("the lock on the turns is lost; stopping at once")
    os._exit(1)


class Runner:
    def __init__(self, db: Database, hub: Hub, model: Model, domains: Sequence[Domain]) -> None:
        self._db, self._hub, self._model, self._domains = db, hub, model, domains
        # Set once this process is the one that does the work.
        self.ready = asyncio.Event()
        self._working: dict[Lane, asyncio.Task[None]] = {}
        self._news: set[Lane] = set()
        self._lock: Connection | None = None
        self._watching: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._watching = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        while not self.ready.is_set():
            try:
                if self._lock is not None or await to_its_end(self._take_lock):
                    await self._db.run(store.put_back)
                    self.ready.set()
                else:
                    log.info("another server is still running turns; waiting for it to stop")
                    await asyncio.sleep(1)
            except Exception:
                log.exception("could not start running turns; trying again")
                await asyncio.sleep(PAUSE)
        while True:
            try:
                for lane in await self._db.run(store.waiting):
                    self._wake(lane)
            except Exception:
                log.exception("could not look for waiting turns")
            await asyncio.sleep(LOOK_EVERY)
            try:
                async with asyncio.timeout(LOCK_SECONDS):
                    await asyncio.to_thread(self._lock.execute, text("SELECT 1"))
            except Exception:
                _lock_lost()
                return

    def _take_lock(self) -> bool:
        connection = self._db.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        if connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK}):
            self._lock = connection
            return True
        connection.close()
        return False

    def wake(self, user_id: UUID) -> None:
        """This user has asked something. Before the start, the start will find it."""
        if self.ready.is_set():
            self._wake((user_id, True))

    def _wake(self, lane: Lane) -> None:
        self._news.add(lane)
        if lane not in self._working:
            self._working[lane] = asyncio.create_task(self._work(lane))

    async def _work(self, lane: Lane) -> None:
        user_id, answers = lane
        try:
            while lane in self._news:
                # Before looking, so that a message stored while looking is looked for again.
                self._news.discard(lane)
                try:
                    while work := await self._db.run(
                        lambda s: store.take_next(s, user_id, answers, HISTORY)
                    ):
                        await Turn(self._db, self._hub, self._model, self._domains, work).run()
                        self._hub.tell(user_id)
                except Exception:
                    log.exception("could not look for the turns of %s; trying again", user_id)
                    self._news.add(lane)
                    await asyncio.sleep(PAUSE)
        finally:
            del self._working[lane]

    async def stop(self) -> None:
        """Stop at once. What was running is put back in the queue by the next start."""
        tasks = [task for task in (self._watching, *self._working.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._lock is not None:
            self._lock.invalidate()  # Closes the connection for real, which lets the lock go.
            self._lock.close()
            self._lock = None
