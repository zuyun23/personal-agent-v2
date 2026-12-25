"""Whether the note a message needs is among those the model gets to see, when there are many.
Costs nothing: no model is asked. From backend/, with a database of its own:

    AGENT_TEST_DATABASE=agent_recall_test uv run python -m evals.recall
    ... --final       the questions kept back; look at them once, when nothing is tuned any more

Each of the invented notes lies somewhere among N others: three that look like it for each, and
made-up ones of every day. This measures only the finding. The notes are stored directly, so it
says nothing about how well they are noted, and nothing about other ways to remember."""

import argparse
import json
import math
import random
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.accounts import service
from app.core.db import Database
from app.domains.memory import notes
from app.domains.memory.models import Note
from app.kernel.domain import Asking
from tests import conftest

NOW = datetime(2026, 12, 25, 4, tzinfo=UTC)
SIZES = (50, 150, 300, 1000, 3000)
SEEDS = 5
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


def pieces(text: str) -> list[str]:
    """Single characters say little in Chinese, but 糖 or 猫 may be all there is in common."""
    found = []
    for run in re.findall(r"[一-鿿]+|[a-z0-9.]+", text.lower()):
        if "一" <= run[0] <= "鿿":
            found += [*run, *(run[i : i + 2] for i in range(len(run) - 1))]
        else:
            found.append(run)
    return found


class Index:
    """BM25 over pieces of words."""

    def __init__(self, texts: Sequence[str]) -> None:
        self.rows = [Counter(pieces(text)) for text in texts]
        self.lengths = [sum(row.values()) for row in self.rows]
        self.usual = sum(self.lengths) / len(self.lengths)
        there = Counter(piece for row in self.rows for piece in row)
        self.worth = {p: math.log(1 + (len(texts) - n + 0.5) / (n + 0.5)) for p, n in there.items()}

    def best(self, asked: str) -> list[int]:
        """Only those with something in common; of equal ones the newest first."""
        words = set(pieces(asked)) & self.worth.keys()
        scores = []
        for i, row in enumerate(self.rows):
            long = 0.25 + 0.75 * self.lengths[i] / self.usual
            score = sum(
                self.worth[w] * 2.2 * row[w] / (row[w] + 1.2 * long) for w in words if w in row
            )
            if score:
                scores.append((score, i))
        return [i for _, i in sorted(scores, reverse=True)]


def shown_now(session: Session, size: int, seed: int, all_: Sequence[Kept]) -> set[str]:
    """The cases whose note is in what the model gets today, by the code that makes it."""
    user = service.add_user(session, f"{size}-{seed}").id
    first = NOW - timedelta(days=1 + size // 8)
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
    brief = notes.brief(session, Asking(user, "Asia/Shanghai", NOW))
    return {one.case for one in all_ if one.case and one.text in brief}


def newest(all_: Sequence[Kept], room: int) -> set[int]:
    found = set()
    for i in range(len(all_) - 1, -1, -1):
        room -= len(all_[i].text) + LINE
        if room < 0:
            break
        found.add(i)
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--final", action="store_true")
    parser.add_argument(
        "--missed", action="store_true", help="show what 20 do not hold at the largest size"
    )
    wanted = parser.parse_args()
    name = "final" if wanted.final else "tuning"
    cases = json.loads((Path(__file__).parent / f"recall_{name}.json").read_text())
    db = Database(conftest.database_url.__wrapped__())
    ways = ["today", *(f"{kind} {most}" for kind in KINDS for most in (5, 10, 20, 40))]
    ways += [f"{kind} 20+new" for kind in KINDS]
    print(f"{len(cases)} notes, {SEEDS} lives of each size; how many of 100 get to the model")
    print(f"{'notes':>6}" + "".join(f"{way:>14}" for way in ways))
    missed: Counter[tuple[str, str]] = Counter()
    for size in SIZES:
        got: Counter[str] = Counter()
        for seed in range(SEEDS):
            all_ = life(cases, size, seed)
            with db.begin() as session:
                now = shown_now(session, size, seed, all_)
                session.rollback()
            index = Index([one.text for one in all_])
            place = {one.case: i for i, one in enumerate(all_) if one.case}
            for case in cases:
                got["today"] += case["id"] in now
                for kind in KINDS:
                    best = index.best(case["ask"][kind])
                    for most in (5, 10, 20, 40):
                        got[f"{kind} {most}"] += place[case["id"]] in best[:most]
                    top = best[:20]
                    room = notes.BRIEF_CHARS - sum(len(all_[i].text) + LINE for i in top)
                    held = place[case["id"]] in {*top, *newest(all_, room)}
                    got[f"{kind} 20+new"] += held
                    if place[case["id"]] not in top and size == SIZES[-1]:
                        missed[case["id"], kind] += 1
        print(f"{size:>6}" + "".join(f"{100 * got[w] / SEEDS / len(cases):>14.0f}" for w in ways))
    if wanted.missed:
        by_id = {case["id"]: case for case in cases}
        for (id, kind), times in missed.most_common():
            print(f"{times}/{SEEDS} {kind}: {by_id[id]['note']} <- {by_id[id]['ask'][kind]}")


if __name__ == "__main__":
    main()
