"""What the model gets to read for one turn."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.chat.prompt import system_prompt
from app.chat.store import Line, Work

# Messages read back from the chat, and the most text taken from them.
HISTORY = 60
HISTORY_CHARS = 24_000
# After a pause this long, talk from before it is background: its end only, and shortened.
PAUSE = timedelta(hours=4)
BEFORE_PAUSE, BEFORE_PAUSE_CHARS = 8, 500

WEEKDAYS = "一二三四五六日"


def messages(work: Work, abilities: Sequence[str]) -> list[dict[str, Any]]:
    zone = ZoneInfo(work.timezone)
    lines = [*recent(work.earlier, work.question.at), work.question]
    # When each was sent, on the user's side only: the model copies marks it finds on its own.
    marked = [
        {
            "role": line.role,
            "content": f"［{moment(line.at.astimezone(zone))}］\n{line.text}"
            if line.role == "user"
            else line.text,
        }
        for line in lines
    ]
    # The part that is the same every time comes first: the provider keeps it ready.
    return [{"role": "system", "content": system_prompt(work.user_name, abilities)}, *marked]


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
                line = Line(line.role, line.text[:BEFORE_PAUSE_CHARS] + "……", line.at)
        room -= len(line.text)
        if room < 0:
            break
        kept.append(line)
        later = line.at
    kept.reverse()
    # Not in the middle: an answer whose question is gone says nothing.
    while kept and kept[0].role == "assistant":
        kept.pop(0)
    return kept


def moment(at: datetime) -> str:
    return f"{at.year}年{at.month}月{at.day}日 星期{WEEKDAYS[at.weekday()]} {at:%H:%M}"
