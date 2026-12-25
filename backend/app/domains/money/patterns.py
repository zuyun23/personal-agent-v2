"""Whether something said about the payments is borne out by them, and the figures to it.

The model says what it noticed, without a figure, and which of its questions shows it. The same
question is asked again here, now and whenever the book changed. It need not have the very same
answer: a bill that comes later fills in shops and hours of days long gone. It has to be enough
for that kind of thing still."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from math import comb
from statistics import median
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.domains.money.queries import (
    By,
    Payment,
    Sum,
    Where,
    add,
    compare,
    count,
    find,
    matching,
)
from app.domains.money.totals import yuan
from app.domains.money.words import likely

Kind = Literal["fixed", "habit", "change", "new"]
type Covered = Callable[[date, date], bool]

# A habit: on so many days, in so many weeks, and most of what it is a part of.
# It is not often when it is less than once in so many days, and a time of day has an end.
DAYS, WEEKS, SHARE = 4, 3, 0.6
SELDOM, LONG = 21, 8
MONTHS, ALIKE = 3, 0.2
# A change: so many times as much, out of enough to tell.
# And so unlikely, had nothing changed. Shops are many, and one of them always has a quiet month.
MORE, ENOUGH, CHANCE = 1.5, 4, 0.005
RECENT, BEFORE = timedelta(days=60), timedelta(days=30)
# How long after its last day it is still told.
LASTS: dict[Kind, timedelta] = {
    "fixed": timedelta(days=90),
    "habit": timedelta(days=90),
    "change": timedelta(days=60),
    "new": timedelta(days=60),
}
DAY = timedelta(days=1)
# fmt: off
SURNAMES = (
    "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆"
    "汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
)
# fmt: on


class Find(Where):
    pass


class Count(Where):
    by: By | None = Field(None, description="按什么分组；不写就只给合计")


class Compare(BaseModel):
    where: Where = Field(default_factory=Where, description="比什么。日期写在下面，不写在这里")
    before_first: date
    before_last: date
    after_first: date
    after_last: date

    @model_validator(mode="after")
    def _in_order(self) -> "Compare":
        if self.before_first > self.before_last or self.after_first > self.after_last:
            raise ValueError("开始的日子晚于结束的日子")
        return self

    @property
    def before(self) -> tuple[date, date]:
        return self.before_first, self.before_last

    @property
    def after(self) -> tuple[date, date]:
        return self.after_first, self.after_last


ASKED: dict[str, type[BaseModel]] = {"find": Find, "count": Count, "compare": Compare}


@dataclass(frozen=True)
class Book:
    """What can be asked: the payments, oldest first, and of which days all are there."""

    payments: Sequence[Payment]
    first: date
    today: date
    covered: Covered

    def dated(self, where: Where) -> Where:
        """With both days written down: asked again next month, it is about the same time."""
        return where.on(max(where.first or self.first, self.first), where.last or self.today)

    def answer(self, tool: str, asked: BaseModel) -> dict[str, object]:
        match asked:
            case Compare():
                return compare(self.payments, asked.where, asked.before, asked.after, self.covered)
            case Count():
                return count(self.payments, asked, asked.by)
            case Find():
                return find(self.payments, asked)
        raise ValueError(tool)


@dataclass(frozen=True)
class Shown:
    """The figures to a finding, in words, the payments behind it, and when it is too old."""

    figures: str
    payments: tuple[int, ...]
    until: date


def shown(kind: Kind, asked: BaseModel, book: Book) -> Shown | None:
    """None when the payments do not bear it out, or not any more."""
    if kind == "change":
        found = _change(asked, book) if isinstance(asked, Compare) else None
    elif isinstance(asked, Where):
        found = {"fixed": _fixed, "habit": _habit, "new": _new}[kind](book.dated(asked), book)
    else:
        found = None
    return found if found and found.until >= book.today else None


def _bought(payments: Sequence[Payment], where: Where) -> list[Payment]:
    return [p for p in matching(payments, where) if p.cents > 0]


def _ids(payments: Sequence[Payment]) -> tuple[int, ...]:
    return tuple(p.id for p in payments)


def _said(where: Where) -> str:
    return f"{_day(where.first)}到{_day(where.last)}"


def _day(day: date) -> str:
    return f"{day.month}月{day.day}日"


def _times(where: Where) -> str:
    """The condition that makes it a part of something, in words."""
    parts = []
    if where.weekdays:
        parts.append(
            "星期" + "、".join("一二三四五六日"[d - 1] for d in sorted(set(where.weekdays)))
        )
    if where.timed:
        parts.append(
            f"{where.from_hour or 0} 点到 {24 if where.to_hour is None else where.to_hour} 点"
        )
    if where.least is not None:
        parts.append(f"{where.least:g} 元以上")
    if where.most is not None:
        parts.append(f"{where.most:g} 元以下")
    return "、".join(parts)


def _habit(where: Where, book: Book) -> Shown | None:
    if not (where.words or where.category):
        return None  # That they pay for things is no habit.
    found = _bought(book.payments, where)
    days = {p.day for p in found}
    weeks = {day.isocalendar()[:2] for day in days}
    middle = where.first + (where.last - where.first) / 2
    halves = {day > middle for day in days}
    if len(days) < DAYS or len(weeks) < WEEKS or len(halves) < 2:
        return None
    if len(days) * SELDOM < (where.last - where.first).days or _hours(where) > LONG:
        return None
    figures = f"{_said(where)} {len(found)} 次"
    if where.narrowed:
        every = _bought(book.payments, where.wide())
        # Of those with an hour, when it is about the hour.
        every = [p for p in every if not where.timed or p.hour is not None]
        if len(found) < SHARE * len(every) or not _more_than_usual(where, found, every, book):
            return None
        figures = f"{_said(where)} {len(every)} 次里有 {len(found)} 次在{_times(where)}"
        if where.least is not None or where.most is not None:
            figures = figures.replace("次在", "次是", 1)
    figures += f"，平均每次 {yuan(round(sum(p.cents for p in found) / len(found)))} 元"
    return Shown(figures, _ids(found), max(days) + LASTS["habit"])


def _fixed(where: Where, book: Book) -> Shown | None:
    if not (where.words or where.category):
        return None
    return _alike(_bought(book.payments, where))


def _alike(found: Sequence[Payment]) -> Shown | None:
    found = [p for p in found if p.cents > 0]
    months = sorted({(p.day.year, p.day.month) for p in found})
    if len(months) < MONTHS or len(found) > 2 * len(months):
        return None
    if any(12 * (b[0] - a[0]) + b[1] - a[1] != 1 for a, b in zip(months, months[1:], strict=False)):
        return None
    usual = median(p.cents for p in found)
    if any(abs(p.cents - usual) > ALIKE * usual for p in found):
        return None
    figures = f"连着 {len(months)} 个月都有，每次约 {yuan(round(usual))} 元"
    return Shown(figures, _ids(found), found[-1].day + LASTS["fixed"])


def monthly(payments: Sequence[Payment], today: date) -> dict[str, Shown]:
    """Who gets about the same every month."""
    by_payee: dict[str, list[Payment]] = {}
    for payment in payments:
        by_payee.setdefault(payment.payee, []).append(payment)
    found = {payee: _alike(some) for payee, some in by_payee.items()}
    return {payee: one for payee, one in found.items() if one and one.until >= today}


def _new(where: Where, book: Book) -> Shown | None:
    """Never before, and more than once since."""
    if not where.words:
        return None
    found = _bought(book.payments, Where(words=where.words, category=where.category))
    if len({p.day for p in found}) < 2:
        return None
    began = found[0].day
    if began < book.today - RECENT or began - BEFORE < book.first:
        return None
    if not book.covered(began - BEFORE, began - DAY):
        return None
    figures = f"{_day(began)}以来 {len(found)} 次，共 {yuan(sum(p.cents for p in found))} 元"
    return Shown(figures, _ids(found), found[-1].day + LASTS["new"])


def _change(asked: Compare, book: Book) -> Shown | None:
    before, after = asked.before, asked.after
    if not before[0] <= before[1] < after[0] <= after[1]:
        return None
    if not (book.covered(*before) and book.covered(*after)):
        return None
    was, now = (matching(book.payments, asked.where.on(*days)) for days in (before, after))
    sums = add(was), add(now)
    long = [(b - a).days + 1 for a, b in (before, after)]
    if not _more_times(sums[0].times, sums[1].times, *long) and not _dearer(*sums):
        return None
    figures = "；".join(
        f"{_day(a)}到{_day(b)} {one.times} 次 {yuan(one.cents)} 元"
        for (a, b), one in zip((before, after), sums, strict=True)
    )
    return Shown(figures, _ids([*was, *now]), after[1] + LASTS["change"])


def _hours(where: Where) -> int:
    if not where.timed:
        return 0
    return ((24 if where.to_hour is None else where.to_hour) - (where.from_hour or 0)) % 24 or 24


def _more_than_usual(where: Where, found: Sequence, every: Sequence, book: Book) -> bool:
    """Whether it is so more than with all they pay for: most of everything is on weekdays."""
    alike = where.model_copy(update={"words": None, "category": None})
    all_ = _bought(book.payments, alike.wide())
    all_ = [p for p in all_ if not where.timed or p.hour is not None]
    if len(all_) == len(every):
        return True  # There is nothing else to go by.
    share = len(_bought(all_, alike)) / len(all_)
    return _chance(range(len(found), len(every) + 1), len(every), share) < CHANCE


def _chance(here: range, times: int, share: float) -> float:
    return sum(comb(times, n) * share**n * (1 - share) ** (times - n) for n in here)


def _more_times(was: int, now: int, days_was: int, days_now: int) -> bool:
    """Whether it is more often, or less, than chance makes it."""
    rates = was / days_was, now / days_now
    if max(was, now) < ENOUGH or max(rates) < MORE * min(rates):
        return False
    # Had nothing changed, each time would fall into one of the two as they are long.
    share, times = days_now / (days_was + days_now), was + now
    here = range(now, times + 1) if rates[1] > rates[0] else range(now + 1)
    return _chance(here, times, share) < CHANCE


def _dearer(was: Sum, now: Sum) -> bool:
    if min(was.times, now.times) < ENOUGH:
        return False
    each = was.cents / was.times, now.cents / now.times
    return max(each) >= MORE * max(min(each), 1)


def says_a_name(text: str, payments: Sequence[Payment]) -> bool:
    """Whether it names somebody who was paid and is probably a person: bills do not always tell
    a person from a shop."""
    return any(
        p.payee in text
        for p in payments
        if p.payee
        and 2 <= len(p.payee) <= 3
        and p.payee[0] in SURNAMES
        and not (p.category or likely(p.payee))
    )
