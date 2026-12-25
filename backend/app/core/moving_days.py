"""Days someone speaks of that fall on another date each year: lunar days, festivals, solar terms.
The model gets them wrong now and then (清明 on the 4th when it was the 5th), and looked on the web
for four pages each time. Beside the question it finds when each was, and when it will be."""

import re
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from functools import partial

from app.core.dates import MONTHS, WEEKDAYS, Yearly, lunar_date, solar_term, written

LUNAR, SOLAR = "农历|阴历|旧历|老历", "公历|阳历|新历|国历"
DAY = re.compile(
    r"(?<![\d一二三四五六七八九十闰])(?P<month>[正冬腊]|十[一二]?|[一二三四五六七八九]|1[0-2]|[1-9])月"
    r"(?P<day>初[一二三四五六七八九十]|[廿卅][一二三四五六七八九]?|[二三]?十[一二三四五六七八九]?"
    r"|[一二三四五六七八九]|[12]\d|30|[1-9])(?![\d一二三四五六七八九十个])(?P<solar>[日号])?"
)
KIND = re.compile(f"(?P<lunar>{LUNAR})|{SOLAR}")
YEAR = re.compile(r"(?P<year>20\d\d) ?年|(?P<word>大后年|后年|明年|来年|去年|前年)")
YEARS = {"大后年": 3, "后年": 2, "明年": 1, "来年": 1, "去年": -1, "前年": -2}
NUMBERS = {word: n for n, word in enumerate("一二三四五六七八九", 1)}
MOST = 6

type InYear = Callable[[int], date]


def _weekday(month: int, weekday: int, nth: int, year: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def _festival(month: int, day: int) -> InYear:
    return lambda year: lunar_date(year, month, day)


NAMED: dict[str, InYear] = {
    "春节|大年初一|年初一": _festival(1, 1),
    "元宵": _festival(1, 15),
    "端午": _festival(5, 5),
    "七夕": _festival(7, 7),
    "中元节": _festival(7, 15),
    "中秋": _festival(8, 15),
    "重阳": _festival(9, 9),
    "腊八": _festival(12, 8),
    "小年(?![轻纪青龄])": _festival(12, 23),
    "除夕|大年三十|年三十|年夜饭": lambda year: lunar_date(year, 1, 1) - timedelta(days=1),
    "母亲节": partial(_weekday, 5, 6, 2),
    "父亲节": partial(_weekday, 6, 6, 3),
    "感恩节": partial(_weekday, 11, 3, 4),
    **{
        name: partial(solar_term, name)
        for name in ("清明", "冬至", "夏至", "立春", "立夏", "立秋", "立冬", "春分", "秋分")
    },
}


def told(text: str, today: date) -> str:
    """When each of them was and will be, or in the year that was named. Nothing if there are
    none."""
    lines = dict.fromkeys(
        f"- {name}：{_when(on, year, today)}" for name, on, year in _found(text, today)
    )
    return "\n".join(["［这些日子是公历哪天］", *list(lines)[:MOST]]) if lines else ""


def _found(text: str, today: date) -> Iterator[tuple[str, InYear, int | None]]:
    text = re.sub(r"(?<=[\u4e00-\u9fff\d]) +(?=[\u4e00-\u9fff\d])", "", text)
    unsure = []
    sure = False
    for clause in re.split(r"[，。；！？,;!?\n]", text):
        year = _year(clause, today)
        for m in DAY.finditer(clause):
            kinds = list(KIND.finditer(clause, 0, m.start()))
            said = kinds[-1]["lunar"] is not None if kinds else None
            day = Yearly(_month(m["month"]), _day(m["day"]), True)
            if said is False or not day.exists or m["solar"] and not said:
                continue
            on = _festival(day.month, day.day)
            if said or m["month"] in "正冬腊" or m["day"][0] in "初廿卅":
                sure = True
                yield str(day), on, year
            elif not re.search(r"\d", m[0]):
                unsure.append((f"{m[0]}（如果说的是农历）", on, year))
        for name, on in NAMED.items():
            if m := re.search(name, clause):
                yield m[0] + ("（北方，南方晚一天）" if m[0] == "小年" else ""), on, year
    # “七月十五” is a lunar day only for those who count like that, which the rest may tell.
    if sure or re.search(LUNAR, text):
        yield from unsure


def _when(on: InYear, year: int | None, today: date) -> str:
    if year:
        return f"{year}年的是{_on(on(year), today)}"
    near = [on(today.year + n) for n in range(-2, 3)]
    before, after = max(d for d in near if d < today), min(d for d in near if d >= today)
    return f"上一次是{_on(before, today)}，下一次是{_on(after, today)}"


def _on(day: date, today: date) -> str:
    days = (day - today).days
    away = "今天" if not days else f"{abs(days)}天{'后' if days > 0 else '前'}"
    return f"{written(day)}（{away}，星期{WEEKDAYS[day.weekday()]}）"


def _year(clause: str, today: date) -> int | None:
    if m := YEAR.search(clause):
        return int(m["year"]) if m["year"] else today.year + YEARS[m["word"]]
    return None


def _month(word: str) -> int:
    return MONTHS.index(word) + 1 if word in "正冬腊" else _number(word)


def _day(word: str) -> int:
    word = word.removeprefix("初").replace("廿", "二十").replace("卅", "三十")
    return _number(word)


def _number(word: str) -> int:
    if word.isdecimal():
        return int(word)
    tens, ten, ones = word.rpartition("十")
    return (NUMBERS.get(tens, 1) * 10 if ten else 0) + NUMBERS.get(ones, 0)
