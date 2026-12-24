"""When something is due: once, or again and again, by the clock on the user's wall."""

import calendar
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from app.core.dates import WEEKDAYS
from app.core.errors import NotDone

Repeat = Literal["once", "daily", "weekly", "monthly", "yearly"]
type Range = tuple[date, date]  # Both days included.
UNITS = {"daily": "天", "weekly": "周", "monthly": "个月", "yearly": "年"}
# As far ahead as anyone looks for the next time.
FARTHEST = timedelta(days=366 * 11)


@dataclass(frozen=True)
class Schedule:
    first: date
    at: time
    repeat: Repeat = "once"
    every: int = 1  # Every second week is 2.
    weekdays: str = ""  # "135" is Monday, Wednesday and Friday. Weekly only.
    last: date | None = None
    # Days on which it is not wanted, both included: a week of holidays.
    off: tuple[Range, ...] = ()

    def checked(self) -> "Schedule":
        if self.repeat == "weekly" and not self.weekdays:
            return replace(self, weekdays=str(self.first.isoweekday()))
        if self.repeat == "yearly" and self.every > 10:
            raise NotDone("最长每 10 年一次")
        if self.repeat != "weekly" and self.weekdays:
            raise NotDone("只有每周重复才能写星期几")
        if self.last is not None and self.last < self.first:
            raise NotDone("最后一天早于第一天")
        return self

    def on(self, day: date) -> bool:
        if day < self.first or (self.last is not None and day > self.last):
            return False
        if any(start <= day <= end for start, end in self.off):
            return False
        first, every = self.first, self.every
        if self.repeat == "once":
            return day == first
        if self.repeat == "daily":
            return (day - first).days % every == 0
        if self.repeat == "weekly":
            weeks = (_monday(day) - _monday(first)).days // 7
            return str(day.isoweekday()) in self.weekdays and weeks % every == 0
        # The 31st is the last day of shorter months.
        in_month = day.day == min(first.day, calendar.monthrange(day.year, day.month)[1])
        months = (day.year - first.year) * 12 + day.month - first.month
        return in_month and months % (every if self.repeat == "monthly" else 12 * every) == 0

    def times(self, after: datetime, zone: ZoneInfo) -> Iterator[datetime]:
        """The times after a moment, soonest first."""
        day = max(after.astimezone(zone).date(), self.first)
        end = min(day + FARTHEST, self.last or date.max)
        while day <= end:
            if self.on(day) and (at := datetime.combine(day, self.at, zone)) > after:
                yield at
            day += timedelta(days=1)

    def next(self, after: datetime, zone: ZoneInfo) -> datetime | None:
        return next(self.times(after, zone), None)

    def __str__(self) -> str:
        """每天 08:00, 每两周的周三 19:00, 每月25日 09:00, 2026年12月24日 15:00."""
        at = f"{self.at:%H:%M}"
        if self.repeat == "once":
            return f"{_words(self.first)}（星期{WEEKDAYS[self.first.weekday()]}）{at}"
        each = (
            f"每{UNITS[self.repeat]}" if self.every == 1 else f"每{self.every}{UNITS[self.repeat]}"
        )
        each = {"每个月": "每月"}.get(each, each)
        if self.repeat == "weekly":
            days = "、".join(f"周{WEEKDAYS[int(d) - 1]}" for d in sorted(self.weekdays))
            whole = {"12345": "工作日", "67": "周末", "1234567": "每天"}
            known = whole.get("".join(sorted(self.weekdays))) if self.every == 1 else None
            words = known or f"{each}的{days}"
        elif self.repeat == "monthly":
            words = f"{each}{'的' if self.every > 1 else ''}{self.first.day}日"
        elif self.repeat == "yearly":
            words = f"{each}{'的' if self.every > 1 else ''}{self.first.month}月{self.first.day}日"
        else:
            words = each
        until = f"，到{_words(self.last)}为止" if self.last else ""
        off = f"（{'、'.join(span(*two) for two in self.off)}不用）" if self.off else ""
        return f"{words} {at}{until}{off}"


def span(first: date, last: date) -> str:
    """3月29日到4月4日."""
    words = [f"{day.month}月{day.day}日" for day in dict.fromkeys((first, last))]
    return "到".join(words)


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _words(day: date) -> str:
    return f"{day.year}年{day.month}月{day.day}日"


def moved(usual: datetime, later: bool, to: time) -> datetime:
    """This one time at another hour. “晚点，十一点” of something at 22:00 is 23:00, and of
    something at 23:30 “十二点半” is after midnight: the first such hour after the usual time, or
    the last one before it."""
    day = usual.date()
    hours = {to, to.replace(hour=(to.hour + 12) % 24)} if to.hour <= 12 else {to}
    times = [
        datetime.combine(day + timedelta(days=n), hour, usual.tzinfo)
        for n in (-1, 0, 1)
        for hour in hours
    ]
    if later:
        return min(at for at in times if at > usual)
    return max(at for at in times if at < usual)
