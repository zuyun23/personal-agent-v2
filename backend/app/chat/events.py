"""Telling the devices what is going on, as it happens.

Every event is stored before anyone hears of it. A device that lost its connection asks for
what came after the last one it saw, and misses nothing.
"""

import asyncio
import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from app.chat import store
from app.db import Database

# Text is stored in small batches rather than a row for every few letters.
TEXT_EVERY = 0.12


class Hub:
    """Wakes the streams that wait for news of a turn. Holds no news itself."""

    def __init__(self) -> None:
        self._waiting: dict[UUID, set[asyncio.Event]] = defaultdict(set)

    @contextmanager
    def listen(self, turn_id: UUID) -> Iterator[asyncio.Event]:
        news = asyncio.Event()
        self._waiting[turn_id].add(news)
        try:
            yield news
        finally:
            self._waiting[turn_id].discard(news)
            if not self._waiting[turn_id]:
                del self._waiting[turn_id]

    def tell(self, turn_id: UUID) -> None:
        for news in self._waiting.get(turn_id, ()):
            news.set()


class Teller:
    """Stores one turn's events in order."""

    def __init__(self, db: Database, hub: Hub, turn_id: UUID, last: int) -> None:
        self._db, self._hub, self._turn_id, self._last = db, hub, turn_id, last
        self._text: list[str] = []
        self._sent_at = 0.0

    async def status(self, state: str, label: str) -> None:
        await self._send("status", {"state": state, "label": label})

    async def step(self, step: dict[str, Any]) -> None:
        await self._send("step", step)

    async def text(self, piece: str) -> None:
        self._text.append(piece)
        if time.monotonic() - self._sent_at >= TEXT_EVERY:
            await self.flush()

    async def text_is(self, text: str) -> None:
        """Forget what was shown of the answer so far: this is it. After a call that broke off."""
        self._text.clear()
        await self._send("text_is", {"text": text})

    async def flush(self) -> None:
        if self._text:
            piece = "".join(self._text)
            self._text.clear()
            self._sent_at = time.monotonic()
            await self._store("text", {"add": piece})

    def next_seq(self) -> int:
        self._last += 1
        return self._last

    def tell(self) -> None:
        self._hub.tell(self._turn_id)

    async def _send(self, kind: str, data: dict[str, Any]) -> None:
        await self.flush()
        await self._store(kind, data)

    async def _store(self, kind: str, data: dict[str, Any]) -> None:
        seq = self.next_seq()
        await self._db.run(lambda s: store.add_event(s, self._turn_id, seq, kind, data))
        self.tell()
