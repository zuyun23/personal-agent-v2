"""Lunar days someone speaks of, on our calendar. The model counts them wrong now and then, and
looked on the web for four pages each time."""

import re
from datetime import date

from app.core import dates
from app.core.dates import MONTHS, Yearly

NUMBERS = {word: n for n, word in enumerate("一二三四五六七八九十", 1)}
DAY = re.compile(
    r"(?<![\d一二三四五六七八九十闰])(?P<month>[正冬腊]|十[一二]?|[一二三四五六七八九])月"
    r"(?P<day>初[一二三四五六七八九十]|[二廿]?十?[一二三四五六七八九]|[二三]?十|廿)(?![日号个\d一二三四五六七八九十])"
)
NAMED = re.compile(
    r"(?:农历|阴历|旧历|老历)的?(?P<month>1[0-2]|[1-9])月(?P<day>[12]\d|30|[1-9])(?!\d)"
)
SURE = re.compile(r"农历|阴历|旧历|老历|[正冬腊]月|月(?:初[一二三四五六七八九十]|廿)")


def told(text: str, today: date) -> str:
    """The next time of each lunar day in it, or nothing. In words like “七月十五” it is only
    taken for one when something else in the text says that this is how the person counts."""
    if not SURE.search(text):
        return ""
    found = [Yearly(_month(m["month"]), _day(m["day"]), True) for m in DAY.finditer(text)]
    found += [Yearly(int(m["month"]), int(m["day"]), True) for m in NAMED.finditer(text)]
    lines = []
    for day in dict.fromkeys(found):
        if day.exists:
            when = day.on_or_after(today)
            lines.append(f"- {day}，下一次是{dates.written(when)}（{dates.away(when, today)}）")
    return "\n".join(["［这句话里的农历日子］", *lines]) if lines else ""


def _month(word: str) -> int:
    return MONTHS.index(word) + 1 if word in "正冬腊" else _number(word)


def _day(word: str) -> int:
    return _number(word.removeprefix("初").replace("廿", "二十"))


def _number(word: str) -> int:
    tens, ten, ones = word.rpartition("十")
    return (NUMBERS.get(tens, 1) * 10 if ten else 0) + NUMBERS.get(ones, 0)
