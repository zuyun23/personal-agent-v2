"""One turn of the chat without a database: the real prompt, tools and loop, and the real model.
What a tool would store is written down instead, for the eval to look at."""

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from app.chat import context, engine
from app.chat.claims import Checker
from app.chat.store import Line, Work
from app.core.config import get_settings
from app.kernel.domain import Asking, Domain, Result, Tool
from app.llm.model import Answer, HttpModel, ToolCall

ZONE = "Asia/Shanghai"
AT_ONCE = 24  # More, and the provider refuses some.


@dataclass
class Done:
    """What came of a turn."""

    calls: list[tuple[str, Any]] = field(default_factory=list)  # Tool, checked arguments
    text: str = ""

    def of(self, tool: str) -> list[Any]:
        return [arguments for name, arguments in self.calls if name == tool]


class _Quiet:
    async def status(self, state: str, label: str) -> None: ...
    async def text(self, piece: str) -> None: ...
    async def text_is(self, text: str) -> None: ...
    async def flush(self) -> None: ...


class _Notebook:
    def __init__(self, done: Done, pretend: Callable[[str, Any], Any]) -> None:
        self._done, self._pretend = done, pretend

    async def answered(self, answer: Answer, transcript: list[dict[str, Any]]) -> None: ...

    async def settle(
        self,
        call: ToolCall,
        tool: Tool | None,
        arguments: BaseModel | None,
        result: Result | None,
        transcript: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if arguments is not None:
            self._done.calls.append((call.name, arguments))
        if result is None:
            result = Result(self._pretend(call.name, arguments))
        return engine.tool_message(call, result)


async def turn(
    model: HttpModel,
    domains: Sequence[Domain],
    message: str,
    *,
    at: datetime,
    earlier: Sequence[str] = (),
    known: str = "",
    task: bool = False,
    pictures: tuple[str, ...] = (),
    pretend: Callable[[str, Any], Any] = lambda name, arguments: {"done": True},
    so_far: Sequence[dict[str, Any]] = (),
) -> Done:
    """`earlier` are the messages before, the user's first; `known` stands for the briefs, and
    `so_far` is what the turn has come to already."""
    roles = ("user", "assistant")
    lines = [
        Line(roles[n % 2], text, at - timedelta(minutes=2 * (len(earlier) - n)))
        for n, text in enumerate(earlier)
    ]
    work = Work(
        turn_id=uuid4(),
        user_id=uuid4(),
        timezone=ZONE,
        question=Line("task" if task else "user", message, at, pictures=pictures),
        earlier=lines,
        transcript=[],
        steps=[],
        usage=[],
        attempt=1,
        last_event=0,
        already_done=[],
        unasked=task,
    )
    tools = [t for d in domains for t in d.tools if not (task and t.changes)]
    guides = [d.guide for d in domains if d.guide]
    opening = context.messages(work, [t.verb for t in tools], guides, known)
    done = Done()
    asking = Asking(work.user_id, ZONE, at, work.turn_id, message)
    notebook = _Notebook(done, pretend)
    before = [text for n, text in enumerate(earlier) if n % 2][-1:]
    check = Checker(model, "\n".join((message, *pictures)), "".join(before), known).undone
    done.text = await engine.run(
        model, tools, asking, opening, [*so_far], _Quiet(), notebook, check
    )
    return done


@dataclass(frozen=True)
class Try:
    """One thing to try, and what is wrong with what came of it: nothing, if all is well."""

    id: str
    go: Callable[[HttpModel], Awaitable[Any]]
    faults: Callable[[Any], list[str]]
    unseen: bool = False


def either(*ways: Any) -> Callable[[Done], list[str]]:
    """Any of these is fine."""

    def faults(done: Done) -> list[str]:
        all_ = [way(done) for way in ways]
        return [] if not all(all_) else min(all_, key=len)

    return faults


async def measure(tries: Sequence[Try]) -> None:
    """Runs them all at the same time, says what went wrong, and counts."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=("seen", "unseen", "all"), default="all")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="")
    parser.add_argument("--show", action="store_true")
    options = parser.parse_args()
    only = set(filter(None, options.only.split(",")))
    chosen = [
        t
        for t in tries
        if (not only or t.id in only)
        and (options.set == "all" or t.unseen == (options.set == "unseen"))
    ]
    settings = get_settings()
    model = HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    room, started = asyncio.Semaphore(AT_ONCE), asyncio.get_running_loop().time()

    async def one(what: Try) -> Any:
        async with room:
            try:
                return await what.go(model)
            except Exception as error:
                return error

    async with asyncio.TaskGroup() as group:
        runs = [(t, [group.create_task(one(t)) for _ in range(options.repeat)]) for t in chosen]
    await model.close()
    count = {False: [0, 0], True: [0, 0]}
    for what, tasks in runs:
        shown = []
        for came in (task.result() for task in tasks):
            failed = isinstance(came, Exception)
            faults = [f"{type(came).__name__}: {came}"[:300]] if failed else what.faults(came)
            count[what.unseen][0] += 1
            count[what.unseen][1] += bool(faults)
            shown += [f"✕ {fault}" for fault in faults]
            if options.show or (faults and not failed):
                shown.append(f"    {came}"[:900])
        if shown:
            print(what.id, *shown, sep="\n  ")
    for unseen, (all_runs, bad) in count.items():
        if all_runs:
            print(f"{'unseen' if unseen else 'seen  '} {all_runs} runs: {bad} with a fault")
    print(f"{asyncio.get_running_loop().time() - started:.0f} s")
