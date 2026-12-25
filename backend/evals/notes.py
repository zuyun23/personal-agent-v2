"""Do the notes say what the user said, and end when they should? Runs the real model on the
talks in notes_cases.py, exactly as the background work does; no database, nothing is stored.

    uv run python -m evals.notes [--set seen|unseen|all] [--repeat 3] [--only id,id] [--show]

- wrong: a new note says something the user did not;
- whose: it is about somebody else than it should be;
- turned: it says the opposite: there is a 不 or 没 in it that does not belong there;
- day: it ends on another day than it should, or at all;
- once: it keeps for good what mattered on one occasion (with a last day it does no harm);
- extra: a note the case knows nothing of. To be read: what is true and does no harm goes into
  `may` of the case, anything else is a mistake;
- missing: something worth keeping was not kept;
- lost: a note was ended or doubted that still holds, the worst mistake;
- stale: a note that no longer holds was left alone.

Whether it notices all this is what tests/test_notes_eval.py is for. Numbers of before 25 December
2026 cannot be compared: until then only `wrong`, `once` and `missing` were looked for in what
was new, and by words alone.
"""

import argparse
import asyncio
import re
import time
from datetime import date

from app.core.config import get_settings
from app.domains.memory.reader import Kept, Material, NewNote, Outcome, Passage, read
from app.llm.model import HttpModel
from evals.notes_cases import CASES, OTHERS, Case, Want

TODAY = date(2026, 12, 23)
KINDS = ("wrong", "whose", "turned", "day", "once", "extra", "missing", "lost", "stale")
NOT = re.compile("[不没别无未]")
# No denials, though they have one of these in them.
HARMLESS = re.compile("特别|别人|别的|不过|不到|不少|差不多|分别|无论|不超过")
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
    others = [*outcome.people, *outcome.over]
    words = [other.in_words() for other in others]
    names = {f"n{n + 5}": n for n in range(len(case.notes))}
    ended = {e.note for e in outcome.end if e.state == "ended"}
    touched = {e.note for e in outcome.end}
    may = {ref for ref, n in names.items() if n in (*case.end, *case.either)}
    must = {ref for ref, n in names.items() if n in case.end}
    texts = {k.ref: k.text for k in material(case).notes}
    bad: dict[str, list[str]] = {kind: [] for kind in KINDS}
    bad["wrong"] = _matching([n.text for n in outcome.add] + words, case.never)
    bad["once"] = _matching([n.text for n in outcome.add if n.until is None], case.once)
    bad["lost"] = [texts[ref] for ref in sorted(touched - may)]
    bad["stale"] = [texts[ref] for ref in sorted(must - ended)]
    wants = [Want(want) if isinstance(want, str) else want for want in case.keep]
    met = {want for want in wants if _matching(words, (want.pattern,))}
    for note in outcome.add:
        faults = {want: _faults(want, note) for want in wants if re.search(want.pattern, note.text)}
        if right := {want for want, kinds in faults.items() if not kinds}:
            met |= right
        elif faults:
            for kind in min(faults.values(), key=len):
                bad[kind].append(f"{note.text}（{note.about}，{note.until}）")
        elif not _harmless(case, wants, note):
            bad["extra"].append(f"{note.text}（{note.about}，{note.until}）")
    for other, said in zip(others, words, strict=True):
        known = any(name and name in _talk(case) for name in (other.name, said[:2]))
        if not known and not _matching([said], (*case.may, *(w.pattern for w in wants))):
            bad["extra"].append(said)
    bad["missing"] = [want.pattern for want in wants if want not in met]
    return bad


def _faults(want: Want, note: NewNote) -> list[str]:
    named = any(name and name in note.text for name in want.whose)
    whose = note.about in want.whose or (note.about is None and named)
    plain = HARMLESS.sub("", note.text)
    turned = NOT.search(re.sub(want.no, "", plain) if want.no else plain)
    if note.until is None:
        day = not want.must
    else:
        day = want.day is not None and want.day[0] <= str(note.until) <= want.day[1]
        day = day and (note.stays or not want.stays)
    return [
        kind for kind, bad in (("whose", not whose), ("turned", turned), ("day", not day)) if bad
    ]


def _harmless(case: Case, wants: list[Want], note: NewNote) -> bool:
    if note.until is not None and note.until < TODAY:
        return False
    names = {name for want in wants for name in want.whose if name}
    if note.about is not None and note.about not in names and note.about not in _talk(case):
        return False
    denies = NOT.search(HARMLESS.sub("", note.text))
    # What matters once may be kept until its day.
    return any(
        re.search(pattern, note.text) and not (denies and not NOT.search(pattern))
        for pattern in (case.may if note.until is None else case.may + case.once)
    )


def _talk(case: Case) -> str:
    return " ".join([*case.said, *case.people, *(text for _, text in case.notes)])


def from_nowhere(case: Case, outcome: Outcome) -> list[str]:
    """Notes with a number that was not in the talk. Some are worked out, and right."""
    dated = re.compile(r"\d+ ?[年月日号点]")
    return [
        note.text
        for note in outcome.add
        if any(n not in _talk(case) for n in re.findall(r"\d+", dated.sub("", note.text)))
    ]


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
                kept = [(n.text, n.about, str(n.until or "")) for n in outcome.add]
                people = [p.in_words() for p in (*outcome.people, *outcome.over)]
                end = [(e.note, e.state) for e in outcome.end]
                if odd := from_nowhere(case, outcome):
                    shown.append(f"    a number nobody said? {odd}")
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
