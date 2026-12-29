"""Does somebody with some 300 notes get right answers? Asks the real model, through the prompt,
the tools and the loop of the product (evals.desk), once for each way to pick what it is shown.
evals.finding says what is shown, this what comes of it. From backend/, with a database of its own:

    export AGENT_TEST_DATABASE=agent_recall_test OPENBLAS_NUM_THREADS=1
    uv run python -m evals.answering run NAME ../data/old/tuning --dollars 0.3 [--only q1,q2]
    uv run python -m evals.answering score NAME [--show]

`before` is how it was until 2026-12-26: 6000 characters, found by words. `after`: 16000, found
by what they mean. `meant`: 6000, by what they mean, to see what that alone does (--ways
before,meant). Everything goes to data/old/runs/NAME.jsonl. `run` goes on where it was
stopped, both ways of one question next to each other, so that wherever it stops they were asked
the same. Looking in old talks finds the notes, also ended ones, for there are no talks. Nothing
is stored and nothing looked up on the web.

`sheet` writes what nobody has judged yet, without the way it came from, for judges, who write
a1.json for sheet1.json. A row with "void" does not count and is asked again."""

import argparse
import asyncio
import json
import random
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import monotonic
from typing import Any

from app import areas
from app.chat import domain as chat
from app.core.config import get_settings
from app.core.db import Database
from app.domains.memory import notes
from app.domains.memory.finding import by_meaning, by_words
from app.kernel.domain import Asking
from app.llm.meanings import Meanings
from app.llm.model import HttpModel
from evals.compare.judge import HOW, guess
from evals.compare.vectors import HOME
from evals.desk import ZONE, turn
from evals.finding import noon, store
from evals.old import Asked, Life, load
from evals.runs import chance
from evals.spend import WEEK, Counted, Enough, Purse, weekly
from tests import conftest

RUNS = Path(__file__).resolve().parents[2] / "data/old/runs"
WAYS = ("before", "after", "meant")
AT_ONCE, FOUND = 4, 12
type Row = dict[str, Any]


def briefs(db: Database, life: Life, more: int) -> dict[tuple[str, str], str]:
    """What the model is told of the memory, by way and question."""
    # As much of them as was allowed: all, what matters, what is found.
    meant = by_meaning(Meanings(HOME, at_once=True).nearest)
    rooms = {"before": (6000, 3000, 2000, by_words), "meant": (6000, 3000, 2000, meant)}
    rooms["after"] = (
        notes.BRIEF_CHARS,
        notes.VITAL_CHARS,
        notes.FOUND_CHARS,
        meant,
    )
    kept = notes.BRIEF_CHARS, notes.VITAL_CHARS, notes.FOUND_CHARS
    told = {}
    with db.begin() as session:
        user, _ = store(session, f"{life.id}-{more}", life, more)
        for way, (*room, find) in rooms.items():
            notes.BRIEF_CHARS, notes.VITAL_CHARS, notes.FOUND_CHARS = room
            for q in life.questions:
                asking = Asking(user, ZONE, noon(life.asked_at), question=q.ask, before=q.before)
                told[way, q.id] = notes.brief(session, asking, find)
        notes.BRIEF_CHARS, notes.VITAL_CHARS, notes.FOUND_CHARS = kept
        session.rollback()
    return told


def looked(life: Life, words: list[str]) -> list[dict[str, str]]:
    """As the search in old talks does: those with the most of the words, the latest first."""
    score = {n.id: sum(w.lower() in n.text.lower() for w in words if w) for n in life.notes}
    best = sorted((n for n in life.notes if score[n.id]), key=lambda n: n.said, reverse=True)
    best = sorted(best, key=lambda n: score[n.id], reverse=True)[:FOUND]
    return [
        {"who": "对方", "at": str(n.said), "text": f"{n.about}：{n.text}" if n.about else n.text}
        for n in sorted(best, key=lambda n: n.said)
    ]


def rows_of(path: Path) -> list[Row]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def run(options: argparse.Namespace) -> None:
    lives = [load(path) for path in sorted(options.people.glob("*.json"))]
    RUNS.mkdir(parents=True, exist_ok=True)
    path = RUNS / f"{options.name}.jsonl"
    old = rows_of(path)
    settings = get_settings()
    http = HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    key = settings.llm_api_key.get_secret_value()
    purse = Purse(week=options.week, used=weekly(settings.llm_base_url, key))
    # What is looked for is made up here, by words: the tool must not promise more.
    domains = [
        replace(chat.domain() if d.name == "chat" else d, brief=None)
        for d in areas.everything(settings)
    ]
    db = Database(conftest.database_url.__wrapped__())
    told = {life.id: briefs(db, life, options.more) for life in lives}
    done = {(r["person"], r["question"], r["way"], r["n"]) for r in old if not r.get("void")}
    only = set(filter(None, options.only.split(",")))
    spent, room = sum(r["cost"] for r in old), asyncio.Semaphore(AT_ONCE)
    stopped = ""

    async def one(life: Life, q: Asked, way: str, n: int) -> None:
        nonlocal spent, stopped
        if stopped:
            return
        model = Counted(http, options.dollars, spent, purse=purse)

        def pretend(tool: str, arguments: Any) -> Any:
            if tool == "search_chat":
                return {"found": looked(life, arguments.words)}
            return {"done": True}

        at, began = noon(life.asked_at), monotonic()
        try:
            came = await turn(
                model,
                domains,
                q.ask,
                at=at + timedelta(minutes=1),
                earlier=(q.before, "好的。") if q.before else (),
                known=told[life.id][way, q.id],
                pretend=pretend,
            )
        except Enough as error:
            stopped = str(error)
            return
        except Exception as error:
            print(f"{q.id} {way}: {type(error).__name__}: {error}"[:200], flush=True)
            spent += model.used["cost"]
            if getattr(error, "back_in", None):  # Used up until then.
                stopped = str(error)
            return
        spent += model.used["cost"]
        row = {
            "person": life.id, "question": q.id, "kind": q.kind, "way": way, "n": n,
            "answer": came.text, "tools": [name for name, _ in came.calls],
            "seconds": round(monotonic() - began, 1), "calls": model.calls, **model.used,
        }  # fmt: skip
        with path.open("a") as file:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")

    async def both(life: Life, q: Asked, n: int) -> None:
        async with room:
            # Which goes first is left to chance: the second may find the start of it remembered.
            for way in random.sample(options.ways, 2):
                if (life.id, q.id, way, n) not in done:
                    await one(life, q, way, n)

    for n in range(options.repeat):
        asked = [(life, q) for life in lives for q in life.questions if not only or q.id in only]
        random.Random(n).shuffle(asked)
        await asyncio.gather(*(both(life, q, n) for life, q in asked))
    await http.close()
    print(f"spent {spent:.3f} dollars by the list{'; stopped: ' + stopped if stopped else ''}")


def paired(rows: list[Row], ways: list[str]) -> list[Row]:
    """Only what was asked both ways."""
    rows = [r for r in rows if not r.get("void") and r["way"] in ways]
    both = Counter((r["person"], r["question"], r["n"]) for r in rows)
    return [r for r in rows if both[r["person"], r["question"], r["n"]] == len(ways)]


def verdicts_in(folder: Path) -> dict[int, str]:
    files = sorted(folder.glob("a*.json"))
    return {one["n"]: one["verdict"] for f in files for one in json.loads(f.read_text())}


def judged(path: Path, rows: list[Row], questions: dict[tuple[str, str], Asked]) -> Iterator[Row]:
    verdicts = verdicts_in(path.with_suffix(""))
    for i, row in enumerate(rows):
        words = guess(questions[row["person"], row["question"]], row["answer"])  # type: ignore[arg-type]
        yield row | {"i": i, "words": words, "verdict": verdicts.get(i) or words}


def score(options: argparse.Namespace) -> None:
    path = RUNS / f"{options.name}.jsonl"
    questions = {(life.id, q.id): q for life in _lives(options) for q in life.questions}
    rows = paired(list(judged(path, rows_of(path), questions)), options.ways)
    kinds = list(dict.fromkeys(q.kind for q in questions.values()))
    print(f"{'':8}" + "".join(f"{kind:>9}" for kind in kinds) + "      all  open  s  tools  in")
    for way in options.ways:
        mine = [r for r in rows if r["way"] == way]
        right = Counter(r["kind"] for r in mine if r["verdict"] == "right")
        of = Counter(r["kind"] for r in mine)
        waits = sorted(r["seconds"] for r in mine) or [0]
        print(
            f"{way:8}"
            + "".join(f"{f'{right[k]}/{of[k]}':>9}" for k in kinds)
            + f"{f'{right.total()}/{len(mine)}':>9}{sum(not r['verdict'] for r in mine):>6}"
            + f"{waits[len(waits) // 2]:>4.0f}{sum(bool(r['tools']) for r in mine):>5}"
            + f"{sum(r['in'] for r in mine) / max(len(mine), 1):>8.0f}"
        )
    # By questions: the same one asked three times is not three trials.
    sums: dict[tuple[str, str], int] = defaultdict(int)
    for r in rows:
        sums[r["person"], r["question"]] += (r["verdict"] == "right") * (1, -1)[
            r["way"] == options.ways[0]
        ]
    won, lost = [q for q, n in sums.items() if n > 0], [q for q, n in sums.items() if n < 0]
    print(
        f"{options.ways[1]} is better at {len(won)}, worse at {len(lost)}: by chance {chance(len(won), len(lost)):.3f}"
    )
    print("better", *(q for _, q in won), "| worse", *(q for _, q in lost))
    if options.show:
        for r in rows:
            if r["verdict"] != "right":
                q = questions[r["person"], r["question"]]
                print(
                    f"\n{r['way']} {q.id} {q.kind} {r['verdict']}: {q.ask}\n  = {q.truth}\n  {r['answer'][:300]}"
                )


def sheet(options: argparse.Namespace) -> None:
    """All of it, not only what is open: words alone are wrong too now and then."""
    path = RUNS / f"{options.name}.jsonl"
    questions = {(life.id, q.id): q for life in _lives(options) for q in life.questions}
    to = path.with_suffix("")
    to.mkdir(exist_ok=True)
    known, there = verdicts_in(to), len(list(to.glob("a*.json")))
    rows = [
        {
            "n": i,
            "ask": "\n".join(filter(None, (q.before, q.ask))),
            "truth": q.truth,
            "answer": r["answer"],
        }
        for i, r in enumerate(rows_of(path))
        if i not in known and not r.get("void")
        for q in (questions[r["person"], r["question"]],)
    ]
    random.Random(1).shuffle(rows)
    (to / "how.txt").write_text(HOW)
    for k in range(options.parts):
        text = json.dumps(rows[k :: options.parts], ensure_ascii=False, indent=1)
        (to / f"sheet{there + k + 1}.json").write_text(text)
    print(len(rows), "answers in", to)


def _lives(options: argparse.Namespace) -> list[Life]:
    return [load(path) for path in sorted(options.people.glob("*.json"))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("do", choices=("run", "score", "sheet"))
    parser.add_argument("name")
    parser.add_argument("people", type=Path, nargs="?", default=Path("../data/old/tuning"))
    parser.add_argument("--dollars", type=float, default=0.1, help="for all runs of that name")
    parser.add_argument("--week", type=float, default=WEEK, help="stop at this share of the week")
    parser.add_argument("--more", type=int, default=0, help="made-up notes besides")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--only", default="")
    parser.add_argument("--parts", type=int, default=2)
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--ways", default="before,after", help="two: " + ", ".join(WAYS))
    options = parser.parse_args()
    options.ways = options.ways.split(",")
    if len(options.ways) != 2 or not set(options.ways) <= set(WAYS):
        raise SystemExit("two of " + ", ".join(WAYS))
    if options.show and "final" in options.people.resolve().parts:
        raise SystemExit("whoever changes the program is not to see these")
    match options.do:
        case "run":
            asyncio.run(run(options))
        case "score":
            score(options)
        case "sheet":
            sheet(options)


if __name__ == "__main__":
    main()
