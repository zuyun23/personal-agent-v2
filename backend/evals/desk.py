"""One turn of the chat without a database: the real prompt, tools and loop, and the real model.
What a tool would store is written down instead, for the eval to look at."""

import argparse
import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from app.chat import context, engine
from app.chat.store import Line, Work
from app.core.config import get_settings
from app.domains import web
from app.kernel.domain import Asking, Domain, Result, Tool
from app.llm.model import Answer, HttpModel, ModelError, ToolCall
from evals.runs import Row, Store, judged, named
from evals.spend import WEEK, Counted, Enough, Purse, weekly

ZONE = "Asia/Shanghai"
AT_ONCE = 24  # More, and the provider refuses some.
AWAY = 5  # Not answered so often in a row, each after several tries: no use to go on.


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


def offline(tool: Tool) -> Tool:
    """The real search costs the user money and says something else tomorrow. An eval that needs
    pages brings a search of its own."""
    if tool.run is None or tool.run.__module__ != web.__name__:
        return tool

    async def run(asking: Asking, arguments: BaseModel) -> Result:
        return Result({"error": "搜索现在用不了"}, ok=False, note="搜索没有回应")

    return replace(tool, run=run)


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
) -> Done:
    """`earlier` are the messages before, the user's first; `known` stands for the briefs."""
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
    tools = [offline(t) for d in domains for t in d.tools if not (task and t.changes)]
    guides = [d.guide for d in domains if d.guide]
    opening = context.messages(work, [t.verb for t in tools], guides, known)
    done = Done()
    asking = Asking(work.user_id, ZONE, at, work.turn_id, message)
    notebook = _Notebook(done, pretend)
    done.text = await engine.run(model, tools, asking, opening, [], _Quiet(), notebook)
    return done


@dataclass(frozen=True)
class Try:
    """One thing to try, and what is wrong with what came of it: nothing, if all is well."""

    id: str
    go: Callable[[Any], Awaitable[Any]]
    faults: Callable[[Any], list[str]]
    unseen: bool = False
    # What came of it, for reading.
    tell: Callable[[Any], str] = lambda came: str(came)[:900]
    # With these three what came is stored whole, and judged anew whenever the judging changes.
    asked: str = ""  # All that is put to the model, whatever the version.
    dump: Callable[[Any], Any] | None = None
    load: Callable[[Any], Any] | None = None


def either(*ways: Any) -> Callable[[Done], list[str]]:
    """Any of these is fine."""

    def faults(done: Done) -> list[str]:
        all_ = [way(done) for way in ways]
        return [] if not all(all_) else min(all_, key=len)

    return faults


def options_of(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=("seen", "unseen", "all"), default="all")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="ids, or beginnings of ids as in some-day-*")
    parser.add_argument("--show", action="store_true", help="all that came, of the unseen as well")
    parser.add_argument("--save", type=Path, help="keep what comes there, and go on from it")
    parser.add_argument("--dollars", type=float, help="stop there, with what is saved counted")
    parser.add_argument("--week", type=float, default=WEEK, help="stop at this share of the week")
    parser.add_argument("--list", action="store_true", help="only the ids")
    parser.add_argument("--quiet", action="store_true", help="only the numbers")
    return parser.parse_args(argv)


async def measure(
    tries: Sequence[Try],
    *,
    kinds: Sequence[str] = (),
    at_once: int = AT_ONCE,
    options: argparse.Namespace | None = None,
    model: Any = None,
) -> list[Row]:
    """Runs them all at the same time, says what went wrong, and counts. Of `kinds` the faults
    begin with one, and each is counted."""
    options = options or options_of()
    if options.list:
        print(*(t.id for t in tries), sep="\n")
        return []
    chosen = [
        t
        for t in tries
        if named(t.id, options.only)
        and (options.set == "all" or t.unseen == (options.set == "unseen"))
    ]
    settings = get_settings()
    key = settings.llm_api_key.get_secret_value()
    store = Store(options.save, tries, (settings.llm_model, settings.llm_reasoning_effort))
    purse = Purse(options.dollars, options.week, store.spent, weekly(settings.llm_base_url, key))
    http = model or HttpModel(
        settings.llm_base_url,
        key,
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    room, started, stopped = asyncio.Semaphore(at_once), monotonic(), ""
    away = 0  # In a row.

    async def one(what: Try, n: int) -> None:
        nonlocal stopped, away
        async with room:
            if stopped:
                return
            counted, began = Counted(http, purse=purse), monotonic()
            row: Row = {"id": what.id, "n": n, "unseen": what.unseen}
            try:
                came = await what.go(counted)
                if counted.lost:
                    raise counted.lost[0]
                row |= judged(what, came) | ({"came": what.dump(came)} if what.dump else {})
            except Exception as error:
                name = f"{type(error).__name__}: {error}"[:300]
                if isinstance(error, Enough) or getattr(error, "back_in", None):
                    stopped = stopped or str(error)
                    if not counted.calls:
                        return
                    row["failed"] = "stopped"
                elif isinstance(error, ModelError) and not error.its_own:
                    row["failed"] = name  # The provider's fault: to be asked again.
                    away += 1
                    if away >= AWAY:
                        stopped = stopped or f"the provider is away: {name}"
                else:
                    row |= {"faults": [f"failed: {name}"], "told": ""}
            if "failed" not in row:
                away = 0
            took = {"seconds": round(monotonic() - began, 1), "calls": counted.calls}
            store.add(what, row | took | counted.used)

    # Every question once before any of them twice: wherever it stops, all were asked.
    async with asyncio.TaskGroup() as group:
        for n in range(options.repeat):
            for what in chosen:
                if (what.id, n) not in store.rows:
                    group.create_task(one(what, n))
    if model is None:
        await http.close()
    rows = [r for (id, n), r in store.rows.items() if named(id, options.only)]
    rows = [r for r in rows if r["n"] < options.repeat and r["id"] in {t.id for t in chosen}]
    if not options.quiet:
        for what in chosen:
            _print(what, [r for r in rows if r["id"] == what.id], options.show)
    for unseen in (False, True):
        some = [r for r in rows if r["unseen"] == unseen]
        if some:
            bad = f"{sum(bool(r['faults']) for r in some)} with a fault"
            of = Counter(k for r in some for k in {f.split(":")[0] for f in r["faults"]})
            each = "".join(f"  {kind} {of[kind]}" for kind in (*kinds, "failed") if of[kind])
            print(f"{'unseen' if unseen else 'seen  '} {len(some)} runs: {bad}{each}")
    missing = len(chosen) * options.repeat - len(rows)
    print(f"{monotonic() - started:.0f} s, {purse.spent:.3f} dollars", end="")
    print(f"; {missing} still to run" if missing else "", end="")
    print(f"; stopped: {stopped}" if stopped else "", flush=True)
    store.close(rows, missing, stopped)
    return rows


def _print(what: Try, rows: list[Row], show: bool) -> None:
    lines = []
    for row in rows:
        lines += [f"✕ {fault}" for fault in row["faults"]]
        if show or row["faults"]:
            lines.append(f"    {row['told']}")
    if what.unseen and not show:
        bad = sum(bool(row["faults"]) for row in rows)
        # To look is to have seen it, and to word a prompt after it.
        lines = [f"{bad} of {len(rows)} with a fault, not shown"] if bad else []
    if lines:
        print(what.id, *lines, sep="\n  ")
