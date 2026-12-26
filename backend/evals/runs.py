"""Is a version of the app any worse than another? Keeps what evals.desk.measure runs, and
compares. The questions and the judging are those here, whatever is in the versions.

    uv run python -m evals.runs notes main some-branch [--aim some-day-*,told-*] [--week 50]

1. Both answer everything three times, in turns. Is the whole worse?
2. What went worse is asked ten times more, and only these new runs count. That is what tells a
   question that got worse from one that is wrong now and then anyway. A single one that stands
   out is asked another ten times.
3. What was to get better (--aim, to be written down before looking) is asked ten times and
   counted by itself: among the others it would hide that they got worse.

A version may be compared with itself: then nothing should be found. Run it once more after it
stopped, and it goes on; nothing is asked twice. If only the judging changed, all is judged anew
for nothing. It all lies in data/evals/, with a report for each comparison, and lessons.md, where
what was learnt is to be written by hand.
"""

import argparse
import fcntl
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import tarfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HOME = Path(os.environ.get("EVALS_HOME") or ROOT / "data/evals")
PARTS = ("app", "alembic", "alembic.ini")
FIRST, AGAIN = 3, 10
ODD = 0.05  # So seldom by chance that it is taken for a change.
# So many more faults than before, of ten, and a single question is suspected; it is asked ten times
# more, and this many of the twenty are a change. With ten alone, one comparison in eight of a
# version with itself found something.
WORSE_BY, SURELY = 4, 7
GOOD = 0.85  # So much of what was to get better has to be right.
GRAVE = {"notes": ("wrong", "lost"), "points": ("甲",)}
type Row = dict[str, Any]


def named(id: str, patterns: str) -> bool:
    return not patterns or any(fnmatch(id, one.strip()) for one in patterns.split(","))


def judged(what: Any, came: Any) -> Row:
    return {"faults": what.faults(came), "told": what.tell(came)}


class Store:
    """The rows of one version: results.jsonl has all that ever came, `rows` what still counts,
    by question and number. A question that was changed since is to be asked again."""

    def __init__(self, folder: Path | None, tries: Sequence[Any], model: tuple[str, ...]) -> None:
        self.rows: dict[tuple[str, int], Row] = {}
        self.spent = 0.0
        self._folder = folder
        by_id = {t.id: t for t in tries}
        if len(by_id) != len(tries):
            raise SystemExit("two questions have the same id")
        if folder is None:
            return
        folder.mkdir(parents=True, exist_ok=True)
        self._lock = locked(folder / "lock")
        now = {"app": product(), "model": list(model)}
        about = folder / "run.json"
        if about.exists() and (was := json.loads(about.read_text())) != now:
            raise SystemExit(f"{folder} is of another version or model: {was}, now {now}")
        about.write_text(json.dumps(now))
        # Of those stored without what came, a change in any of the files may matter.
        self._rest = _files(_questions())
        path = folder / "results.jsonl"
        for line in path.read_text().splitlines() if path.exists() else ():
            row = json.loads(line)
            self.spent += row["cost"]
            what = by_id.get(row["id"])
            if what is None or "failed" in row or row["asked"] != self._mark(what):
                continue
            if "came" in row:
                row |= judged(what, what.load(row["came"]))
            self.rows[row["id"], row["n"]] = row | {"unseen": what.unseen}

    def _mark(self, what: Any) -> str:
        whole = what.asked if what.dump and what.load else ""
        return _hash(whole.encode()) if whole else self._rest

    def add(self, what: Any, row: Row) -> None:
        if "failed" not in row:
            self.rows[row["id"], row["n"]] = row
        if self._folder is not None:
            row = row | {"asked": self._mark(what)}
            with (self._folder / "results.jsonl").open("a") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")

    def close(self, rows: Sequence[Row], missing: int, stopped: str) -> None:
        """What was asked for this time, as it is judged now."""
        if self._folder is not None:
            now = {"rows": rows, "missing": missing, "stopped": stopped}
            self._lock.close()
            (self._folder / "now.json").write_text(json.dumps(now, ensure_ascii=False))


def locked(path: Path) -> io.TextIOWrapper:
    """Held as long as what this gives is. Two at once would ask, and pay for, the same twice."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = path.open("w")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(f"another one is running already: {path}") from None
    return file


def _app() -> Path:
    import app

    return Path(app.__path__[0])


def product() -> str:
    """Which version of the app is loaded, whatever it is called."""
    return _files(_app().rglob("*.py"))


def digest(parts: Iterable[bytes]) -> str:
    return _hash(b"\0".join(parts))


def _questions() -> list[Path]:
    """All of evals/ that the program running has loaded, but for what only keeps and counts."""
    here = Path(__file__).parent
    files = [getattr(m, "__file__", None) for m in list(sys.modules.values())]
    found = {Path(f).resolve() for f in files if f}
    return [f for f in found if f.is_relative_to(here) and f.name not in ("runs.py", "spend.py")]


def _files(paths: Iterable[Path]) -> str:
    some = sorted(paths, key=lambda path: (path.name, str(path)))
    return _hash(b"\0".join(path.name.encode() + b"\0" + path.read_bytes() for path in some))


def _hash(what: bytes) -> str:
    return hashlib.sha256(what).hexdigest()[:12]


def chance(won: int, lost: int) -> float:
    """How often two equals would differ by as much (McNemar, exact)."""
    of = won + lost
    if not of:
        return 1.0
    tail = sum(math.comb(of, k) for k in range(min(won, lost) + 1)) / 2**of
    return min(1.0, 2 * tail)


type Runs = Mapping[tuple[str, int], Row]


def by_run(rows: Iterable[Row]) -> dict[tuple[str, int], Row]:
    return {(row["id"], row["n"]): row for row in rows}


def differ(old: Runs, new: Runs, ids: Iterable[str], numbers: range) -> tuple[int, int]:
    """Runs that only the new one got right, and those only the old one did."""
    pairs = [
        (bool(old[id, n]["faults"]), bool(new[id, n]["faults"])) for id in ids for n in numbers
    ]
    return sum(a and not b for a, b in pairs), sum(b and not a for a, b in pairs)


def faulty(runs: Runs, id: str, numbers: range) -> int:
    return sum(bool(runs[id, n]["faults"]) for n in numbers)


def went_worse(old: Runs, new: Runs, ids: Iterable[str]) -> list[str]:
    first = range(FIRST)
    return [id for id in ids if faulty(new, id, first) > faulty(old, id, first)]


def suspects(old: Runs, new: Runs, ids: Iterable[str]) -> list[str]:
    again = range(FIRST, FIRST + AGAIN)
    return [id for id in ids if faulty(new, id, again) - faulty(old, id, again) >= WORSE_BY]


def report(old: Runs, new: Runs, aims: Sequence[str], grave: Sequence[str]) -> tuple[int, str]:
    """0: it may be merged. 1: it may not. 2: only when somebody has read the grave faults. Ids of
    unseen ones are told, but not what was said."""
    ids = sorted({id for id, _ in old} & {id for id, _ in new})
    others = [id for id in ids if id not in aims]
    lines, bad = [], []
    won, lost = differ(old, new, others, range(FIRST))
    runs, p = len(others) * FIRST, chance(won, lost)
    was, now = (sum(faulty(side, id, range(FIRST)) for id in others) for side in (old, new))
    lines.append(f"整体：{len(others)} 题各 {FIRST} 遍，错 {was} → {now}（共 {runs} 次），")
    lines[-1] += f"变好 {won} 次，变差 {lost} 次，碰巧的机会 {p:.0%}"
    if lost > won and p < ODD:
        bad.append("整体变差了")
    if worse := went_worse(old, new, others):
        again = range(FIRST, FIRST + AGAIN)
        won, lost = differ(old, new, worse, again)
        p = chance(won, lost)
        lines.append(f"变差的 {len(worse)} 题各再跑 {AGAIN} 遍：变好 {won} 次，变差 {lost} 次，")
        lines[-1] += f"碰巧的机会 {p:.0%}"
        if lost > won and p < ODD:
            bad.append("重跑的那些题合起来还是变差")
        odd, twice = suspects(old, new, worse), range(FIRST, FIRST + 2 * AGAIN)
        for id in worse:
            numbers = twice if id in odd else again
            before, after = faulty(old, id, numbers), faulty(new, id, numbers)
            sure = after - before >= SURELY
            lines.append(
                f"- {id}：{len(numbers)} 遍里错 {before} → {after}{'，确认变差' if sure else ''}"
            )
            if sure:
                bad.append(f"{id} 变差了")
    for unseen in (False, True):
        some = [id for id in aims if new[id, 0]["unseen"] == unseen]
        if not some:
            continue
        all_ = len(some) * AGAIN
        was, now = (all_ - sum(faulty(s, id, range(AGAIN)) for id in some) for s in (old, new))
        name = "没看过的" if unseen else "看过的"
        lines.append(
            f"要改好的，{name} {len(some)} 题各 {AGAIN} 遍：对 {was} → {now}（共 {all_} 次）"
        )
        for id in some:
            before, after = (AGAIN - faulty(s, id, range(AGAIN)) for s in (old, new))
            if after < GOOD * AGAIN:
                lines.append(f"- {id}：对 {before} → {after} 次")
            if before - after >= WORSE_BY:
                bad.append(f"{id} 本来要改好，反而变差了")
        if now < GOOD * all_:
            bad.append(f"要改好的{name}题不到 {GOOD:.0%}")
    kinds = [Counter(k for row in s.values() for k in _kinds(row)) for s in (old, new)]
    both = sorted(kinds[0] | kinds[1])
    if both:
        lines.append("错在哪：" + "，".join(f"{k} {kinds[0][k]} → {kinds[1][k]}" for k in both))
    # Both were asked the same number of times.
    count = [
        Counter((id, k) for (id, _), row in s.items() for k in _kinds(row)) for s in (old, new)
    ]
    more = sorted((i, k) for (i, k), n in count[1].items() if k in grave and n > count[0][i, k])
    if more:
        each = "，".join(f"{i} {k} {count[0][i, k]} → {count[1][i, k]}" for i, k in more)
        lines.append(f"严重的，比以前多，要逐条看：{each}")
    if broke := sorted({i for i, k in count[0] | count[1] if k == "failed"}):
        lines.append("有的是程序出错，不是答错，先弄清楚：" + "，".join(broke))
    usual = []
    for what, form, unit in (
        ("seconds", ",.1f", "秒"),
        ("in", ",.0f", "输入"),
        ("out", ",.0f", "输出"),
    ):
        a, b = (median(row[what] for row in side.values()) for side in (old, new))
        usual.append(f"{a:{form}} → {b:{form}} {unit}")
    lines.append(f"每次一般用（后两个是 token）：{'，'.join(usual)}")
    if bad:
        lines.append("不过关：" + "；".join(bad))
    else:
        lines.append("数字过关，但上面点名的要有人看过才算" if more or broke else "过关")
    return 1 if bad else 2 if more or broke else 0, "\n".join(lines)


def _kinds(row: Row) -> set[str]:
    return {fault.split(":")[0] for fault in row["faults"] if ":" in fault}


def _git(*asked: str) -> bytes:
    return subprocess.run(["git", "-C", ROOT, *asked], check=True, capture_output=True).stdout


def code(version: str) -> Path:
    """The app as it was committed there; what is not committed is not measured."""
    tree = _git("rev-parse", "--verify", f"{version}:backend/app").decode().strip()[:12]
    home = HOME / "code" / tree
    if not (home / "app").exists():
        packed = _git("archive", version, *(f"backend/{part}" for part in PARTS))
        with tarfile.open(fileobj=io.BytesIO(packed)) as files:
            files.extractall(home / "whole", filter="data")
        # The app last: when it is there, all is.
        for part in reversed(PARTS):
            (home / "whole/backend" / part).rename(home / part)
    return home


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", help="notes, reminders, outreach and so on: evals/<suite>.py")
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--aim", default="", help="what was to get better, as in some-day-*")
    parser.add_argument("--only", default="", help="only these besides")
    parser.add_argument("--week", type=float, default=None, help="stop at this share of the week")
    parser.add_argument("--dollars", type=float, help="for each version, all runs so far counted")
    options = parser.parse_args()
    lock = locked(HOME / "lock")  # Held until the end.
    homes = [code(options.old), code(options.new)]
    saves = [HOME / options.suite / home.name for home in homes]
    if saves[0] == saves[1]:
        saves[1] = saves[1].with_name(f"{saves[1].name}-again")

    def ask(side: int, only: str, repeat: int) -> tuple[Runs, int]:
        given = ["--only", only, "--repeat", str(repeat), "--save", str(saves[side]), "--quiet"]
        for name in ("week", "dollars"):
            if (value := getattr(options, name)) is not None:
                given += [f"--{name}", str(value)]
        what = only if len(only) < 60 else f"{only[:60]}…"
        print(f"\n{(options.old, options.new)[side]}，{repeat} 遍 {what}", flush=True)
        subprocess.run(
            [sys.executable, "-m", f"evals.{options.suite}", *given],
            check=True,
            cwd=ROOT / "backend",
            env=os.environ | {"EVALS_APP": str(homes[side])},
        )
        now = json.loads((saves[side] / "now.json").read_text())
        if now["stopped"]:
            raise SystemExit("stopped: start it again when there is more, and it goes on")
        return by_run(now["rows"]), now["missing"]

    def both(only: str, *steps: int) -> list[Runs]:
        """In turns: the provider is slower at one hour than at another."""
        came: list[tuple[Runs, int]] = [({}, 0), ({}, 0)]
        for turn, repeat in enumerate(steps):
            for side in (1, 0) if turn % 2 else (0, 1):
                came[side] = ask(side, only, repeat)
                if came[side][1]:  # The provider was away for a moment.
                    came[side] = ask(side, only, repeat)
                if came[side][1]:
                    raise SystemExit("some are not answered: start it again later, and it goes on")
        return [runs for runs, _ in came]

    if options.aim:
        listed = subprocess.run(
            [sys.executable, "-m", f"evals.{options.suite}", "--list"],
            check=True, capture_output=True, text=True, cwd=ROOT / "backend",
        ).stdout.split()  # fmt: skip
        if odd := [a for a in options.aim.split(",") if not any(named(id, a) for id in listed)]:
            raise SystemExit(f"no question is called {', '.join(odd)}")
    old, new = both(options.only, *range(1, FIRST + 1))
    aims: list[str] = []
    if options.aim:
        for runs, more in zip((old, new), both(options.aim, 6, AGAIN), strict=True):
            runs |= more
            aims = sorted({id for id, _ in more})
    if worse := went_worse(old, new, sorted({id for id, _ in old} - set(aims))):
        for runs, more in zip(
            (old, new), both(",".join(worse), FIRST + 5, FIRST + AGAIN), strict=True
        ):
            runs |= more
        if odd := suspects(old, new, worse):
            for runs, more in zip(
                (old, new), both(",".join(odd), FIRST + AGAIN + 5, FIRST + 2 * AGAIN), strict=True
            ):
                runs |= more
    code_, told = report(old, new, aims, GRAVE.get(options.suite, ()))
    now = datetime.now()
    title = f"{options.suite}：{options.old}（{homes[0].name}）→ {options.new}（{homes[1].name}）"
    print(f"\n{title}\n{told}")
    (HOME / "reports").mkdir(exist_ok=True)
    name = f"{now:%m%d-%H%M}-{options.suite}-{homes[0].name[:6]}-{homes[1].name[:6]}.md"
    aim = f"要改好的：{options.aim or '没有写'}\n\n"
    (HOME / "reports" / name).write_text(f"# {title}\n\n{aim}{told}\n")
    with (HOME / "lessons.md").open("a") as file:
        done = ("过关", "不过关", "数字过关，等人看")[code_]
        file.write(
            f"\n## {now:%Y-%m-%d} {title}\n\n{done}，见 reports/{name}\n- 学到（人来写）：\n"
        )
    lock.close()
    sys.exit(code_)


if __name__ == "__main__":
    main()
