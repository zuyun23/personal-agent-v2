"""Do the notes say what the user said, and end when they should? Runs the real model on the
talks in notes_cases.py, exactly as the background work does; no database, nothing is stored.

    uv run python -m evals.notes [--set seen|unseen|all] [--repeat 3] [--only id,id] [--show]

- wrong: a new note says something the user did not;
- once: it keeps for good what mattered on one occasion (with a last day it does no harm);
- missing: something worth keeping was not kept;
- lost: a note was ended that still holds, the worst mistake;
- stale: a note that no longer holds was left alone.
"""

import argparse
import asyncio
import re
import time
from datetime import date

from app.core.config import get_settings
from app.domains.memory.reader import Kept, Material, Outcome, Passage, read
from app.llm.model import HttpModel
from evals.notes_cases import CASES, OTHERS, Case

TODAY = date(2026, 12, 23)
KINDS = ("wrong", "once", "missing", "lost", "stale")
AT_ONCE = 16  # More, and the provider refuses some.


def material(case: Case) -> Material:
    notes = [*OTHERS[:5], *case.notes, *OTHERS[5:]]
    return Material(
        today=TODAY,
        passages=tuple(
            Passage(f"{'a' if n % 2 else 'u'}{n + 1}", text, TODAY)
            for n, text in enumerate(case.said)
        ),
        notes=tuple(
            Kept(f"n{n}", text, date.fromisoformat(said)) for n, (said, text) in enumerate(notes)
        ),
        people=case.people,
        record=case.record,
        done=case.done,
    )


def judge(case: Case, outcome: Outcome) -> dict[str, list[str]]:
    lasting = [n.text for n in outcome.add if n.until is None]
    new = [n.text for n in outcome.add] + [p.in_words() for p in (*outcome.people, *outcome.over)]
    names = {f"n{n + 5}": n for n in range(len(case.notes))}
    ended = {e.note for e in outcome.end if e.state == "ended"}
    touched = {e.note for e in outcome.end}
    bad = {
        "wrong": _matching(new, case.never),
        "once": _matching(lasting, case.once),
        "missing": [p for p in case.keep if not _matching(new, (p,))],
        "lost": [],
        "stale": [],
    }
    if case.end is not None:
        may = {ref for ref, n in names.items() if n in (*case.end, *case.either)}
        must = {ref for ref, n in names.items() if n in case.end}
        texts = {k.ref: k.text for k in material(case).notes}
        bad["lost"] = [texts[ref] for ref in sorted(touched - may)]
        bad["stale"] = [texts[ref] for ref in sorted(must - ended)]
    return bad


def _matching(notes: list[str], patterns: tuple[str, ...]) -> list[str]:
    return [n for n in notes if any(re.search(p, n) for p in patterns)]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=("seen", "unseen", "all"), default="all")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="")
    parser.add_argument("--show", action="store_true")
    options = parser.parse_args()
    only = set(filter(None, options.only.split(",")))
    cases = [
        c
        for c in CASES
        if (not only or c.id in only)
        and (options.set == "all" or c.unseen == (options.set == "unseen"))
    ]
    settings = get_settings()
    model = HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    room, started = asyncio.Semaphore(AT_ONCE), time.monotonic()

    async def one(case: Case) -> Outcome | Exception:
        async with room:
            try:
                return await read(model, material(case))
            except Exception as error:
                return error

    async with asyncio.TaskGroup() as group:
        runs = [(c, [group.create_task(one(c)) for _ in range(options.repeat)]) for c in cases]
    await model.close()
    totals = {(s, kind): 0 for s in (False, True) for kind in (*KINDS, "failed", "runs")}
    for case, tasks in runs:
        shown = []
        for task in tasks:
            outcome = task.result()
            totals[case.unseen, "runs"] += 1
            if isinstance(outcome, Exception):
                totals[case.unseen, "failed"] += 1
                shown.append(f"failed: {type(outcome).__name__} {str(outcome)[:200]}")
                continue
            for kind, what in judge(case, outcome).items():
                if what:
                    totals[case.unseen, kind] += 1
                    shown.append(f"{kind}: {what}")
                    if kind in ("missing", "stale"):
                        found = outcome.found
                        first = [n.text for n in found.add] + [e.note for e in found.end]
                        first += [o.in_words() for o in found.over]
                        shown.append(f"    found at first: {first}")
            if options.show:
                kept = [(n.text, str(n.until or "")) for n in outcome.add]
                people = [p.in_words() for p in (*outcome.people, *outcome.over)]
                end = [(e.note, e.state) for e in outcome.end]
                shown.append(f"    kept {kept} people {people} end {end}")
        if shown:
            print(case.id, *shown, sep="\n  ")
    for unseen in (False, True):
        count = totals[unseen, "runs"]
        if count:
            numbers = "  ".join(f"{k} {totals[unseen, k]}" for k in (*KINDS, "failed"))
            print(f"{'unseen' if unseen else 'seen  '} {count} runs: {numbers}")
    print(f"{time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    asyncio.run(main())
