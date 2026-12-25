"""Days that come back every year, by the solar or the lunar calendar (农历).

A lunar month has 29 or 30 days, so day 30 falls on the 29th in years whose month is short.
Leap months are not used: a lunar date names the regular month.
"""

import calendar
from dataclasses import dataclass
from datetime import date

from lunar_python import Lunar, Solar
from lunar_python.LunarMonth import LunarMonth

MONTHS = "正二三四五六七八九十冬腊"
TENS = "初十廿三"
DIGITS = " 一二三四五六七八九十"
WEEKDAYS = "一二三四五六日"


@dataclass(frozen=True)
class Yearly:
    """A day that comes back, as it was told: in the lunar calendar when `lunar`."""

    month: int
    day: int
    lunar: bool = False
    # The year it first was, if known.
    year: int | None = None

    @property
    def exists(self) -> bool:
        if not 1 <= self.month <= 12 or self.day < 1:
            return False
        return self.day <= (30 if self.lunar else calendar.monthrange(2024, self.month)[1])

    def on_or_after(self, start: date) -> date:
        """The next time. 29 February is the 28th in other years."""
        if self.lunar:
            first = Solar.fromYmd(start.year, start.month, start.day).getLunar().getYear() - 1
            found = (lunar_date(year, self.month, self.day) for year in range(first, first + 4))
        else:
            found = (
                date(year, self.month, min(self.day, calendar.monthrange(year, self.month)[1]))
                for year in (start.year, start.year + 1)
            )
        return next(when for when in found if when >= start)

    def __str__(self) -> str:
        """6月3日, 1990年6月3日 or 农历八月十五."""
        before = f"{self.year}年" if self.year else ""
        if not self.lunar:
            return f"{before}{self.month}月{self.day}日"
        if self.day in (10, 20, 30):
            text = {10: "初十", 20: "二十", 30: "三十"}[self.day]
        else:
            text = TENS[self.day // 10] + DIGITS[self.day % 10]
        return f"{before}农历{MONTHS[self.month - 1]}月{text}"


def lunar_date(year: int, month: int, day: int) -> date:
    days = LunarMonth.fromYm(year, month).getDayCount()
    solar = Lunar.fromYmd(year, month, min(day, days)).getSolar()
    return date(solar.getYear(), solar.getMonth(), solar.getDay())


def solar_term(name: str, year: int) -> date:
    """清明, 冬至 and so on: they move by a day from year to year."""
    # The table goes from one winter to the next, and the second 冬至 has a name of its own.
    name = "DONG_ZHI" if name == "冬至" else name
    found = Solar.fromYmd(year, 3, 1).getLunar().getJieQiTable()[name]
    return date(found.getYear(), found.getMonth(), found.getDay())


def away(when: date, today: date) -> str:
    """今天, 明天 or 9天后, with the weekday: the model is bad at counting days."""
    days = (when - today).days
    near = {0: "今天", 1: "明天", 2: "后天"}.get(days, f"{days}天后")
    return f"{near}，星期{WEEKDAYS[when.weekday()]}"


def short(day: date, today: date) -> str:
    """12月9日, or 2025年12月9日 when that is not this year."""
    return ("" if day.year == today.year else f"{day.year}年") + f"{day.month}月{day.day}日"


def written(day: date) -> str:
    return f"{day.year}年{day.month}月{day.day}日"
