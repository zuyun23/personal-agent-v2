"""How well does the assistant remember, against other ways to do it? From backend/:

    C="uv run --with mem0ai==2.2.1 python -m evals.compare"
    $C check PEOPLE                     what is wrong with how they were written; asks no model
    $C run NAME PEOPLE --size 100 --ways ours,pieces --dollars 2
    $C sheet NAME                       files for two judges, who write a01.json and b01.json
    $C score NAME                       what they came to

PEOPLE is a folder with a file for each and filler.json. All of it stays in data/, which is not
published. `run` goes on where it was stopped, and refuses to if anything it depends on has
changed: numbers of two kinds of people, words or code are not to be mixed. `--dollars` is what
all runs of that name may cost together, by the list of the provider."""

import argparse
import asyncio
import fcntl
import hashlib
import json
import subprocess
import time
from collections import defaultdict
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from alembic import command
from app.core.config import Settings, get_settings
from app.core.db import Database
from app.domains.memory.finding import by_meaning
from app.llm.meanings import Meanings
from app.llm.model import HttpModel, Model, ModelError
from evals import spend
from evals.compare import answer, judge, ways, world
from evals.compare.vectors import HOME as VECTORS

PACKAGES = ("numpy", "tokenizers", "mem0ai", "qdrant-client")
HOME = Path(__file__).resolve().parents[3] / "data/compare"
WAYS = ("told", "recent", "all", "pieces", "mem0", "mem0-plain", "notes", "ours-words", "ours")


def people(folder: Path) -> tuple[list[world.Person], list[tuple[str, str]]]:
    filler = [(u, a) for u, a in json.loads((folder / "filler.json").read_text())]
    found = [world.load(p) for p in sorted(folder.glob("*.json")) if p.name != "filler.json"]
    if len({person.id for person in found}) < len(found):
        raise SystemExit("two people have the same id")
    return found, filler


def written(folder: Path) -> str:
    found = hashlib.sha256()
    for path in sorted(folder.glob("*.json")):
        found.update(path.name.encode() + path.read_bytes())
    return found.hexdigest()[:16]


def _version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "none"


def folder_of(to: Path) -> Path:
    """The people of a run, if they are still the same."""
    was = json.loads((to / "print.json").read_text())
    folder = Path(was["folder"])
    if written(folder) != was["people"]:
        raise SystemExit("the people have been changed since they were asked")
    return folder


def databases(settings: Settings, run: str) -> list[str]:
    admin = create_engine(make_url(settings.database_url).set(database="postgres"))
    with admin.connect() as connection:
        found = connection.scalars(text("SELECT datname FROM pg_database")).all()
    admin.dispose()
    return [name for name in found if name.startswith(f"agent_compare_{run}_")]


def print_of(folder: Path, settings: Settings) -> dict[str, str]:
    """What the numbers depend on."""
    here = Path(__file__).resolve().parents[2]
    code = subprocess.run(
        ["git", "ls-files", "-s", "app", "alembic", "evals/compare", "uv.lock"],
        cwd=here, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    changed = subprocess.run(
        ["git", "status", "--porcelain", "app", "alembic", "evals/compare", "uv.lock"],
        cwd=here, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    if changed.strip():
        raise SystemExit("commit first: what is measured has to be found again\n" + changed)
    return {
        "packages": " ".join(f"{name} {_version(name)}" for name in PACKAGES),
        "code": hashlib.sha256(code.encode()).hexdigest()[:16],
        "people": written(folder),
        "vectors": hashlib.sha256((VECTORS / "model.safetensors").read_bytes()).hexdigest()[:16],
        "model": f"{settings.llm_model} {settings.llm_reasoning_effort} {settings.llm_max_tokens}",
        "from": settings.llm_base_url,
    }


def database(settings: Settings, name: str) -> Database:
    """One for each person and size, kept until it is dropped by hand."""
    url = make_url(settings.database_url).set(database=name)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        there = "SELECT 1 FROM pg_database WHERE datname = :name"
        if not connection.scalar(text(there), {"name": name}):
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    config = Config("alembic.ini")
    config.attributes["url"] = url.render_as_string(False)
    command.upgrade(config, "head")
    return Database(url.render_as_string(False))


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def add(path: Path, row: Mapping[str, Any]) -> None:
    with path.open("a") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


async def one(
    way: ways.Way,
    model: spend.Counted,
    person: world.Person,
    talks: list[world.Talk],
    to: Path,
) -> None:
    """One way with one person: all talks first, then each question by itself."""
    here = {"person": person.id, "size": len(talks), "way": way.name}
    done = {
        row["question"] for row in lines(to / "answers.jsonl") if {k: row[k] for k in here} == here
    }
    if len(done) == len(person.questions):
        return
    model.note = lambda row: add(to / "spent.jsonl", {**here, **row})
    began = time.monotonic()
    await way.keep(talks)
    for question in person.questions:
        if question.id not in done:
            found = await answer.ask(model, way, person, question)
            row = {**here, "question": question.id, "kind": question.kind, **found}
            add(to / "answers.jsonl", row)
    print(f"{person.id} {len(talks)} {way.name}: {time.monotonic() - began:.0f} s", flush=True)


def made(
    name: str, person: world.Person, model: Model, settings: Settings, size: int, run: str
) -> ways.Way:
    match name:
        case "told":
            return ways.Told(person)
        case "recent":
            return ways.Recent()
        case "all":
            return ways.Everything()
        case "pieces":
            from evals.compare.vectors import Bge

            return ways.Pieces(Bge())
        case "mem0" | "mem0-plain":
            from evals.compare.mem0 import Mem0
            from evals.compare.vectors import Bge

            home = HOME / run / f"mem0-{person.id}-{size}"
            return Mem0(model, Bge(), person, home, plain=name == "mem0-plain")
        case "notes" | "ours-words" | "ours":
            db = database(settings, f"agent_compare_{run}_{person.id}_{size}")
            meanings = Meanings(VECTORS, at_once=True)
            chat, talks = name != "notes", meanings if name == "ours" else None
            find = by_meaning(meanings.nearest)
            return ways.Ours(db, model, settings, person, chat, find=find, meanings=talks)
    raise SystemExit(f"no such way: {name}")


async def run(options: argparse.Namespace, folder: Path) -> None:
    settings = get_settings()
    all_, filler = people(folder)
    if found := [f"{p.id}: {fault}" for p in all_ for fault in world.faults(p)]:
        raise SystemExit("\n".join(found))
    to = HOME / options.name
    to.mkdir(parents=True, exist_ok=True)
    now = print_of(folder, settings) | {"folder": str(folder)}
    if (to / "print.json").exists():
        was = json.loads((to / "print.json").read_text())
        if was != now:
            raise SystemExit(f"something has changed since {options.name} began: {was} {now}")
    elif left := databases(settings, options.name):
        raise SystemExit(f"left over from an earlier {options.name}, drop them first: {left}")
    (to / "print.json").write_text(json.dumps(now))
    lock = (to / "lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(f"{options.name} is running already") from None
    before = sum(row["cost"] for row in lines(to / "spent.jsonl"))
    http = HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    key = settings.llm_api_key.get_secret_value()
    purse = spend.Purse(week=options.week, used=spend.weekly(settings.llm_base_url, key))
    model = spend.Counted(http, options.dollars, before, purse=purse)
    try:
        for person in all_:
            if options.only and person.id not in options.only.split(","):
                continue
            talks = world.filled(person, filler, options.size)
            for name in options.ways.split(","):
                way = made(name, person, model, settings, options.size, options.name)
                try:
                    await one(way, model, person, talks, to)
                finally:
                    if isinstance(way, ways.Closes):
                        way.close()
    except (spend.Enough, ModelError) as reason:
        print(f"stopped, to go on later: {reason}")
    finally:
        await http.close()
        print(
            f"spent by {options.name}: {before + model.used['cost']:.3f} dollars, {model.calls} calls now"
        )


def score(to: Path) -> str:
    folder = folder_of(to)
    questions = {(p.id, q.id): q for p in people(folder)[0] for q in p.questions}
    said = {
        (r["person"], r["size"], r["way"], r["question"]): r for r in lines(to / "answers.jsonl")
    }
    key = json.loads((to / "key.json").read_text())
    a, b = (judge.read(to / "sheets", who, len(key)) for who in "ab")
    at = {k["n"]: (k["person"], k["size"], k["way"], k["question"]) for k in key}
    guesses = {
        n: judge.guess(questions[one[0], one[3]], said[one]["answer"]) for n, one in at.items()
    }
    decided, by_name = {}, {" ".join(map(str, one)): n for n, one in at.items()}
    if (to / "decided.json").exists():
        decided = {by_name[k]: v for k, v in json.loads((to / "decided.json").read_text()).items()}
    found, left, sample = judge.settle(a, b, guesses, decided)

    def names(numbers: list[int]) -> str:
        return "\n".join(" ".join(map(str, at[n])) for n in numbers)

    rows = [
        {**k, "kind": questions[k["person"], k["question"]].kind, "verdict": found[k["n"]]}
        for k in key
        if k["n"] in found
    ]
    text = judge.report(rows)
    if left:
        text = f"NOT FINAL: {len(left)} to be decided, in decided.json:\n{names(left)}\n\n{text}"
    took: dict[tuple[int, str], list[int]] = defaultdict(list)
    for row in said.values():
        much = len(row["given"]) + sum(len(one["found"]) for one in row["looked"])
        took[row["size"], row["way"]].append(much)
    much = "\n".join(f"{s} {w}: {sum(m) // len(m)} characters each" for (s, w), m in took.items())
    return f"{text}\n\n{much}\n\nread these again although all agree:\n{names(sample)}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="evals.compare")
    parts = parser.add_subparsers(dest="what", required=True)
    parts.add_parser("check").add_argument("people", type=Path)
    runs = parts.add_parser("run")
    runs.add_argument("name")
    runs.add_argument("people", type=Path)
    runs.add_argument("--size", type=int, required=True)
    runs.add_argument("--ways", default=",".join(WAYS))
    runs.add_argument("--only")
    runs.add_argument("--dollars", type=float, required=True)
    runs.add_argument("--week", type=float, default=spend.WEEK, help="stop at this share of it")
    sheet = parts.add_parser("sheet")
    sheet.add_argument("name")
    sheet.add_argument("--each", type=int, default=60)
    parts.add_parser("score").add_argument("name")
    options = parser.parse_args()
    if options.what == "check":
        all_, filler = people(options.people)
        for person in all_:
            found = world.faults(person)
            found += [f"look at {one}" for one in world.shared(person, filler)]
            print(f"{person.id}: {len(person.talks)} talks, {len(person.questions)} questions")
            print("".join(f"  {fault}\n" for fault in found), end="")
        print(f"{len(filler)} talks of every day")
    elif options.what == "run":
        asyncio.run(run(options, options.people.resolve()))
    elif options.what == "sheet":
        to = HOME / options.name
        folder = folder_of(to)
        questions = {(p.id, q.id): q for p in people(folder)[0] for q in p.questions}
        rows = lines(to / "answers.jsonl")
        print(judge.sheets(rows, questions, to / "sheets", options.each), "sheets")
    else:
        print(score(HOME / options.name))


if __name__ == "__main__":
    main()
