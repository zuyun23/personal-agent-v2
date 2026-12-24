"""A record written out as a talk, day by day, for whoever reads it: a person or a model."""

from collections.abc import Iterator
from dataclasses import dataclass, field

from evals.life.check import WEEK, Record
from evals.life.script import Person


@dataclass
class Day:
    name: str
    lines: list[str] = field(default_factory=list)
    said: list[str] = field(default_factory=list)  # By the assistant.

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def head(name: str, person: Person) -> str:
    return f"# {name}：{person.name}，{person.who}\n说话习惯：{person.style}\n"


def days(record: Record) -> Iterator[Day]:
    seen = [(turn["began"], n, turn) for n, turn in enumerate(record.turns)]
    seen += [(record.time(n["at"]).isoformat(), 0, {"told": n}) for n in record.notices]
    seen += [(record.time(m["at"]).isoformat(), 1, {"wrote": m}) for m in record.unasked]
    seen += [(act["at"], 0, act) for act in record.acts]
    day = Day("")
    for at, _, one in sorted(seen, key=lambda x: x[:2]):
        when = record.time(at)
        if (name := f"{when:%Y-%m-%d} 周{WEEK[when.weekday()]}") != day.name:
            if day.name:
                yield day
            day = Day(name)
        _add(day, f"{when:%H:%M}", one)
    if day.name:
        yield day


def _add(day: Day, hour: str, one: dict) -> None:
    if told := one.get("told"):
        if told["kind"] != "chat":
            day.lines.append(f"{hour} 〔手机通知〕{told['title']} {told['body']}".rstrip())
    elif wrote := one.get("wrote"):
        name = {"task": "到点的任务", "outreach": "主动找"}.get(wrote["origin"], "自己说")
        day.lines.append(f"{hour} 助手〔{name}〕：{wrote['text']}")
        day.said.append(wrote["text"])
    elif "act" in one:
        day.lines.append(f"{hour} 〔在手机上点〕{one['act']} {one['problem']}".rstrip())
    else:
        mark = "" if one["first"] else "（接话）"
        day.lines.append(f"{hour} 用户{mark}：{one['said']}\n      助手：{one['answer']}")
        day.said.append(one["answer"])
        for receipt in one["message"].get("receipts", []):
            day.lines.append(f"      〔回执〕{receipt['text']}")
