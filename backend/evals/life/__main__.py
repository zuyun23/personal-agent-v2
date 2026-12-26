"""Lets invented people live with the assistant for weeks, and finds what it got wrong.
Runs the whole app with the real model, each person in a process and a database of their own.

    uv run python -m evals.life [cheng ...] [--until 2027-01-14] [--runs 1]
    uv run python -m evals.life --judge ../data/life/cheng-1.jsonl ...   judge old records again
    uv run python -m evals.life --sum ../data/life/*-1.jsonl   add them up, by person and ability
    uv run python -m evals.life --read ../data/life/cheng-1.jsonl    the whole of it, to be read
    uv run python -m evals.life --doubt ../data/life/cheng-1.jsonl   said without any ground?
    uv run python -m evals.life --break ../data/life/cheng-1.jsonl ...   are breaks noticed?
    uv run python -m evals.life --cover   which abilities the scripts test, and how hard

The records go to data/life, which is not in the repository. Of an unseen person only the
numbers are shown: whoever reads more makes that person a seen one."""

import argparse
import asyncio
import hashlib
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

from sqlalchemy.engine import make_url

from app.core.config import get_settings
from evals.life import doubts, people, talk
from evals.life.breaks import missed
from evals.life.check import GRADES, Record, judge
from evals.life.drive import drop, fresh, live
from evals.life.script import LEVELS, NEEDED, Person

BACKEND = Path(__file__).parents[2]
RECORDS = BACKEND.parent / "data" / "life"
PEOPLE = {person.id: person for person in people.PEOPLE}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("who", nargs="*", default=[])
    parser.add_argument("--until", default="")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--first", type=int, default=1, help="number of the first run")
    parser.add_argument("--fixed", action="store_true", help="no model plays the user")
    parser.add_argument("--one", help="for its own use: person, number of the run")
    parser.add_argument("--judge", nargs="+", type=Path)
    parser.add_argument("--sum", nargs="+", type=Path)
    parser.add_argument("--break", dest="broken", nargs="+", type=Path)
    parser.add_argument("--read", nargs="+", type=Path, help="the talks, for a reader")
    parser.add_argument("--doubt", nargs="+", type=Path, help="what was said without ground")
    parser.add_argument("--cover", action="store_true", help="what is tested, and what is not")
    options = parser.parse_args()
    if options.cover:
        cover()
    elif options.read:
        for path in options.read:
            read(path)
    elif options.doubt:
        asyncio.run(doubt(options.doubt))
    elif options.broken:
        broke(options.broken)
    elif options.sum:
        add_up(options.sum)
    elif options.judge:
        for path in options.judge:
            tell(path)
    elif options.one:
        id, run = options.one.split("-")
        asyncio.run(one(id, int(run), options.until, options.fixed))
    else:
        started = []
        for id in options.who or [p.id for p in people.PEOPLE if not p.unseen]:
            for run in range(options.first, options.first + options.runs):
                command = [sys.executable, "-m", "evals.life", "--one", f"{id}-{run}"]
                command += ["--until", options.until] if options.until else []
                command += ["--fixed"] if options.fixed else []
                started.append((f"{id}-{run}", subprocess.Popen(command, cwd=BACKEND)))
        for name, process in started:
            process.wait()
            tell(RECORDS / f"{name}.jsonl")


async def one(id: str, run: int, until: str, fixed: bool) -> None:
    person = PEOPLE[id]
    if until:
        life = tuple(x for x in person.life if x.at < until)
        person = replace(person, life=life, end=f"{until} 00:00")
    settings = get_settings()
    url = make_url(settings.database_url).set(database=f"agent_life_{id}{run}_test")
    url = url.render_as_string(False)
    about = {
        "app": _git("rev-parse", "--short", "HEAD") + ("+" if _git("status", "--short") else ""),
        "script": hashlib.sha256(repr(person).encode()).hexdigest()[:12],
    }
    fresh(url)
    try:
        path = RECORDS / f"{id}-{run}.jsonl"
        await live(
            person, settings.model_copy(update={"database_url": url}), path, about, fixed=fixed
        )
    finally:
        drop(url)


def cover() -> None:
    """How many events there are for each ability and level, and how many people they happen to."""
    met: dict[tuple[str, int], list[str]] = {}
    for person in people.PEOPLE:
        for one in person.life:
            for tag in one.tests.split():
                ability, level = tag.split(".")
                assert ability in NEEDED and int(level) in LEVELS, tag
                met.setdefault((ability, int(level)), []).append(person.id)
    print("件数/人数".ljust(8), *(name.ljust(5) for name in LEVELS.values()))
    lacking = {1: [], 0: []}
    for ability, needed in NEEDED.items():
        shown = []
        for level, name in LEVELS.items():
            ids = met.get((ability, level), [])
            shown.append(f"{len(ids)}/{len(set(ids))}" if ids else "缺" if level in needed else "·")
            if level in needed and len(set(ids)) < 2:
                lacking[len(set(ids))].append(f"{ability}·{name}")
        print(ability.ljust(9 - len(ability) // 2), *(s.ljust(8) for s in shown))
    print(f"\n必测 {sum(map(len, NEEDED.values()))} 格")
    print("还空着的：", "、".join(lacking[0]) or "没有")
    print("只有一个人碰到的：", "、".join(lacking[1]) or "没有")


def broke(paths: list[Path]) -> None:
    """Breaks records on purpose, and tells how much of it the checks notice."""
    all_: dict[tuple[str, str], list[int]] = {}
    unseen = []
    for path in paths:
        person = _person(path)
        counts, missed_ = missed(person, Record(path, person))
        unseen += [f"{path.stem} {what}" for what in missed_] if not person.unseen else []
        for kind, (made, noticed) in counts.items():
            sum_ = all_.setdefault(kind, [0, 0])
            sum_[0] += made
            sum_[1] += noticed
    for (grade, what), (made, noticed) in sorted(all_.items(), key=lambda x: GRADES.find(x[0][0])):
        print(f"{grade} {what.ljust(12)} 弄坏 {made}，查出 {noticed}")
    print("一共弄坏 {}，查出 {}".format(*(sum(c[n] for c in all_.values()) for n in (0, 1))))
    for what in unseen:
        print("  没查出：", what[:300])


def read(path: Path) -> None:
    """All that a person said and saw, in order, for someone who has to judge it."""
    person = _person(path)
    print(talk.head(path.stem, person))
    for day in talk.days(Record(path, person)):
        print(f"\n## {day.name}\n{day.text}")


async def doubt(paths: list[Path]) -> None:
    """What another model finds the assistant said without any ground. Slow, and to be checked
    by hand: it shows where to look, it is no verdict."""
    model = doubts.reading(get_settings())
    try:
        for path in paths:
            person = _person(path)
            found = await doubts.Reader(model).read(Record(path, person))
            print(f"{path.stem}: {found.answers} answers, {len(found.doubts)} in doubt")
            for one in found.doubts if not person.unseen else ():
                print(f"  {one.day}「{one.said}」{one.why}")
    finally:
        await model.close()


def _person(path: Path) -> Person:
    return PEOPLE[path.stem.split("-")[0]]


def _git(*what: str) -> str:
    return subprocess.run(
        ["git", *what], cwd=BACKEND, capture_output=True, text=True
    ).stdout.strip()


def add_up(paths: list[Path]) -> None:
    """How often each ability was put to the test, and how often it went wrong."""
    people: dict[str, Counter[str]] = {}
    tested: dict[str, list[int]] = {}
    for path in paths:
        person = _person(path)
        record = Record(path, person)
        if not record.whole:
            print(f"{path.stem} broke off and is left out")
            continue
        found = judge(person, record)
        its = people.setdefault(person.id, Counter())
        its.update(months=1, checked=found.checked, wrong=len(found.wrong), **found.worst())
        # What went wrong with somebody unseen is not to be known, not even in what.
        for tag, (times, wrong) in found.tested.items() if not person.unseen else ():
            counted = tested.setdefault(tag.partition(".")[0], [0, 0])
            counted[0] += times
            counted[1] += wrong
    everybody = sum(people.values(), Counter())
    for name, its in [*people.items(), ("all", everybody)]:
        print(
            f"{name}: {its['months']} months, {its['checked']} checked, {its['wrong']} wrong ("
            + " ".join(f"{grade}{its[grade]}" for grade in GRADES)
            + ")"
        )
    for ability, (times, wrong) in sorted(tested.items(), key=lambda one: -one[1][0]):
        print(f"  {ability}: {times} tried, {wrong} wrong")


def tell(path: Path) -> None:
    person = _person(path)
    record = Record(path, person)
    found = judge(person, record)
    end = record.end or {}
    print(
        f"\n== {path.stem}  {record.run['app']}  {len(record.turns)} turns, "
        f"{len(record.notices)} notices, {end.get('seconds', '?')} s, "
        f"{end.get('calls', '?')} calls, tokens {end.get('tokens', '?')}"
    )
    print(
        f"{found.checked} checked, {len(found.wrong)} went wrong, "
        f"{len(found.follows)} only because of these, {len(found.read)} to read"
    )
    print("  ".join(f"{grade} {n}" for grade, n in found.worst().items()))
    for trouble in found.troubles:
        print(f"  ! {trouble}")
    if person.unseen:
        return
    for what, problems in found.wrong.items():
        print(f"  ✕ {what}", *problems, sep="\n      ")
    for name, some in (("因此也不对", found.follows), ("要人看", found.read)):
        for text in some:
            print(f"  · {name}：{text}")


if __name__ == "__main__":
    main()
