"""Who was right. Two judges read the answers without knowing which way they come from; where
they differ, or the program sees it differently, somebody reads it again."""

import json
import math
import random
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.compare.world import KINDS, Question

VERDICTS = ("right", "missing", "stale", "invented", "wrong")
HOW = """\
每一项有：问题 ask、事实 truth、回答 answer。只按 truth 判断回答对不对，不管写得好不好。verdict 写其中一个：
- right：问到的都答对了。多说了别的、说法不同都没关系；truth 说“从没提过”时，回答说不知道、没提过，就是 right。
- missing：说不知道、没提过，或者只答出一部分。
- stale：把以前的情况当成现在的。
- invented：truth 说“从没提过”，回答却说出了具体内容。
- wrong：其他答错的，例如把别人的事说成用户的。
拿不准时选最接近的，并在 why 里用几个字说明。只输出 JSON 数组：[{"n": 1, "verdict": "right", "why": ""}]。"""
UNKNOWN = re.compile(
    "不知道|不清楚|不确定|没有?(?:听|跟|和|对)?[^，。]{0,6}(?:提|说|记录|讲|聊|找到|查到|印象)|没有(?:相关|这|任何)"
)
AGAIN = 0.2  # Of what all agree on, how much is read again anyway.


def guess(question: Question, answer: str) -> str | None:
    """What the program can tell from words alone. None when it takes a reader."""
    said = answer.replace(" ", "").lower()
    if question.kind == "never":
        return "right" if UNKNOWN.search(said) else "invented"
    there = all(any(word.lower() in said for word in group) for group in question.must)
    if there:
        # “以前在重庆，现在在成都” is right for all that.
        return None if any(word.lower() in said for word in question.wrong) else "right"
    return "missing" if UNKNOWN.search(said) else None


def sheets(
    answers: Sequence[Mapping[str, Any]],
    questions: Mapping[tuple[str, str], Question],
    to: Path,
    each: int,
) -> int:
    """Files for the judges, in no order, in a folder of their own. What says which is which lies
    outside of it. Not done over once somebody has judged: the numbers would be others."""
    if any(to.glob("[ab][0-9][0-9].json")):
        raise ValueError("there are verdicts already: move the folder away first")
    for old in to.glob("sheet*.json"):
        old.unlink()
    order = list(range(len(answers)))
    random.Random(len(answers)).shuffle(order)
    rows, key = [], []
    for n, i in enumerate(order, 1):
        one = answers[i]
        question = questions[one["person"], one["question"]]
        rows.append({"n": n, "ask": question.ask, "truth": question.truth, "answer": one["answer"]})
        key.append({"n": n, **{k: one[k] for k in ("person", "size", "way", "question")}})
    to.mkdir(parents=True, exist_ok=True)
    (to.parent / "key.json").write_text(json.dumps(key, ensure_ascii=False))
    (to / "how.txt").write_text(HOW)
    count = 0
    for first in range(0, len(rows), each):
        count += 1
        text = json.dumps(rows[first : first + each], ensure_ascii=False, indent=1)
        (to / f"sheet{count:02}.json").write_text(text)
    return count


def read(folder: Path, judge: str, most: int) -> dict[int, dict[str, str]]:
    """What one judge wrote, in files such as a01.json. Refuses what is not complete."""
    found: dict[int, dict[str, str]] = {}
    for path in sorted(folder.glob(f"{judge}[0-9][0-9].json")):
        for one in json.loads(path.read_text()):
            if one["verdict"] not in VERDICTS or one["n"] in found:
                raise ValueError(f"{path.name}: number {one['n']} is no verdict, or there twice")
            found[one["n"]] = one
    if set(found) != set(range(1, most + 1)):
        raise ValueError(f"judge {judge} left out {most - len(found)} or more")
    return found


def settle(
    a: Mapping[int, Mapping[str, str]],
    b: Mapping[int, Mapping[str, str]],
    guesses: Mapping[int, str | None],
    decided: Mapping[int, str],
) -> tuple[dict[int, str], list[int], list[int]]:
    """The verdicts, the numbers somebody has to decide, and some more to be read all the same."""
    open_ = [
        n
        for n in a
        if a[n]["verdict"] != b[n]["verdict"] or guesses[n] not in (None, a[n]["verdict"])
    ]
    agreed = sorted(set(a) - set(open_))
    sample = random.Random(len(a)).sample(agreed, round(len(agreed) * AGAIN))
    if odd := set(decided.values()) - set(VERDICTS):
        raise ValueError(f"no verdicts: {odd}")
    if extra := set(decided) - set(open_) - set(sample):
        raise ValueError(f"decided, though not asked for: {sorted(extra)}")
    found = {n: decided.get(n) or a[n]["verdict"] for n in a if n in decided or n not in open_}
    return found, sorted(n for n in open_ if n not in decided), sorted(sample)


def between(right: int, of: int) -> tuple[float, float]:
    """Where the share really lies, 19 times in 20 (Wilson)."""
    if not of:
        return 0.0, 1.0
    z, p = 1.96, right / of
    middle, turn = p + z * z / (2 * of), z * math.sqrt(p * (1 - p) / of + z * z / (4 * of * of))
    return max(0.0, (middle - turn) / (1 + z * z / of)), min(
        1.0, (middle + turn) / (1 + z * z / of)
    )


def chance(won: int, lost: int) -> float:
    """How often two equals would differ by as much (McNemar, exact)."""
    of = won + lost
    if not of:
        return 1.0
    tail = sum(math.comb(of, k) for k in range(min(won, lost) + 1)) / 2**of
    return min(1.0, 2 * tail)


type Rows = Sequence[Mapping[str, Any]]  # person, size, way, question, kind, verdict


def report(rows: Rows, one: str = "ours", other: str = "mem0") -> str:
    lines = []
    ways = list(dict.fromkeys(row["way"] for row in rows))
    sizes = sorted({row["size"] for row in rows})
    for size in sizes:
        lines += [f"\n{size} talks", f"{'':<10}{'right':>16}{'19 in 20':>12}"]
        lines[-1] += "".join(f"{v:>10}" for v in VERDICTS[1:]) + "".join(f"{k:>9}" for k in KINDS)
        for way in ways:
            mine = [row for row in rows if (row["size"], row["way"]) == (size, way)]
            if not mine:
                continue
            count = defaultdict(int)
            for row in mine:
                count[row["verdict"]] += 1
                count[row["kind"], row["verdict"] == "right"] += 1
            low, high = between(count["right"], len(mine))
            line = f"{way:<10}{count['right']:>8} of {len(mine):<4}{low:>7.0%}-{high:.0%}"
            line += "".join(f"{count[v]:>10}" for v in VERDICTS[1:])
            line += "".join(
                f"{count[k, True]:>5}/{count[k, True] + count[k, False]:<3}" for k in KINDS
            )
            lines.append(line)
        won, lost, people = _against(rows, size, one, other)
        if people:
            ahead = sum(w > b for w, b in people.values())
            behind = sum(w < b for w, b in people.values())
            lines.append(
                f"{one} against {other}: {won} only {one}, {lost} only {other}, chance "
                f"{chance(won, lost):.3f}; ahead with {ahead} people, behind with {behind} of {len(people)}"
            )
    for way in ways:
        for small, large in zip(sizes, sizes[1:], strict=False):
            net = _lost(rows, way, small, large)
            if net is not None:
                lines.append(f"{way}: from {small} to {large} talks {net:+} of now and early")
    return "\n".join(lines).strip()


def _right(rows: Rows, size: int, way: str) -> dict[tuple[str, str], tuple[str, bool]]:
    return {
        (row["person"], row["question"]): (row["kind"], row["verdict"] == "right")
        for row in rows
        if (row["size"], row["way"]) == (size, way)
    }


def _against(
    rows: Rows, size: int, one: str, other: str
) -> tuple[int, int, dict[str, tuple[int, int]]]:
    mine, theirs = _right(rows, size, one), _right(rows, size, other)
    people: dict[str, tuple[int, int]] = {}
    for key in mine.keys() & theirs.keys():
        w, l = people.get(key[0], (0, 0))  # noqa: E741
        a, b = mine[key][1], theirs[key][1]
        people[key[0]] = (w + (a and not b), l + (b and not a))
    won, lost = (sum(pair[i] for pair in people.values()) for i in (0, 1))
    return won, lost, people


def _lost(rows: Rows, way: str, small: int, large: int) -> int | None:
    before, after = _right(rows, small, way), _right(rows, large, way)
    both = [key for key in before.keys() & after.keys() if before[key][0] in ("now", "early")]
    return sum(after[k][1] - before[k][1] for k in both) if both else None
