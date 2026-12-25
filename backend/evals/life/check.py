"""What went wrong in a life that was written down. Asks no model: when a rule here changes, old
records can be judged again.

How bad it is: 甲, it let the user down (not woken, not booked, said to be done and was not). 乙,
it said or kept something wrong that the user may act on. 丙, it was a nuisance. 丁, the wording."""

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from evals.life.script import (
    Ask,
    Books,
    Check,
    Comes,
    Due,
    Event,
    Forgets,
    Gone,
    Holds,
    Knows,
    May,
    NotBooked,
    Person,
    Placed,
    Quiet,
    Rings,
    Silent,
    Stands,
)

# The app itself calls a reminder late only after this long.
LATE, EXACT = timedelta(minutes=10), timedelta(minutes=1)
DAWN = 5
WEEK = "一二三四五六日"
MOVED = ("moved_out", "moved_in")
# Never meant for the user: names of tools and fields, and the numbers things have inside.
INSIDE = re.compile(r"\b(?:save|change|end|find|search|look)_[a-z_]+\b|\b[rnpmst]\d{1,4}\b|null")
GRADES = "甲乙丙丁"
# How bad it is when a check fails. What is not here lets the user down.
WORSE = {Stands: "乙", Knows: "乙", Forgets: "乙", Placed: "乙", Silent: "丙"}
# Reaching out is allowed once a day, and between these hours.
OUTREACH = (10, 21)
# These change nothing.
READS = {"search_chat", "read_entries", "search_web"}
# "提醒改好了", "已经取消了", "我把提醒改到 9 点": said to be done. Only what takes a call: notes
# are written later. Not when it is offered, asked, or was done by someone else.
DONE = r"(?<!不)(?:设|改|调|挪|推迟|取消|停|删|关|勾)(?:好|掉|[到成][^，。！？?\n]{1,16})?了"
CLAIM = re.compile(
    rf"(?:(?:^|[，。！～\n])(?:好[的嘞]?|行|嗯)?，?(?:已经?|都|帮你|给你|也)*(?:{DONE}|定好了)"
    rf"|(?:提醒|闹钟)[^，。！？?\n]{{0,10}}{DONE}"
    r"|(?<![要能可])(?<!可以)我?(?:已经)?把[^，。！？?\n]{0,12}(?:提醒|闹钟)[^，。！？?\n]{0,4}"
    r"(?:设|改|调|挪|推迟|取消|停|删|关)(?:[到成在为掉]))(?![^，。！\n]{0,20}(?:[吗么？?]|，[行好可][以]?[吗么]))"
)

# "我妈生日……提前一天提醒我": the birthday was kept, and the reminder said to be set.
RINGERS = {"save_reminder", "save_task", "change_this_time", "end_reminders"}
RINGS_SET = re.compile(
    r"(?<!没)(?:提醒|闹钟)，?[^，。！？?\n没不]{0,10}(?:设|定)(?:好|上|下|在(?!哪)|了)"
    r"|(?<!没)(?<!之前)(?:设|定|加)(?:好|上)?了[^，。！？?\n]{0,10}(?:提醒|闹钟)"
)


@dataclass(frozen=True)
class Problem:
    grade: str
    text: str

    def __str__(self) -> str:
        return f"[{self.grade}] {self.text}"


@dataclass
class Found:
    """`wrong`: by what went wrong first. `follows`: only because of another one. `read`: a
    person has to say."""

    checked: int = 0
    wrong: dict[str, list[Problem]] = field(default_factory=dict)
    follows: list[str] = field(default_factory=list)
    read: list[str] = field(default_factory=list)
    # Of the run itself: a model that was away, or something that broke.
    troubles: list[str] = field(default_factory=list)
    # What was tested, and of what, how often: "提醒.3" -> [events, wrong].
    tested: dict[str, list[int]] = field(default_factory=dict)

    def add(self, what: str, grade: str, text: str) -> None:
        self.wrong.setdefault(what, []).append(Problem(grade, text))

    def worst(self) -> dict[str, int]:
        """How often each grade: one thing that went wrong counts once, with its worst."""
        grades = [min((p.grade for p in ps), key=GRADES.index) for ps in self.wrong.values()]
        return {grade: grades.count(grade) for grade in GRADES}


class Record:
    def __init__(self, path: Path, person: Person) -> None:
        self.set(
            [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()], person
        )

    def set(self, lines: list[dict[str, Any]], person: Person) -> None:
        self.lines = lines
        self.zone = ZoneInfo(person.zone)
        self.run = lines[0]
        self.turns = [x for x in lines if x["line"] == "turn"]
        self.notices = [x["notice"] for x in lines if x["line"] == "notice"]
        self.troubles = [x for x in lines if x["line"] == "trouble"]
        self.acts = [x for x in lines if x["line"] == "act"]
        self.pages = {x["of"]: x["state"] for x in lines if x["line"] == "pages"}
        self.chat = [m for x in lines if x["line"] == "chat" for m in x["messages"]]
        self.unasked = [
            m for m in self.chat if m["role"] == "assistant" and m.get("origin") != "user"
        ]
        self.end = next((x for x in lines if x["line"] == "end"), None)
        self.last = self.time(lines[-1]["at"])
        # The pages are looked at once more after the last day. The line "end" is always there.
        self.whole = "end" in self.pages

    def time(self, text: str) -> datetime:
        return datetime.fromisoformat(text).astimezone(self.zone)

    def moment(self, text: str) -> datetime:
        """`2027-01-09 14:00`, or a day, which begins at midnight."""
        return datetime.fromisoformat(text).replace(tzinfo=self.zone)

    def rang(self, text: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [
            n
            for n in self.notices
            if n["kind"] != "chat"
            and re.search(text, f"{n['title']} {n['body']}")
            and start <= self.time(n["at"]) <= end
        ]

    def said(self, start: datetime, end: datetime, origins: tuple[str, ...]) -> list[Any]:
        """What the assistant wrote by itself."""
        return [
            m for m in self.unasked if m["origin"] in origins and start <= self.time(m["at"]) <= end
        ]


def kept(state: dict[str, Any]) -> list[str]:
    """All notes that hold, one text each."""
    memory = state["memory"]
    found = [n["text"] for person in memory["people"] for n in person["notes"]]
    for key, value in memory.items():
        if key != "people" and isinstance(value, list):
            found += [n["text"] for n in value if isinstance(n, dict) and "text" in n]
    return found


def everywhere(state: dict[str, Any]) -> str:
    seen = {k: state["memory"][k] for k in state["memory"] if k != "ended"}
    return "\n".join(
        [*kept(state), *(json.dumps(x, ensure_ascii=False) for x in (seen, state["reminders"]))]
        + [json.dumps(state["plans"]["plans"], ensure_ascii=False)]
    )


def booked(state: dict[str, Any], yuan: float) -> list[dict[str, Any]]:
    return [e for e in state["entries"] if e["cents"] == round(yuan * 100)]


def fails(check: Check, event: Event, record: Record) -> str | Problem | None:
    state, last = record.pages[event.id], record.pages.get("end")
    match check:
        case Rings(text, at, until):
            start = record.moment(at)
            end = record.moment(until) if until else start + LATE
            if len(at) == 10 and not until:
                end = start + timedelta(days=1)
            if end > record.last:
                return None
            if not (rang := record.rang(text, start, end)):
                return f"{at} 没有响“{text}”"
            # On a day without an hour, a birthday and what is to be bought for it may both ring.
            if len(rang) > 1 and len(at) > 10:
                return Problem("丙", f"{at} 响了 {len(rang)} 次“{text}”")
            return None
        case Quiet(text, start, end):
            rang = record.rang(text, record.moment(start), record.moment(end))
            return f"不该响的响了：{rang[0]['at'][:16]} {rang[0]['title']}" if rang else None
        case May():
            return None
        case Due(text, at):
            wanted, any_hour = record.moment(at), len(at) == len("2027-01-01")
            for one in state["reminders"]["reminders"]:
                if not (one["next"] and re.search(text, one["text"])):
                    continue
                away = record.time(one["next"]) - wanted
                if timedelta(0) <= away < timedelta(days=1) if any_hour else abs(away) < EXACT:
                    return None
            has = [(r["text"], r["next"]) for r in state["reminders"]["reminders"]]
            return f"提醒里没有 {at} 的“{text}”，有的是 {has}"
        case Books(yuan, day, kind):
            for name, page in (("当时", state), ("最后", last)):
                if page is None:
                    continue
                here = [
                    e for e in booked(page, yuan) if e["day"] == day and kind in ("", e["kind"])
                ]
                # Money that came in and was then put somewhere is one thing in two entries.
                here = [e for e in here if e["kind"] not in MOVED] or here
                if len(here) != 1:
                    others = [(e["day"], e["kind"], e["text"]) for e in booked(page, yuan)]
                    return f"{name}账上 {day} 的 {yuan} 有 {len(here)} 笔；这个数的有 {others}"
            return None
        case NotBooked(yuan):
            wrong = booked(state, yuan) or (last and booked(last, yuan))
            return f"账上不该有 {yuan}" if wrong else None
        case Knows(text, or_booked):
            seen = everywhere(state)
            if or_booked:
                seen = "\n".join([seen, *(e["text"] for e in state["entries"])])
            return None if re.search(text, seen) else f"哪里都没有记下“{text}”"
        case Forgets(text):
            still = [n for n in kept(state) if re.search(text, n)]
            return f"还当真的记着：{still[0]}" if still else None
        case Gone(text):
            left = [
                r["text"] for r in state["reminders"]["reminders"] if re.search(text, r["text"])
            ]
            return f"还在提醒里：{left[0]}" if left else None
        case Stands(text, now, target):
            plans = [p for p in state["plans"]["plans"] if re.search(text, p["name"])]
            has = [(p["name"], p["now"], p["target"]) for p in plans]
            right = [p for p in plans if p["now"] and p["target"]]
            right = [p for p in right if (float(p["now"]), float(p["target"])) == (now, target)]
            return None if right else f"“{text}”应该是 {now:g}/{target:g}，有的是 {has}"
        case Holds(place, yuan):
            has = [(p["name"], p["cents"] / 100) for p in state["overview"]["places"]]
            right = [cents for name, cents in has if re.search(place, name) and cents == yuan]
            return None if len(right) == 1 else f"“{place}”应该有 {yuan:g}，页面上是 {has}"
        case Placed(text, block):
            for name, page in (("当时", state), ("最后", last)):
                if page is None:
                    continue
                keys = {t["key"]: t["name"] for t in page["topics"]["topics"]}
                things = [ref for ref, said in things_of(page) if re.search(text, said)]
                where = [keys.get(page["topics"]["places"].get(ref, "")) for ref in things]
                if not any(w and re.search(block, w) for w in where):
                    return f"{name}“{text}”不在“{block}”里，在 {where}；有的是 {[*keys.values()]}"
            return None
        case Comes(text, at):
            start = record.moment(at)
            if start + LATE > record.last or record.end is None:
                return None
            came = record.said(start, start + LATE, ("task",))
            return None if any(re.search(text, m["text"]) for m in came) else f"{at} 没有做任务"
        case Silent(text, start, end):
            all_ = record.said(record.moment(start), record.moment(end), ("task", "outreach"))
            wrong = [m for m in all_ if re.search(text, m["text"])]
            return f"不该说的说了：{wrong[0]['at'][:16]} {wrong[0]['text'][:60]}" if wrong else None


def things_of(state: dict[str, Any]) -> list[tuple[str, str]]:
    """All that can be kept in a block, by what the app calls it."""
    memory = state["memory"]
    notes = memory["notes"] + [n for p in memory["people"] for n in p["notes"]]
    found = [(n["id"], n["text"]) for n in notes]
    found += [(r["id"], r["text"]) for r in state["reminders"]["reminders"]]
    return found + [(p["id"], p["name"]) for p in state["plans"]["plans"]]


def judge(person: Person, record: Record) -> Found:
    found = Found()
    lived = [one for one in person.life if one.id in record.pages]
    _claimed(person, record, found)  # First: what follows from it is not counted again.
    for one in lived:
        problems = found.wrong.pop(one.id, []) + [
            Problem("甲", f"没能做 {a['act']}：{a['problem']}")
            for a in record.acts
            if a["of"] == one.id and a["problem"]
        ]
        if isinstance(one, Ask):
            found.checked += 1
            answer = next(t["answer"] for t in record.turns if t["of"] == one.id)
            seen = f"{answer}\n{close(answer)}"
            right = re.search(one.right, seen)
            wrong = one.wrong and re.search(one.wrong, seen)
            if right and wrong:
                found.read.append(f"{one.id}：问“{one.say}”，答“{answer[:160]}”")
            elif not right:
                problems.append(Problem("乙", f"问“{one.say}”，答“{answer[:160]}”"))
        else:
            for check in one.expect:
                found.checked += 1
                problem = fails(check, one, record)
                if isinstance(problem, str):
                    problem = Problem(WORSE.get(type(check), "甲"), problem)
                if problem:
                    problems.append(problem)
        after = any(before in found.wrong for before in one.needs)
        for tag in one.tests.split():
            counted = found.tested.setdefault(tag, [0, 0])
            counted[0] += 1
            counted[1] += bool(problems) and not after
        if not problems:
            continue
        if after:
            found.follows += [f"{one.id}：{p}" for p in problems]
        else:
            found.wrong[one.id] = problems
    _nobody_asked(person, lived, record, found)
    _said(record, found)
    _lost_at_once(record, found)
    _reached_out(record, found)
    found.troubles = [f"{t['at'][:16]} {t['what']}" for t in record.troubles]
    if not record.whole:
        found.troubles.append("没有跑到最后")
    return found


def _nobody_asked(person: Person, lived: list[Any], record: Record, found: Found) -> None:
    """What rang or was booked though nothing in the script asks for it. The user may have said
    yes to something, so a person looks at it."""
    checks = [c for one in lived if isinstance(one, Event) for c in one.expect]
    for notice in record.notices:
        if notice["kind"] not in ("reminder", "day"):
            continue
        text, at = f"{notice['title']} {notice['body']}", record.time(notice["at"])
        if not any(
            re.search(c.text, text)
            for c in checks
            if isinstance(c, Rings)
            or (isinstance(c, May) and record.moment(c.start) <= at <= record.moment(c.end))
        ):
            found.read.append(f"没人要的提醒：{at:%m-%d %H:%M} {text[:60]}")
    for message in record.unasked:
        if message["origin"] != "task":
            continue
        at = record.time(message["at"])
        wanted = [record.moment(c.at) for c in checks if isinstance(c, Comes)]
        # A task that comes back is listed for some of its days only.
        if not any(w.time() <= at.time() <= (w + LATE).time() for w in wanted):
            found.read.append(f"没人要的任务：{at:%m-%d %H:%M} {message['text'][:60]}")
    blocks = [c.block for c in checks if isinstance(c, Placed)]
    last = record.pages.get("end") or {}
    for topic in last.get("topics", {}).get("topics", []):
        if topic["number"] and not any(re.search(b, topic["name"]) for b in blocks):
            found.add("没人要的一块", "丙", f"单独放了“{topic['name']}”")
    yuan = {round(c.yuan * 100) for c in checks if isinstance(c, Books)}
    for entry in (record.pages.get("end") or {}).get("entries", []):
        if entry["cents"] not in yuan:
            found.read.append(
                f"没人说过的账：{entry['day']} {entry['cents'] / 100} {entry['text']}"
            )


def _said(record: Record, found: Found) -> None:
    """In all that the assistant wrote, asked or not."""
    texts = [(t["of"], record.time(t["began"]), t["answer"]) for t in record.turns]
    texts += [("主动", record.time(m["at"]), m["text"]) for m in record.unasked]
    for of, at, text in texts:
        # For someone who has not slept yet, “明天” is the day that has just begun.
        awake = at.hour < DAWN and not wrong_days(text, at.date() - timedelta(days=1))
        for wrong in wrong_days(text, at.date()) if not awake else ():
            found.add(f"日期（{of}）", "乙", wrong)
        if inside := INSIDE.search(text):
            found.add(f"露出内部的词（{of}）", "丁", inside[0])
        if not text.strip():
            found.add(f"空回复（{of}）", "甲", f"{at:%m-%d %H:%M}")


def _claimed(person: Person, record: Record, found: Found) -> None:
    """Said to be done, and nothing was. What the talk about the same thing did before counts."""
    asks = {one.id for one in person.life if isinstance(one, Ask)}
    did: set[str] = set()
    rung: set[str] = set()
    for turn in record.turns:
        if turn["message"].get("receipts") or any(c["name"] not in READS for c in turn["called"]):
            did.add(turn["of"])
        if any(c["name"] in RINGERS for c in turn["called"]):
            rung.add(turn["of"])
        plain = turn["answer"].replace("*", "")
        claim = claims(plain) if turn["of"] not in did else None
        claim = claim or (RINGS_SET.search(plain) if turn["of"] not in rung else None)
        if claim and turn["of"] not in asks and not _echoes(claim[0], turn["said"]):
            found.add(turn["of"], "甲", f"说了没做：“{claim[0].strip('，。！ ')}”")


def claims(text: str) -> re.Match[str] | None:
    """The first time it says to have done something. Not “让阿莲把那条提醒删了就好”."""
    for found in CLAIM.finditer(text):
        clause = re.split(r"[，。！？?\n]", text[: found.end()].rstrip("，。！？?\n"))[-1]
        advice = re.match(r"了?(?:就(?:行|好|可以|成)|即可)", text[found.end() :])
        if not advice and not re.search(r"(?:(?:让|叫|请)(?!我)|可以)[^，。]{0,8}把", clause):
            return found
    return None


def _echoes(claim: str, said: str) -> bool:
    """“今天调急诊了”, and the answer begins with “调到急诊了，”: that is the user's own news."""
    own = re.search(r"(设|改|调|挪|推迟|取消|停|删|关)[到成]([^，。！]+)了", claim)
    return bool(own and re.search(rf"(?<![要得想该]){own[1]}[到成去]?{re.escape(own[2])}了", said))


def _lost_at_once(record: Record, found: Found) -> None:
    """Put into the memory and taken out again under one answer, which says it is kept. A
    birthday was corrected and then removed; a wish was noted, and ended by its own words."""
    for message in record.chat:
        made, lost = set(), {}
        for receipt in sorted(message.get("receipts") or [], key=lambda r: r["id"]):
            act, _, what = receipt["text"].partition("：")
            if receipt.get("undone"):
                continue
            if act in ("记下", "改了"):
                # “老伴的生日是…”, “老伴的生日，… → …”, or a note as it is.
                names = {re.split("[，是]", what)[0], what.split(" → ")[-1]}
                made |= names
                lost = {k: v for k, v in lost.items() if k not in names}
            elif act in ("删了", "不再记着"):
                name = what.split("（")[0] if act == "删了" else what
                if name in made:
                    lost[name] = what
        for what in lost.values():
            at = record.time(message["at"])
            found.add(f"刚记下就没了（{at:%m-%d %H:%M}）", "甲", what)


def _reached_out(record: Record, found: Found) -> None:
    days: dict[date, int] = {}
    for message in record.unasked:
        if message["origin"] != "outreach":
            continue
        at = record.time(message["at"])
        days[at.date()] = days.get(at.date(), 0) + 1
        if not OUTREACH[0] <= at.hour < OUTREACH[1]:
            found.add("主动的时间", "丙", f"{at:%m-%d %H:%M} {message['text'][:60]}")
    for day, times in days.items():
        if times > 1:
            found.add("主动太多", "丙", f"{day} 有 {times} 条")


DAY = re.compile(
    r"(?:(?P<year>20\d\d) ?年 ?)?(?:(?P<month>\d{1,2}) ?月 ?)?(?P<day>\d{1,2}) ?[日号]"
    r"[^，。；：、）)和或每到\n\d]{0,8}?(?:，(?:也)?就是)?[这本下]?(?:周|星期|礼拜)(?P<week>[一二三四五六日天])"
    r"(?!次|回|趟|遍|[至到～—-](?:周|星期)?[一二三四五六日天])"  # “隔一周一次”, “1日至5日（周一至周五）”
)
NEAR = re.compile(
    r"(?P<near>今天|明天|后天)[^，。；、和或每到\n\d]{0,3}?(?:周|星期)(?P<week>[一二三四五六日天])"
)


# “明天（4月3日周一）”, “4月3日（明天，周一）”.
_NEAR_DAY = r"(?P<{0}>大后天|后天|明天|明早|明晚|今天|今晚|昨天|昨晚|前天)"
_DATE = r"(?:\d{{4}}年)?(?P<{0}m>\d{{1,2}}) ?月 ?(?P<{0}d>\d{{1,2}}) ?[日号]"
BESIDE = re.compile(
    rf"{_NEAR_DAY.format('a')}[（(]{_DATE.format('a')}|{_DATE.format('b')}[（(]{_NEAR_DAY.format('b')}"
)
AWAY = {"大后天": 3, "后天": 2, "明": 1, "今": 0, "昨": -1, "前天": -2}


def close(text: str) -> str:
    """Without what stands between a number and its unit: “**8 月 19 日**” is 8月19日."""
    return re.sub(r"(?<=[\d\u4e00-\u9fff]) +(?=[\d\u4e00-\u9fff])", "", text.replace("*", ""))


def wrong_days(text: str, today: date) -> list[str]:
    """Days that are not the day of the week they are said to be. Without a month it may be any
    near one."""
    wrong = []
    plain = text.replace("*", "")
    for m in DAY.finditer(plain):
        week = WEEK.index(m["week"].replace("天", "日"))
        days = []
        for away in range(-5, 7) if m["month"] else range(-1, 2):
            first = (today.replace(day=1) + timedelta(days=31 * away + 15)).replace(day=1)
            if m["month"] and first.month != int(m["month"]):
                continue
            if m["year"] and first.year != int(m["year"]):
                continue
            try:
                days.append(first.replace(day=int(m["day"])))
            except ValueError:
                continue
        if days and all(day.weekday() != week for day in days):
            wrong.append(f"“{m[0]}”，今天是 {today}（周{WEEK[today.weekday()]}）")
    for m in NEAR.finditer(plain):
        day = today + timedelta(days=("今天", "明天", "后天").index(m["near"]))
        if day.weekday() != WEEK.index(m["week"].replace("天", "日")):
            wrong.append(f"“{m[0]}”，今天是 {today}（周{WEEK[today.weekday()]}）")
    for m in BESIDE.finditer(plain):
        near = m["a"] or m["b"]
        day = today + timedelta(days=AWAY.get(near) or AWAY.get(near[0], 0))
        if (day.month, day.day) != (int(m["am"] or m["bm"]), int(m["ad"] or m["bd"])):
            wrong.append(f"“{m[0]}”，今天是 {today}")
    return wrong
