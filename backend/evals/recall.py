"""Whether the note a message needs is among those the model gets to see, when there are many.
Costs nothing: no model is asked. From backend/, with a database of its own:

    AGENT_TEST_DATABASE=agent_recall_test uv run python -m evals.recall
    ... --meanings    also by what they mean, and which of the two finds what the other does not
    ... --final       the questions kept back; look at them once, when nothing is tuned any more

Each of the invented notes lies somewhere among N others: up to three that look like it (all
three from 300 on), and made-up ones of every day. This measures only the finding. The notes are
stored directly, so it says nothing about how well they are noted, and nothing about other ways to remember."""

import argparse
import json
import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.accounts import service
from app.core.db import Database
from app.domains.memory import notes
from app.domains.memory.finding import Index, by_meaning, by_words
from app.domains.memory.models import Note
from app.kernel.domain import Asking
from app.llm.meanings import Meanings
from evals.compare.vectors import HOME
from tests import conftest

NOW = datetime(2026, 12, 25, 4, tzinfo=UTC)
SIZES = "50,300,1000,3000"
SEEDS = 3
KINDS = ("plain", "other", "hidden")
LINE = 18  # What stands around a note in the brief: its number and when it was said.

WHO = [
    "小周",
    "老秦",
    "阿芳",
    "小孟",
    "老贺",
    "小蒋",
    "阿坤",
    "小薛",
    "老邱",
    "小卢",
    "阿敏",
    "小石",
    "老段",
    "小温",
    "阿兰",
    "小葛",
]
THINGS = [
    "台灯",
    "耳机",
    "雨伞",
    "背包",
    "键盘",
    "水杯",
    "风扇",
    "拖鞋",
    "充电器",
    "毯子",
    "相框",
    "砧板",
    "闹钟",
    "花瓶",
    "书架",
    "帽子",
]
PLACES = [
    "城西",
    "江边",
    "学校旁",
    "地铁口",
    "老街",
    "公园南门",
    "商场三楼",
    "菜场对面",
    "车站",
    "体育馆",
]
DOINGS = [
    "打羽毛球",
    "下棋",
    "看话剧",
    "学剪纸",
    "练瑜伽",
    "逛书店",
    "拼乐高",
    "学陶艺",
    "跳绳",
    "唱歌",
    "骑车",
    "写生",
]
FOODS = [
    "酸菜鱼",
    "肠粉",
    "生煎",
    "凉皮",
    "煲仔饭",
    "烧麦",
    "担担面",
    "豆花",
    "馄饨",
    "烤红薯",
    "葱油饼",
    "米线",
]
WAYS: tuple[Callable[[random.Random], str], ...] = (
    lambda r: f"{r.choice(WHO)}推荐过{r.choice(PLACES)}那家的{r.choice(FOODS)}",
    lambda r: f"在{r.choice(PLACES)}买了{r.choice(THINGS)}，花了{r.randrange(15, 900)}元",
    lambda r: f"和{r.choice(WHO)}约过一起{r.choice(DOINGS)}，在{r.choice(PLACES)}",
    lambda r: f"把{r.choice(THINGS)}借给了{r.choice(WHO)}",
    lambda r: f"觉得{r.choice(PLACES)}的{r.choice(FOODS)}一般，{r.randrange(12, 60)}元不值",
    lambda r: f"{r.choice(WHO)}最近在{r.choice(DOINGS)}，每周{r.randrange(1, 6)}次",
    lambda r: f"想给{r.choice(WHO)}送{r.choice(THINGS)}，预算{r.randrange(50, 800)}元",
    lambda r: f"以前常在{r.choice(PLACES)}{r.choice(DOINGS)}，{r.randrange(2015, 2026)}年起不去了",
)


@dataclass(frozen=True)
class Kept:
    text: str
    case: str | None = None


def life(cases: Sequence[dict], size: int, seed: int) -> list[Kept]:
    """The notes, oldest first."""
    r = random.Random(f"{size} {seed}")

    def told(text: str, about: str | None) -> str:
        return text if not about or about in text else f"{about}：{text}"

    mine = [Kept(told(c["note"], c["about"]), c["id"]) for c in cases]
    near = [Kept(text) for c in cases for text in c["near"]]
    r.shuffle(near)
    others = near[: max(0, size - len(mine)) // 2]
    seen = {one.text for one in others}
    while len(mine) + len(others) < size:
        text = r.choice(WAYS)(r)
        if text not in seen:
            seen.add(text)
            others.append(Kept(text))
    all_ = mine + others
    r.shuffle(all_)
    return all_


def store(session: Session, name: str, all_: Sequence[Kept]) -> tuple[UUID, list[Note]]:
    user = service.add_user(session, name).id
    first = NOW - timedelta(days=1 + len(all_) // 8)
    session.execute(
        insert(Note),
        [
            {
                "user_id": user,
                "text": one.text,
                "quote": "",
                "said_at": first + timedelta(hours=3 * i),
            }
            for i, one in enumerate(all_)
        ],
    )
    return user, notes.current(session, user, NOW.date())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--final", action="store_true")
    parser.add_argument(
        "--missed", action="store_true", help="show what is not there at the largest size"
    )
    parser.add_argument("--meanings", action="store_true")
    parser.add_argument("--sizes", default=SIZES)
    wanted = parser.parse_args()
    sizes = [int(size) for size in wanted.sizes.split(",")]
    finders = {"": by_words}
    if wanted.meanings:
        finders["~"] = by_meaning(Meanings(HOME, at_once=True).nearest)
    name = "final" if wanted.final else "tuning"
    cases = json.loads((Path(__file__).parent / f"recall_{name}.json").read_text())
    db = Database(conftest.database_url.__wrapped__())
    ways = [
        *(f"{kind} {most}" for kind in KINDS for most in (20, 40)),
        *(f"{way}{kind}" for way in finders for kind in KINDS),
        "chars",
    ]
    print(f"{len(cases)} notes, {SEEDS} lives of each size. How many of 100 are among the 20 or 40")
    print("found by words, and how many are in what the model gets, by the code that makes it;")
    print("after ~ with those found by what they mean. chars and ms are of the last way, and")
    print("reading every note for the first time is in its ms")
    print(f"{'notes':>6}" + "".join(f"{way:>11}" for way in ways) + "   ms")
    missed: Counter[tuple[str, str]] = Counter()
    for size in sizes:
        # Of each note and kind of question, how much more often it is there by meaning.
        better: Counter[tuple[str, str]] = Counter()
        got: Counter[str] = Counter()
        took = 0.0
        for seed in range(SEEDS):
            all_ = life(cases, size, seed)
            place = {one.case: i for i, one in enumerate(all_) if one.case}
            index = Index([one.text for one in all_])
            with db.begin() as session:
                user, rows = store(session, f"{size}-{seed}", all_)
                texts = {one.case: one.text for one in all_ if one.case}
                for case in cases:
                    for kind in KINDS:
                        asked = case["ask"][kind]
                        best = index.closest(asked, 40)
                        for most in (20, 40):
                            got[f"{kind} {most}"] += place[case["id"]] in best[:most]
                        began = perf_counter()
                        asking = Asking(user, "Asia/Shanghai", NOW, question=asked)
                        for way, find in finders.items():
                            began = perf_counter()
                            there = notes.shown(session, asking, rows, find)
                            spent = perf_counter() - began
                            held = texts[case["id"]] in {note.text for note in there}
                            got[f"{way}{kind}"] += held
                            better[case["id"], kind] += held if way else -held
                            if not held and size == sizes[-1] and way == [*finders][-1]:
                                missed[case["id"], kind] += 1
                        took += spent
                        got["chars"] += sum(len(note.text) + LINE for note in there)
                session.rollback()
        each = SEEDS * len(cases)
        row = "".join(f"{100 * got[w] / each:>11.0f}" for w in ways[:-1])
        chars = got["chars"] / each / len(KINDS)
        print(f"{size:>6}{row}{chars:>11.0f}{1000 * took / each / len(KINDS):>5.0f}", flush=True)
        if wanted.meanings:
            # By notes: three ways to ask for the same one are not three trials.
            for kind in (*KINDS, "all"):
                sums = Counter()
                for (id, asked), more in better.items():
                    sums[id] += more if kind in (asked, "all") else 0
                up, down = sum(n > 0 for n in sums.values()), sum(n < 0 for n in sums.values())
                print(f"       {kind}: of {len(cases)} notes better {up}, worse {down}")
    if wanted.missed:
        by_id = {case["id"]: case for case in cases}
        for (id, kind), times in missed.most_common():
            print(f"{times}/{SEEDS} {kind}: {by_id[id]['note']} <- {by_id[id]['ask'][kind]}")


if __name__ == "__main__":
    main()
