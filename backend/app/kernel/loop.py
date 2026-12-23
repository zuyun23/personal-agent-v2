"""Does the chores of all domains, each on its own, so that a slow one holds up no other."""

import asyncio
import logging
import time
from collections.abc import Hashable, Sequence

from app.core.clock import now
from app.core.db import Database
from app.kernel.domain import Chore

log = logging.getLogger(__name__)

AT_ONCE = 4  # of one kind
# After a failure, wait this long before trying the same thing again, then longer and longer.
FIRST_REST, LONGEST_REST = 10.0, 3600.0


class Loop:
    def __init__(self, db: Database, chores: Sequence[Chore]) -> None:
        self._db, self._chores = db, chores
        self._watching: list[asyncio.Task[None]] = []

    def start(self, ready: asyncio.Event) -> None:
        self._watching = [asyncio.create_task(self._watch(chore, ready)) for chore in self._chores]

    async def stop(self) -> None:
        for task in self._watching:
            task.cancel()
        await asyncio.gather(*self._watching, return_exceptions=True)

    async def _watch(self, chore: Chore, ready: asyncio.Event) -> None:
        await ready.wait()
        working: dict[Hashable, asyncio.Task[None]] = {}
        resting: dict[Hashable, tuple[float, float]] = {}  # key -> (until, how long)

        async def one(key: Hashable) -> None:
            try:
                async with asyncio.timeout(chore.limit):
                    await chore.do(key)
                resting.pop(key, None)
            except Exception:
                _, last = resting.get(key, (0.0, FIRST_REST / 4))
                rest = min(last * 4, LONGEST_REST)
                resting[key] = (time.monotonic() + rest, rest)
                log.exception("%s failed; trying again in %.0f s", chore.name, rest)
            finally:
                working.pop(key, None)

        try:
            while True:
                try:
                    due = await self._db.run(lambda s: chore.find(s, now()))
                except Exception:
                    log.exception("could not look for %s", chore.name)
                    due = ()
                for key in due:
                    if len(working) >= AT_ONCE:
                        break
                    if key not in working and resting.get(key, (0.0,))[0] <= time.monotonic():
                        working[key] = asyncio.create_task(one(key))
                await asyncio.sleep(chore.every)
        finally:
            tasks = list(working.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
