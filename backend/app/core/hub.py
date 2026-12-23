import asyncio
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID


class Hub:
    """Wakes whoever waits for news about something: a turn, or anything at all of a user.
    Holds no news itself; what is new is in the database. Tell after the commit."""

    def __init__(self) -> None:
        self._waiting: dict[UUID, set[asyncio.Event]] = defaultdict(set)

    @contextmanager
    def listen(self, about: UUID) -> Iterator[asyncio.Event]:
        news = asyncio.Event()
        self._waiting[about].add(news)
        try:
            yield news
        finally:
            self._waiting[about].discard(news)
            if not self._waiting[about]:
                del self._waiting[about]

    def tell(self, about: UUID) -> None:
        for news in self._waiting.get(about, ()):
            news.set()
