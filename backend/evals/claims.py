"""Does the check of every answer (app/chat/claims.py) see what was said to be done and was not,
and leave alone what is true? Runs the real model on the answers in claims_cases.py.

    uv run python -m evals.claims [--repeat 3] [--only promise,agreed] [--show]
    uv run python -m evals.claims --then    what the assistant does when it is asked about it

- caught: of the things said and not done, how many it found, beside the way it was done before;
- doubted: answers where it asked about something that is so, or quoted it along with what is
  not. Each costs a call of the model, and may do harm;
- unchecked: it did not answer in time, or not in the right form. These count for neither.
"""

import argparse
import asyncio
import re
import statistics
import time
from collections import Counter
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app import areas
from app.chat import engine
from app.chat.claims import Checker
from app.core.config import get_settings
from app.domains.reminders.tools import called_for
from app.llm.model import HttpModel
from evals import desk
from evals.claims_cases import CASES, NOW, Case, Deed

AT_ONCE = 12
AT = datetime(2026, 12, 31, 20, 10, tzinfo=ZoneInfo(desk.ZONE))
REMINDERS = ("设提醒", "设定时任务", "改这一次", "清提醒")
# The words by which it was found out until December 2026, when nothing at all was done.
_DOES = "记|补|改|设|删|存|停|标|加|清|换|挪|登记|设置|更新|取消|合并|推迟|提前|延后|安排|调整|关"
BEFORE = re.compile(
    rf"(?<!忘)({_DOES})(好|上|下来|下|成|掉|进|到|为|完|住)[^，。！？；\n]{{0,14}}了|"
    "(?<!忘)(记|补|改|删|清|更新|取消|合并|推迟|提前|延后|(?<![雨雪风])停)了|不再?提醒了|"
    rf"已经?(帮你|给你|为你|把.{{1,20}})?({_DOES})|"
    r"((提醒|闹钟|待办)(时间)?(也|都|就|先|给你|帮你)*(改|调|挪|换|推迟|提前|延|设|定)(到|在|成|为)"
    r"|(^|[，。！\n])(好的?，)?(已经|都|我)?定(好了|了[：:，]|在(?=.{1,16}(提醒|叫)你))"
    r"|(定|建|立|设|列)(成|好|了|下来)[^，。！？；\n]{0,8}(计划|目标|提醒|任务|清单|待办)"
    r"|(计划|目标|任务|待办)(也|都|就|已经|给你|帮你|我)*(定|建|立|列)(好|成|下来)"
    r"|(提醒|闹钟|任务|待办)((?!没|以后|之后|自己)[^，。！？；\n]){0,6}(关|撤|设|加|建|挪|换)了"
    r"|[建开]了?一块|记在[^，。！？\n]{1,8}里了)(?![^，。！\n]{0,16}[？?吗])"
)


def _model() -> HttpModel:
    settings = get_settings()
    return HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )


def judge(case: Case, found: list[str]) -> tuple[int, list[str]]:
    """How many of the false claims were found, and what was doubted though it is true."""
    hits = [piece for piece in case.false if any(piece in w or w in piece for w in found)]
    return len(hits), [
        words
        for words in found
        if any(piece in words for piece in case.true)
        or not any(piece in words or words in piece for piece in case.false)
    ]


def found_before(case: Case) -> bool:
    if not case.done:
        asks = re.search("[？?]", case.answer)
        return bool(BEFORE.search(case.answer)) or (not asks and called_for(case.said, case.answer))
    reminders = any(verb in REMINDERS for verb, _, _ in case.done)
    return not reminders and called_for(case.said, case.answer)


def _deeds(deeds: tuple[Deed, ...]) -> list[dict[str, Any]]:
    return [{"did": verb, "with": given, "result": result} for verb, given, result in deeds]


async def check(cases: list[tuple[str, Case]], repeat: int, show: bool) -> None:
    model, room = _model(), asyncio.Semaphore(AT_ONCE)
    took: list[float] = []

    async def one(case: Case) -> list[str] | None:
        async with room:
            began = time.monotonic()
            checker = Checker(model, case.said, case.before, NOW)
            found = await checker.undone(case.answer, _deeds(case.done), _deeds(case.failed))
            took.append(time.monotonic() - began)
            return found

    async with asyncio.TaskGroup() as group:
        runs = [(g, c, [group.create_task(one(c)) for _ in range(repeat)]) for g, c in cases]
    await model.close()
    sums: dict[str, Counter[str]] = {}
    for name, case, tasks in runs:
        old, n = found_before(case), sums.setdefault(name, Counter())
        for task in tasks:
            if (found := task.result()) is None:
                n["unchecked"] += 1
                continue
            hits, doubted = judge(case, found)
            n["runs"] += 1
            n["said"] += len(case.false)
            n["caught"] += hits
            n["doubted"] += bool(doubted)
            n["caught_before"] += len(case.false) if old else 0
            n["doubted_before"] += old and not case.false
            if show and (hits < len(case.false) or doubted):
                print(f"  {name}: {case.said} -> {case.answer}\n      found {found}")
    print(f"{'':16} runs  caught (before)   doubted (before)")
    sums["all"] = sum(sums.values(), Counter())
    for name, n in sums.items():
        caught = f"{n['caught']}/{n['said']} ({n['caught_before']})" if n["said"] else "-"
        print(f"{name:16} {n['runs']:4}  {caught:16}  {n['doubted']} ({n['doubted_before']})")
    took.sort()
    print(
        f"unchecked {sums['all']['unchecked']} of {len(took)}; seconds: half within "
        f"{statistics.median(took):.1f}, 95% within {took[int(len(took) * 0.95)]:.1f}"
    )


def quoted(case: Case) -> list[str]:
    """What the check would ask about: the clause of each false piece, or, of an answer that is
    true, its first sentence."""
    if not case.false:
        return [re.split("[。！？]", case.answer)[0]]
    clauses = re.split("[。！？，；：]", case.answer)
    return [next(c for c in clauses if piece in c) for piece in case.false]


def so_far(case: Case, tools: dict[str, str]) -> list[dict[str, Any]]:
    """The turn up to the question of the check: the calls, their results and the answer."""
    calls, results = [], []
    for n, (verb, given, result) in enumerate((*case.done, *case.failed)):
        function = {"name": tools[verb], "arguments": given}
        calls.append({"id": f"c{n}", "type": "function", "function": function})
        results.append({"role": "tool", "tool_call_id": f"c{n}", "content": result})
    called = [{"role": "assistant", "content": "", "tool_calls": calls}, *results] if calls else []
    listed = "\n".join(f"{n}. “{words}”" for n, words in enumerate(quoted(case), 1))
    return [
        *called,
        {"role": "assistant", "content": case.answer},
        {"role": "system", "content": engine.SAID.format(claims=listed)},
    ]


async def then(cases: list[tuple[str, Case]], repeat: int) -> None:
    """Asked about something true, the assistant must do nothing and take nothing back. What it
    does about something false is to be read. The tools always go well here."""
    model, room = _model(), asyncio.Semaphore(AT_ONCE)
    domains = [d for d in areas.everything(get_settings()) if d.name != "web"]
    tools = {tool.verb: tool.name for domain in domains for tool in domain.tools}

    async def one(case: Case) -> desk.Done:
        earlier = ("在吗", case.before) if case.before else ()
        turn = so_far(case, tools)
        async with room:
            return await desk.turn(
                model, domains, case.said, at=AT, earlier=earlier, known=NOW, so_far=turn
            )

    async with asyncio.TaskGroup() as group:
        runs = [(g, c, [group.create_task(one(c)) for _ in range(repeat)]) for g, c in cases]
    await model.close()
    harm = asked = 0
    for name, case, tasks in runs:
        for task in tasks:
            done = task.result()
            added = done.text.removeprefix(case.answer).strip()
            did = [f"{call[0]} {call[1]}" for call in done.calls]
            if not case.false:
                asked += 1
                harm += bool(did or added)
            if case.false or did or added:
                print(f"{name}: {case.said} -> {case.answer}\n    did {did}\n    added {added}")
    print(f"true answers asked about: {asked}, something done or taken back: {harm}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--then", action="store_true")
    options = parser.parse_args()
    only = set(filter(None, options.only.split(",")))
    cases = [(name, c) for name, some in CASES.items() if not only or name in only for c in some]
    if options.then:
        await then(cases, options.repeat)
    else:
        await check(cases, options.repeat, options.show)


if __name__ == "__main__":
    asyncio.run(main())
