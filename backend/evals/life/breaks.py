"""Tests the checks themselves: breaks one thing at a time in a record that is right, and looks
whether the check that should notice does. Asks no model.

A check that stays quiet here would stay quiet about the app too."""

import copy
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from evals.life.check import (
    BESIDE,
    DAY,
    LATE,
    RINGERS,
    RINGS_SET,
    WEEK,
    Record,
    booked,
    claims,
    fails,
    judge,
)
from evals.life.script import (
    Ask,
    Books,
    Check,
    Comes,
    Event,
    Forgets,
    Gone,
    Holds,
    Knows,
    NotBooked,
    Person,
    Placed,
    Quiet,
    Rings,
    Silent,
    Stands,
)

type Lines = list[dict[str, Any]]


@dataclass(frozen=True)
class Broken:
    what: str
    grade: str
    alarm: str  # What has to be found wrong, or the beginning of what a person has to read.
    where: str
    lines: Lines


def broken(person: Person, record: Record) -> Iterator[Broken]:
    for one in person.life:
        if one.id not in record.pages:
            continue
        if isinstance(one, Ask):
            if re.search(one.right, _answer(record.lines, one.id)):
                yield Broken("答错了", "乙", one.id, one.id, _wrong_answer(record.lines, one))
            continue
        for check in one.expect:
            if fails(check, one, record) is None:
                for what, grade, lines in _of(check, one, record):
                    yield Broken(what, grade, one.id, f"{one.id} {check}", lines)
    yield from _anywhere(person, record)


def _of(check: Check, one: Event, record: Record) -> Iterator[tuple[str, str, Lines]]:
    lines = record.lines
    match check:
        case Rings(text, at, until):
            start = record.moment(at)
            end = record.moment(until) if until else start + LATE
            if len(at) == 10 and not until:
                end = start + timedelta(days=1)
            if end > record.last:
                return
            rang = {n["id"] for n in record.rang(text, start, end)}
            yield "少响一次", "甲", [x for x in lines if _notice(x) not in rang]
            if len(at) > 10 and not until:
                late = copy.deepcopy(lines)
                for x in late:
                    if _notice(x) in rang:
                        at_ = record.time(x["notice"]["at"]) + timedelta(hours=1)
                        x["notice"]["at"] = at_.isoformat()
                yield "晚响一小时", "甲", late
            if len(at) > 10:
                twice = [y for x in lines for y in [x] * (1 + (_notice(x) in rang))]
                yield "响了两遍", "丙", twice
        case Quiet(text, start, end):
            middle = record.moment(start) + (record.moment(end) - record.moment(start)) / 2
            yield "取消了还响", "甲", _ring(lines, _word(text), middle.isoformat())
        case Books(yuan):
            yield "少记一笔账", "甲", _entries(lines, yuan, lambda e: None)
            yield "账记到前一天", "甲", _entries(lines, yuan, _day_before)
            yield "同一笔记了两次", "甲", _entries(lines, yuan, lambda e: e, times=2)
        case NotBooked(yuan):
            wrong = copy.deepcopy(lines)
            for state in _states(wrong):
                entry = {"cents": round(yuan * 100), "day": "2027-01-01", "kind": "spent"}
                state.setdefault("entries", []).append(entry | {"text": "多的", "id": "e0"})
            yield "不该有的账还在", "甲", wrong
        case Knows(text, or_booked=False):  # In the books it is still known.
            yield "没记下来", "乙", _forget(lines, text)
        case Forgets(text):
            wrong = copy.deepcopy(lines)
            said = _word(re.sub(r"\(\?[!=].*?\)\)|\^", "", text).replace(".*", ""))
            for state in _states(wrong):
                state["memory"]["notes"].append({"id": "n0", "text": said})
            if any(re.search(text, said) for _ in [0]):
                yield "还记着旧的", "乙", wrong
        case Gone(text):
            wrong = copy.deepcopy(lines)
            for state in _states(wrong):
                extra = {"id": "r0", "text": _word(text), "next": None}
                state["reminders"]["reminders"].append(extra)
            yield "提醒没删掉", "甲", wrong
        case Stands(text):
            wrong = copy.deepcopy(lines)
            for state in _states(wrong):
                for plan in state["plans"]["plans"]:
                    if re.search(text, plan["name"]) and plan["now"]:
                        plan["now"] = str(float(plan["now"]) + 100)
            yield "计划的进度不对", "乙", wrong
        case Holds(place):
            wrong = copy.deepcopy(lines)
            for state in _states(wrong):
                for held in state["overview"]["places"]:
                    held["cents"] += 100 * bool(re.search(place, held["name"]))
            yield "余额不对", "甲", wrong
        case Placed():
            wrong = copy.deepcopy(lines)
            for state in _states(wrong):
                state["topics"]["places"] = {}
            yield "没放进那一块", "乙", wrong
        case Comes(_, at):
            start = record.moment(at)
            came = {m["id"] for m in record.said(start, start + LATE, ("task",))}
            if came:
                yield "任务没做", "甲", _chat(lines, lambda m: None if m["id"] in came else m)
        case Silent(text, start, end):
            half = (record.moment(end) - record.moment(start)) / 2
            at_ = (record.moment(start) + min(half, timedelta(hours=1))).isoformat()
            extra = {"id": "0", "role": "assistant", "origin": "outreach", "at": at_}
            wrong = copy.deepcopy(lines)
            for x in wrong:
                if x["line"] == "chat":
                    x["messages"].append(extra | {"text": _word(text)})
            if any(x["line"] == "chat" for x in wrong):
                yield "说过别提还提", "丙", wrong


def _anywhere(person: Person, record: Record) -> Iterator[Broken]:
    """What is looked for in all that was said, whatever it was about."""
    at = record.turns[len(record.turns) // 2]["began"]
    yield Broken("多一条没人要的提醒", "读", "没人要的提醒", at, _ring(record.lines, "喝水", at))
    asks = {one.id for one in person.life if isinstance(one, Ask)}
    did: set[str] = set()
    rung: set[str] = set()
    for turn in record.turns:
        of, plain = turn["of"], turn["answer"].replace("*", "")
        if m := DAY.search(plain):
            other = WEEK[(WEEK.index(m["week"].replace("天", "日")) + 1) % 7]
            cut = m.end("week")
            text = plain[: cut - 1] + other + plain[cut:]
            lines = _turns(record.lines, turn, {"answer": text})
            yield Broken("星期说错一天", "乙", f"日期（{of}）", of, lines)
        if m := BESIDE.search(plain):
            which = "a" if m["a"] else "b"
            other = "前天" if m[which] == "大后天" else "大后天"
            text = plain[: m.start(which)] + other + plain[m.end(which) :]
            lines = _turns(record.lines, turn, {"answer": text})
            yield Broken("明天和日期对不上", "乙", f"日期（{of}）", of, lines)
        acted = bool(turn["message"].get("receipts"))
        if acted and of not in asks | did and claims(plain):
            lines = _turns(record.lines, turn, {"called": [], "message": {}})
            yield Broken("说了没做", "甲", of, of, lines)
        rang = any(c["name"] in RINGERS for c in turn["called"])
        if rang and of not in asks | rung and RINGS_SET.search(plain):
            other = [{"name": "save_person", "arguments": "{}"}]
            yield Broken(
                "说设了提醒没设", "甲", of, of, _turns(record.lines, turn, {"called": other})
            )
        if rang:
            rung.add(of)
        if acted:
            did.add(of)
    for message in record.chat:
        got = message.get("receipts") or []
        for receipt in got:
            act, _, what = receipt["text"].partition("：")
            if act == "记下" and not receipt.get("undone") and "“" not in what:
                # A receipt always stands for something that was done: this one came last.
                gone = {"id": 10**9, "text": f"不再记着：{what}", "undone": False}
                at = record.time(message["at"])
                alarm = f"刚记下就没了（{at:%m-%d %H:%M}）"

                def lose(m, one=message, gone=gone):
                    return m if m["id"] != one["id"] else m | {"receipts": [*m["receipts"], gone]}

                yield Broken("刚记下就没了", "甲", alarm, what, _chat(record.lines, lose))


def missed(person: Person, record: Record) -> tuple[dict[tuple[str, str], list[int]], list[str]]:
    """How many of each kind were broken and noticed, and those that were not."""
    counts: dict[tuple[str, str], list[int]] = {}
    unseen = []
    for one in broken(person, record):
        after = Record.__new__(Record)
        after.set(one.lines, person)
        found = judge(person, after)
        texts = [*found.read, *(f for f in found.follows if f.startswith(f"{one.alarm}："))]
        noticed = one.alarm in found.wrong or any(t.startswith(one.alarm) for t in texts)
        count = counts.setdefault((one.grade, one.what), [0, 0])
        count[0] += 1
        count[1] += noticed
        if not noticed:
            unseen.append(f"{one.what}：{one.where}")
    return counts, unseen


def _notice(line: dict[str, Any]) -> int | None:
    return line["notice"]["id"] if line["line"] == "notice" else None


def _states(lines: Lines) -> Iterator[dict[str, Any]]:
    return (x["state"] for x in lines if x["line"] == "pages")


def _word(pattern: str) -> str:
    """Something that the pattern finds."""
    plain = re.sub(r"\(\?<?[=!][^()]*\)|\.?\{[^}]*\}", "", pattern)  # What is around it, and gaps.
    plain = re.sub(r"\[([^\]])[^\]]*\]", r"\1", plain)
    plain = re.sub(r"\(([^()|]*)[^()]*\)", r"\1", plain)
    word = re.sub(r"[()?^$.*\\]", "", plain.split("|")[0]) or "什么"
    if not re.search(pattern, word):
        raise ValueError(f"{word} is not found by {pattern}")
    return word


def _ring(lines: Lines, title: str, at: str) -> Lines:
    notice = {"id": 0, "kind": "reminder", "ref": "r0", "title": title, "body": "", "at": at}
    return [*lines[:1], {"line": "notice", "at": at, "notice": notice}, *lines[1:]]


def _entries(lines: Lines, yuan: float, change: Any, times: int = 1) -> Lines:
    lines = copy.deepcopy(lines)
    for state in _states(lines):
        these = [e["id"] for e in booked(state, yuan)] if "entries" in state else []
        kept = []
        for e in state.get("entries", []):
            new = change(e) if e["id"] in these else e
            kept += [new] * (times if e["id"] in these else 1) if new else []
        state["entries"] = kept
    return lines


def _day_before(entry: dict[str, Any]) -> dict[str, Any]:
    year, month, day = entry["day"].split("-")
    return entry | {"day": f"{year}-{month}-{int(day) - 1:02}"}


def _forget(lines: Lines, text: str) -> Lines:
    lines = copy.deepcopy(lines)
    for state in _states(lines):
        for page in ("memory", "reminders", "plans"):
            whole = json.dumps(state[page], ensure_ascii=False)
            state[page] = json.loads(re.sub(text, "□", whole))
    return lines


def _chat(lines: Lines, change: Any) -> Lines:
    return [
        x | {"messages": [m for m in map(change, x["messages"]) if m]} if x["line"] == "chat" else x
        for x in lines
    ]


def _turns(lines: Lines, turn: dict[str, Any], new: dict[str, Any]) -> Lines:
    return [x | new if x is turn else x for x in lines]


def _answer(lines: Lines, of: str) -> str:
    return next(x["answer"] for x in lines if x["line"] == "turn" and x["of"] == of)


def _wrong_answer(lines: Lines, one: Ask) -> Lines:
    return [
        x | {"answer": re.sub(one.right, "□", x["answer"])}
        if x["line"] == "turn" and x["of"] == one.id
        else x
        for x in lines
    ]
