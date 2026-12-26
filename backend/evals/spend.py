"""What the asking costs, and where it stops."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

import httpx

from app.llm.model import Answer, Model, ModelError

USAGE = "https://opencode.ai/inference/go/v1/usage"
WEEK = 50.0  # No eval goes beyond this share of the week, unless told to.
EVERY, STALE = 20.0, 300.0
TRIES, REST = 4, 15.0
# Dollars for a million tokens in and out, when prices are double.
DEAR = (0.30, 1.20)


class Enough(ModelError):
    """As much was spent as was agreed to. To the app it looks like a model that is away, so that
    nothing is passed over because of it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason, again=False)


@dataclass
class Purse:
    """What all that runs at the same time may take together: dollars by the list, and a share of
    the weekly quota, which the user's own assistant lives on as well."""

    most: float | None = None
    week: float | None = None  # Per cent of it, whoever used them.
    spent: float = 0.0
    used: Callable[[], Awaitable[float | None]] | None = None
    share: float | None = None
    _next: float = 0.0
    _known: float = 0.0
    _turn: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def check(self) -> None:
        if self.most is not None and self.spent >= self.most:
            raise Enough(f"{self.spent:.2f} dollars are spent")
        if self.week is None or self.used is None:
            return
        async with self._turn:
            if monotonic() >= self._next:
                now = await self.used()
                self._next = monotonic() + EVERY
                if now is not None:
                    self.share, self._known = now, monotonic()
                elif monotonic() - self._known > STALE:
                    self.share = None  # Not known is as good as used up.
        if self.share is None:
            raise Enough("there is no telling how much of the week is used")
        if self.share >= self.week:
            raise Enough(f"{self.share:.0f} % of the week is used")


def weekly(base_url: str, key: str) -> Callable[[], Awaitable[float | None]] | None:
    """Asks OpenCode how much of the week is used, in per cent. Others have no such thing."""
    if httpx.URL(base_url).host != "opencode.ai":
        return None

    async def used() -> float | None:
        async with httpx.AsyncClient(timeout=20) as client:
            for _ in range(3):
                try:
                    came = await client.get(USAGE, headers={"Authorization": f"Bearer {key}"})
                    return float(came.raise_for_status().json()["usage"]["weekly"]["percent"])
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    await asyncio.sleep(2)
        return None

    return used


@dataclass
class Counted:
    """The model, with what it took counted, and no more asked of it than was agreed to. Each call
    is told to `note` at once, so that nothing is lost however it ends."""

    model: Model
    most: float | None = None  # In dollars, by the list of the provider.
    before: float = 0.0  # Spent by earlier runs.
    note: Callable[[dict[str, Any]], None] = lambda row: None
    purse: Purse | None = None
    # What went unanswered, also when the app made do without it: it was not at its best then.
    lost: list[ModelError] = field(default_factory=list)
    calls: int = 0
    used: dict[str, float] = field(default_factory=lambda: dict.fromkeys(("in", "out", "cost"), 0))

    async def stream(self, *given: Any, **more: Any) -> Answer:
        try:
            return await self._stream(*given, **more)
        except ModelError as error:
            if not error.its_own:
                self.lost.append(error)
            raise

    def took(self, calls: int, used: dict[str, float]) -> None:
        """What another process asked for this one."""
        self.calls += calls
        for name, much in used.items():
            self.used[name] += much
        if self.purse is not None:
            self.purse.spent += used["cost"]

    async def _stream(self, *given: Any, **more: Any) -> Answer:
        for last in range(TRIES):
            if self.most is not None and self.before + self.used["cost"] >= self.most:
                raise Enough(f"{self.before + self.used['cost']:.2f} dollars are spent")
            if self.purse is not None:
                await self.purse.check()
            try:
                answer = await self.model.stream(*given, **more)
                break
            except (ModelError, asyncio.CancelledError) as error:
                # What broke off may have been paid for all the same.
                self._count(*given, usage={}, purpose=more.get("purpose", ""), broke=True)
                if isinstance(error, asyncio.CancelledError):
                    raise
                # Used up is not a busy moment. What lies in the question is for who asked it.
                if error.back_in or error.its_own or not error.again or last == TRIES - 1:
                    raise
                await asyncio.sleep(REST * (last + 1))
        self._count(*given, usage=answer.usage, purpose=more.get("purpose", ""))
        return answer

    def _count(
        self, messages: Any, *_: Any, usage: dict[str, Any], purpose: str, broke: bool = False
    ) -> None:
        """Where the provider says nothing of the cost, rather too much than too little."""
        size = sum(len(str(message.get("content") or "")) for message in messages)
        into = usage.get("prompt_tokens") or size
        out = usage.get("completion_tokens") or 0
        cost = (usage.get("opencode") or {}).get("list_cost")
        if cost is None:
            cost = (into * DEAR[0] + out * DEAR[1]) / 1e6
        self.calls += 1
        row = {"in": into, "out": out, "cost": float(cost)}
        for name, much in row.items():
            self.used[name] += much
        if self.purse is not None:
            self.purse.spent += float(cost)
        self.note({"what": purpose, **row, "broke": broke})
