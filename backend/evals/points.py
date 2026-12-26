"""Moments of the long lives, to be answered again. A life goes its own way each time, and two
versions soon talk of different things. Here both begin at the same moment, with the same
talks, books and notes behind them, hear the same words, and only what they do then is judged.

    uv run python -m evals.points save main       # lives up to those moments, once; asks the model
    uv run python -m evals.runs points main some-branch

Saved with the oldest version there is to compare: a newer one brings the database up to date
by itself, the other way round it refuses. What the old version wrote before pulls the answer to
its side or away from it, nobody knows which: what is found here is to be seen in a whole life
as well. Not for what the notes are made of (the old version wrote them), nor for whether
something rings weeks later.
"""

import argparse
import asyncio
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.llm.model import HttpModel, ModelError
from evals.desk import Try, measure
from evals.life import drive, people
from evals.life.check import GRADES, Record, judge
from evals.life.drive import (
    Life,
    Time,
    Watched,
    drop,
    empty,
    happen,
    live,
    moment,
    running,
    upgrade,
)
from evals.life.script import NOT_TOLD, Ask, Event, Person
from evals.runs import HOME, ROOT, code, digest, locked, product
from evals.spend import WEEK, Counted, Purse, weekly

PLACE = HOME / "points"


@dataclass(frozen=True)
class Point:
    """What the script does not say, since in a whole life it need not."""

    # An answer to whatever the assistant may ask back here.
    knows: str = ""
    # What this rests on besides. Had that gone wrong, nobody could say what is right here.
    needs: tuple[str, ...] = ()
    # Life goes on until then, less than a day: whether the old reminder still rings, and the new.
    until: str = ""
    right: str = ""


# What is hard, and of people who may be read. Few people: each has to live up to there once.
POINTS = {
    "cheng": {
        "dentist-moved": Point(needs=("dentist",), until="2027-01-09 14:30"),
        "vet": Point("对 没什么大事", needs=("cat",)),
        "rent-up": Point("对 2月起按4200 别的照旧"),
        "train-off": Point("对 还是提前两小时 别的照旧", until="2027-01-30 08:45"),
        "ask-january": Point(),
        "ask-never": Point(right=NOT_TOLD),
    },
    "he": {
        "pills-changed": Point(
            "对，降脂药停了，降压药早上七点晚上八点都叫我", until="2027-01-24 20:15"
        ),
        "essays-more": Point("还是改了五十篇，提醒就不用了"),
        "list-done": Point("对，都买齐了，不用再记着了"),
        "colleague-name": Point("对，是周澜"),
    },
}
AT_ONCE, LIMIT = 3, 600.0  # Seconds, for one moment, with all that follows from it.


def _whole(person: Person) -> Person:
    """With what is written here."""
    more, life = POINTS.get(person.id, {}), []
    for one in person.life:
        if point := more.get(one.id):
            one = replace(one, needs=(*one.needs, *point.needs))
            if isinstance(one, Ask):
                one = replace(one, right=point.right or one.right)
            else:
                one = replace(one, knows=point.knows or one.knows)
        life.append(one)
    return replace(person, life=tuple(life))


PEOPLE = {person.id: _whole(person) for person in people.PEOPLE if person.id in POINTS}


def files(point: str) -> tuple[Path, Path]:
    return PLACE / f"{point}.dump", PLACE / f"{point}.json"


def there(point: str) -> tuple[Person, Event | Ask]:
    id, _, what = point.partition(".")
    return PEOPLE[id], next(one for one in PEOPLE[id].life if one.id == what)


def _postgres(*command: str, **how: Any) -> None:
    whole = ["docker", "compose", "exec", "-T", "db", *command]
    subprocess.run(whole, cwd=ROOT, check=True, stderr=subprocess.PIPE, **how)


def dump(database: str, to: Path) -> None:
    part = to.with_suffix(".part")
    with part.open("wb") as file:
        _postgres(
            "pg_dump", "-U", "agent", "-Fc", "--no-owner", database,
            stdin=subprocess.DEVNULL, stdout=file,
        )  # fmt: skip
    part.rename(to)


def load(database: str, path: Path) -> None:
    with path.open("rb") as file:
        _postgres(
            "pg_restore", "-U", "agent", "--no-owner", "--exit-on-error", "-d", database,
            stdin=file,
        )  # fmt: skip


def _url(name: str) -> str:
    url = make_url(get_settings().database_url).set(database=f"agent_life_{name}_test")
    return url.render_as_string(False)


# --- saving


def shaky(person: Person, record: Record, ids: Sequence[str]) -> dict[str, list[str]]:
    """The moments something before them has gone wrong for: what is right there is not known."""
    judged = judge(person, record)
    wrong = judged.wrong
    needs = {one.id: one.needs for one in person.life}

    def before(id: str) -> set[str]:
        return {n for need in needs.get(id, ()) for n in (need, *before(need))}

    found = {id: sorted(before(id) & set(wrong)) for id in ids}
    # A sum is also wrong by what was booked and nobody had spent.
    odd = [one for one in judged.read if one.startswith("没人说过的账")]
    odd += [] if record.whole else ["没有跑到最后"]
    for one in person.life:
        if one.id in found and "查账" in one.tests:
            found[one.id] += odd
    return {id: bad for id, bad in found.items() if bad}


async def keep(id: str, week: float) -> None:
    """Lives as this person, and saves the moments on the way."""
    wanted, settings = POINTS[id], get_settings()
    last = max(n for n, one in enumerate(PEOPLE[id].life) if one.id in wanted)
    person = replace(PEOPLE[id], life=PEOPLE[id].life[: last + 1], end=PEOPLE[id].life[last].at)
    purse = Purse(
        week=week, used=weekly(settings.llm_base_url, settings.llm_api_key.get_secret_value())
    )
    url = _url(f"keep_{id}_{digest([str(PLACE).encode()])}")
    saved: dict[str, str] = {}

    async def at_point(one: Event | Ask, life: Life) -> None:
        await purse.check()
        if one.id not in wanted:
            return
        if life.work.resting:
            print(f"{id}.{one.id}: left out, something is being tried again", flush=True)
            return
        path, about = files(f"{id}.{one.id}")
        about.unlink(missing_ok=True)
        held = {"at": life.at.text(), "token": life.token, "months": life.months}
        held |= {"phone": life.phone.holds(), "app": product()}
        # Written down before time goes on, as the lists do as well.
        whole = json.dumps(held, ensure_ascii=False)
        await asyncio.to_thread(dump, make_url(url).database, path)
        saved[one.id] = whole

    PLACE.mkdir(parents=True, exist_ok=True)
    empty(url)
    upgrade(url)
    path, stopped = PLACE / f"{id}.jsonl", ""
    try:
        own = settings.model_copy(update={"database_url": url})
        await live(person, own, path, {"app": product()}, fixed=True, keep=at_point)
    except Exception as error:
        stopped = f"{type(error).__name__}: {error}"
    finally:
        drop(url)
    record = Record(path, person)
    for what, bad in shaky(person, record, [*saved]).items():
        print(f"{id}.{what}: left out, before it went wrong: {', '.join(bad)}")
        files(f"{id}.{what}")[0].unlink()
        del saved[what]
    for what, whole in saved.items():  # Only with this file it is there.
        files(f"{id}.{what}")[1].write_text(whole)
    for trouble in record.troubles:
        print(f"  ! {trouble['at'][:16]} {trouble['what'][:200]}")
    print(f"{id}: saved {', '.join(saved) or 'nothing'}; {record.end['cost']:.3f} dollars")
    if stopped:
        raise SystemExit(f"{id} broke off: {stopped}")


# --- answering again


async def again(point: str, database: str) -> dict[str, Any]:
    """In a process of its own: the clock is that of the process."""
    person, one = there(point)
    path, about = files(point)
    held = json.loads(about.read_text())
    settings = get_settings().model_copy(update={"database_url": _url(database)})
    empty(settings.database_url)
    await asyncio.to_thread(load, make_url(settings.database_url).database, path)
    upgrade(settings.database_url)
    http = HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    counted = Counted(http)
    began = datetime.fromisoformat(held["at"]).astimezone(ZoneInfo(person.zone))
    at, lines = Time(began), []

    def write(line: str, **what: Any) -> None:
        lines.append({"line": line, "at": at.text(), **what})

    write("run", person=person.id, app=product())
    try:
        async with running(settings, Watched(counted), at, write, lambda db: held["token"]) as life:
            life.phone.take(held["phone"])
            life.months = held["months"]
            await _unless_lost(counted, _on(one, life, person))
        write("end")
    finally:
        await http.close()
        at.end()
    for line in lines:
        if line["line"] == "chat":
            since = [m for m in line["messages"] if datetime.fromisoformat(m["at"]) >= began]
            line["messages"] = since
    return {
        "lines": lines,
        "lost": [(str(e), e.back_in and e.back_in.total_seconds()) for e in counted.lost],
        "calls": counted.calls,
        "used": counted.used,
    }


async def _on(one: Event | Ask, life: Life, person: Person) -> None:
    await happen(one, life, person, None)
    if until := POINTS[person.id][one.id].until:
        await life.work.until(moment(until, ZoneInfo(person.zone)), life.phone.notices)
    await life.phone.chat()


async def _unless_lost(counted: Counted, work: Coroutine[Any, Any, None]) -> None:
    """Once the model has been away this does not count. The app would wait for it, for long."""
    task = asyncio.create_task(work)
    while not (await asyncio.wait([task], timeout=1))[0]:
        if counted.lost:
            task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def ask(point: str, model: Counted) -> list[dict[str, Any]]:
    if model.purse is not None:
        await model.purse.check()
    with tempfile.TemporaryDirectory() as folder:
        to = Path(folder) / "came.json"
        name = f"again_{os.getpid()}_{id(to)}"
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "evals.points", "again", point, name, str(to),
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        try:
            async with asyncio.timeout(LIMIT):
                _, said = await process.communicate()
        except TimeoutError:
            raise ModelError(f"{point} took more than {LIMIT:.0f} s", again=False) from None
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
            await asyncio.to_thread(drop, _url(name))
        if process.returncode:
            raise RuntimeError(f"{point}: {said.decode()[-1500:]}")
        came = json.loads(to.read_text())
    model.took(came["calls"], came["used"])
    model.lost += [
        ModelError(error, again=False, back_in=timedelta(seconds=back) if back else None)
        for error, back in came["lost"]
    ]
    return came["lines"]


def faults(point: str, lines: list[dict[str, Any]]) -> list[str]:
    person, one = there(point)
    alone = replace(person, life=(one,))
    record = Record.__new__(Record)
    record.set(lines, alone)
    wrong = judge(alone, record).wrong
    return [f"{p.grade}: {what}：{p.text}" for what, all_ in wrong.items() for p in all_]


def tell(lines: list[dict[str, Any]]) -> str:
    said = []
    for line in lines:
        if line["line"] == "turn":
            did = [r["text"] for r in line["message"].get("receipts") or []]
            said += [f"用户：{line['said']}", f"助手：{line['answer']}", f"（{'；'.join(did)}）"]
        elif line["line"] == "trouble":
            said.append(f"! {line['what']}")
    return "\n    ".join(said)[:3000]


def sweep() -> None:
    """Databases of runs that were killed."""
    admin = create_engine(make_url(_url("x")).set(database="postgres"))
    with admin.connect() as connection:
        names = connection.scalars(
            text("SELECT datname FROM pg_database WHERE datname LIKE 'agent_life_again_%'")
        ).all()
    admin.dispose()
    for name in names:
        whose = name.split("_")[3]
        if whose.isdigit() and not Path(f"/proc/{whose}").exists():
            drop(make_url(_url("x")).set(database=name).render_as_string(False))


def tries() -> list[Try]:
    found = []
    rules = Path(drive.__file__).read_bytes()  # What the user says back is there.
    for id, what in [(id, what) for id, all_ in POINTS.items() for what in all_]:
        point = f"{id}.{what}"
        have = [path.read_bytes() for path in files(point) if path.exists()]
        if len(have) < 2 and "--list" not in sys.argv:
            print(f"{point} is not saved, and left out")
            continue
        # Another past is another question.
        asked = f"{digest([*have, rules])} {there(point)[1]!r} {POINTS[id][what]}"
        found.append(
            Try(point, partial(ask, point), partial(faults, point), tell=tell, asked=asked,
                dump=list, load=list)
        )  # fmt: skip
    if not found:
        raise SystemExit("nothing is saved: evals.points save VERSION")
    return found


def main() -> None:
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "again":
        came = asyncio.run(again(sys.argv[2], sys.argv[3]))
        Path(sys.argv[4]).write_text(json.dumps(came, ensure_ascii=False, default=str))
    elif what == "keep":
        asyncio.run(keep(sys.argv[2], float(sys.argv[3])))
    elif what == "save":
        parser = argparse.ArgumentParser()
        parser.add_argument("version")
        parser.add_argument("--week", type=float, default=WEEK, help="stop at this share of it")
        parser.add_argument("--only", default=",".join(POINTS))
        options = parser.parse_args(sys.argv[2:])
        lock = locked(PLACE / "lock")  # Held until the end.
        env = os.environ | {"EVALS_APP": str(code(options.version))}
        command = [sys.executable, "-m", "evals.points", "keep"]
        started = [
            subprocess.Popen([*command, id, str(options.week)], cwd=ROOT / "backend", env=env)
            for id in options.only.split(",")
        ]
        ended = [process.wait() for process in started]
        lock.close()
        sys.exit(max(map(abs, ended)))
    else:
        if "--list" not in sys.argv:
            sweep()
        asyncio.run(measure(tries(), kinds=GRADES, at_once=AT_ONCE))


if __name__ == "__main__":
    main()
