"""What the model gets to read for one turn."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.chat.pictures import named
from app.chat.prompt import system_prompt
from app.chat.store import Line, Work
from app.core import moving_days
from app.core.dates import WEEKDAYS

# Messages read back from the chat, and the most text taken from them.
HISTORY = 60
HISTORY_CHARS = 24_000
# After a pause this long, talk from before it is background: its end only, and shortened.
PAUSE = timedelta(hours=4)
BEFORE_PAUSE, BEFORE_PAUSE_CHARS = 8, 500


def messages(
    work: Work, abilities: Sequence[str], guides: Sequence[str] = (), known: str = ""
) -> list[dict[str, Any]]:
    zone = ZoneInfo(work.timezone)
    lines = [*recent(work.earlier, work.question.at), work.question]
    # When each was sent, on the user's side only: the model copies marks it finds on its own.
    marked = [_marked(line, zone) for line in lines]
    # The part that is the same every time comes first: the provider keeps it ready. What is
    # known goes next to the question, where it changes nothing before it and is heeded best.
    system = {"role": "system", "content": system_prompt(abilities, guides)}
    if work.already_done:
        done = "\n".join(f"- {text}" for text in work.already_done)
        known += f"\n\n这条消息已经做好了这些：\n{done}\n"
        known += "现在不能再做别的，只告诉对方做好了什么、什么没做。"
    today = work.question.at.astimezone(zone).date()
    # “提前两天喊我” comes after the day itself.
    asked = [line.text for line in lines if line.role != "assistant"][-2:]
    days = [calendar(today), moving_days.told("\n".join(asked), today)]
    known = "\n\n".join(filter(None, [*days, known]))
    return [system, *marked[:-1], {"role": "system", "content": known}, marked[-1]]


def calendar(today: date) -> str:
    """Three weeks, one line each: the model is bad at finding out which day 上周日 was."""
    monday = today - timedelta(days=today.weekday())
    lines = ["［日历］"]
    for name, first in (("上周", -7), ("这周", 0), ("下周", 7)):
        days = [monday + timedelta(days=first + n) for n in range(7)]
        said = (f"{WEEKDAYS[d.weekday()]} {d.month}月{d.day}日" for d in days)
        lines.append(f"{name}：{'，'.join(said)}")
    return "\n".join([*lines, f"今天是{today.year}年{today.month}月{today.day}日。"])


def _marked(line: Line, zone: ZoneInfo) -> dict[str, str]:
    if line.role == "assistant":
        return {"role": "assistant", "content": line.text}
    mark = moment(line.at.astimezone(zone))
    if line.role == "task":
        mark += "，系统按对方的设置发起，不是对方刚说的话"
    said = filter(None, (f"［{mark}］", line.text, *line.pictures))
    return {"role": "user", "content": "\n".join(said)}


def recent(earlier: Sequence[Line], at: datetime) -> list[Line]:
    """The end of the chat: all of it since the last long pause, as far as it fits, and a
    little of what was said before."""
    kept: list[Line] = []
    room, later, before_pause = HISTORY_CHARS, at, 0
    for line in reversed(earlier):
        if before_pause or later - line.at > PAUSE:
            before_pause += 1
            if before_pause > BEFORE_PAUSE:
                break
            if len(line.text) > BEFORE_PAUSE_CHARS:
                line = replace(line, text=line.text[:BEFORE_PAUSE_CHARS] + "……")
            line = replace(line, pictures=[named(words) for words in line.pictures])
        room -= len(line.text) + sum(map(len, line.pictures))
        if room < 0:
            break
        kept.append(line)
        later = line.at
    kept.reverse()
    # Not in the middle: an answer whose question is gone says nothing.
    while kept and kept[0].role == "assistant" and not kept[0].unasked:
        kept.pop(0)
    return kept


def moment(at: datetime) -> str:
    return f"{at.year}年{at.month}月{at.day}日 星期{WEEKDAYS[at.weekday()]} {at:%H:%M}"
