"""The months side by side, how the present one goes, and what is usual.

Whether everything of a month is in the book nobody can know. But it can be seen whether a month
lacks an app that the others have, or has only some days of one, because its bill was not imported
or the phone did not read it yet. Such a month is shown, and says what it lacks, but nothing is
compared with it."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from itertools import accumulate
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dates import short
from app.domains.money.models import APPS, CHINA, Bill, Entry, PaymentNotice
from app.domains.money.same import waiting
from app.domains.money.totals import Totals, add_up, between, month_of

# So many are shown, and out of so many before the present one comes what is usual.
SHOWN, USUAL = 12, 6
DAY = timedelta(days=1)
# So late a payment may still be the last one there was.
QUIET = timedelta(days=2)
FEW = timedelta(days=2)
# When no app says a word for so long, it is the phone that did not read. Not sooner: there are
# those who rarely pay with it.
SILENT = timedelta(days=30)
# With less income than this part of what was spent, it is a few cents of interest, and the rest
# was not told of.
PAID = 10

Days = tuple[date, date]


@dataclass(frozen=True)
class Month:
    first: date
    last: date
    totals: Totals
    # Spent less refunds, by day of the month.
    by_day: dict[int, int]
    entries: int
    # The app, and the first days of which it says nothing.
    lacks: tuple[str, Days] | None = None
    # The day on which the book begins, when nobody knows of the days before it.
    begins: date | None = None
    # Whether it can stand beside others that can.
    fair: bool = False

    @property
    def paid(self) -> bool:
        earned = self.totals.earned
        return earned > 0 and earned * PAID >= self.totals.net


@dataclass(frozen=True)
class Months:
    # The oldest first, the present one last. None at all when the book is empty.
    all: list[Month] = field(default_factory=list)
    # The present one, or the last one that has anything.
    looked_at: Month | None = None
    # What each app tells of it ends here, long before today.
    ends: list[tuple[str, date]] = field(default_factory=list)
    # Of these days all that can be known is known, so they can be compared.
    through: date | None = None

    @property
    def before(self) -> Month | None:
        """The month before the one that is looked at, when it can be compared with it."""
        at = self.all.index(self.looked_at) if self.looked_at else 0
        return self.all[at - 1] if at and self.all[at - 1].fair else None

    @property
    def usual(self) -> list[Month]:
        """Those that the averages are of: the same for all of them, or they would not add up.
        Months without any income say nothing of what is left."""
        fair = [month for month in self.all[:-1][-USUAL:] if month.fair]
        return [month for month in fair if month.paid] or fair


@dataclass(frozen=True)
class Usual:
    """Whole yuan, in cents."""

    months: list[date]
    spent: int
    # None when no income was ever told of.
    earned: int | None

    @property
    def left(self) -> int | None:
        return None if self.earned is None else self.earned - self.spent


def usual(months: Months) -> Usual | None:
    some = months.usual
    if not some:
        return None

    def mean(all_: Sequence[int]) -> int:
        return round(sum(all_) / len(all_) / 100) * 100

    earned = [month.totals.earned for month in some]
    return Usual(
        [month.first for month in some],
        mean([month.totals.net for month in some]),
        mean(earned) if some[0].paid else None,
    )


def known(session: Session, user_id: UUID) -> dict[str, list[Days]]:
    """Of which days each app told all it had, in order: in its bills, or read by the phone."""
    found = defaultdict(list)
    for bill in session.scalars(select(Bill).where(Bill.user_id == user_id)):
        # The day it was imported was not over.
        found[bill.app].append((bill.first, min(bill.last, _china(bill.created_at) - DAY)))
    day = func.date(func.timezone(CHINA.key, PaymentNotice.at))
    heard = session.execute(
        select(PaymentNotice.app, day)
        .where(PaymentNotice.user_id == user_id, PaymentNotice.bill_id.is_(None))
        .distinct()
    ).all()
    # The phone reads them all alike: while one is heard of, there was nothing from the others.
    read = _stretches(sorted({day for _, day in heard}))
    for app in {app for app, _ in heard}:
        found[app] += read
    in_order = {app: sorted(d for d in days if d[0] <= d[1]) for app, days in found.items()}
    return {app: days for app, days in in_order.items() if days}


def _stretches(days: Sequence[date]) -> list[Days]:
    """From when to when the phone read. The first day was not a whole one."""
    found: list[Days] = []
    for day in days:
        if found and day - found[-1][1] <= SILENT:
            found[-1] = found[-1][0], day
        else:
            found.append((day, day))
    return [(first + DAY, last) for first, last in found]


def _china(at) -> date:
    return at.astimezone(CHINA).date()


def gap(days: Sequence[Days], first: date, last: date) -> Days | None:
    """The first days from one to another that are not among these. One or two make no
    difference: bills are not that exact about where they end."""
    at = first
    for begins, ends in (*days, (last + DAY, last + DAY)):
        until = min(begins - DAY, last)
        if until - at >= FEW:
            return at, until
        at = max(at, ends + DAY)
    return None


class Cover:
    """Of which days all is told that can be."""

    def __init__(self, session: Session, user_id: UUID, today: date) -> None:
        self.present = month_of(today)
        first = Entry.user_id == user_id, Entry.ended_at.is_(None)
        self.beginning = session.scalar(select(func.min(Entry.day)).where(*first))
        self.apps = known(session, user_id)
        begins = self.present[0]
        for _ in range(USUAL):
            begins = (begins - DAY).replace(day=1)
        month = func.date_trunc("month", Entry.day)
        lately = select(month).where(*first, Entry.day >= begins, Entry.day < self.present[0])
        self._lately = sorted(found.date() for found in session.scalars(lately.distinct()))
        self._in_use = {app for app in self.apps if self._in_use_now(app)}

    def whole(self, app: str, first: date, last: date) -> bool:
        return gap(self.apps[app], first, last) is None

    def _some(self, app: str, first: date, last: date) -> bool:
        return any(min(e, last) - max(b, first) >= FEW for b, e in self.apps[app])

    def _in_use_now(self, app: str) -> bool:
        """Two of the last months have all of it, or one has and it still tells something."""
        have = [first for first in self._lately if self.whole(app, *month_of(first))]
        if len(have) != 1:
            return len(have) > 1
        return any(self._some(app, *month_of(f)) for f in (self._lately[-1], self.present[0]))

    def of(self, first: date, last: date) -> list[str]:
        """The apps that these days should have all of: those in use, and those that tell of
        some of the days, for then it is not the whole that is known."""
        return [
            app
            for app in APPS
            if app in self._in_use or (app in self.apps and self._some(app, first, last))
        ]

    def lacks(self, first: date, last: date) -> tuple[str, Days] | None:
        """The app, and the first days it says nothing of."""
        gaps = ((app, gap(self.apps[app], first, last)) for app in self.of(first, last))
        return next(((app, days) for app, days in gaps if days), None)

    def begins_in(self, first: date, last: date) -> bool:
        """The time in which the user began has only its end, unless a bill has all of it."""
        if self.beginning is None:
            return True
        return self.beginning >= first and not any(self.whole(a, first, last) for a in self.apps)

    def covered(self, first: date, last: date) -> bool:
        """Whether these days can stand beside others."""
        return self.lacks(first, last) is None and not self.begins_in(first, last)


def look(session: Session, user_id: UUID, today: date) -> Months:
    """All of it from the same entries, once read."""
    cover = Cover(session, user_id, today)
    present = cover.present
    firsts = [present[0]]
    while len(firsts) < SHOWN:
        firsts.append((firsts[-1] - DAY).replace(day=1))
    rows = between(session, user_id, firsts[-1], present[1])
    if not rows:
        return Months()
    waits = waiting(session, rows)
    by_month = defaultdict(list)
    for entry in rows:
        by_month[entry.day.replace(day=1)].append(entry)

    def month(first: date) -> Month:
        last, entries = month_of(first)[1], by_month.get(first, [])
        month = Month(first, last, add_up(entries, waits), _by_day(entries, waits), len(entries))
        if not entries or first == present[0]:
            return month
        if lacks := cover.lacks(first, last):
            return replace(month, lacks=lacks)
        if cover.begins_in(first, last):
            return replace(month, begins=cover.beginning)
        return replace(month, fair=True)

    all_ = [month(first) for first in sorted(firsts) if first >= min(by_month)]
    looked_at = next(one for one in reversed(all_) if one.entries)
    until = min(today - DAY, looked_at.last)
    here = cover.of(looked_at.first, looked_at.last)
    ends = {app: max(ends for _, ends in cover.apps[app]) for app in here}
    through = min([until, *ends.values()])
    if through < looked_at.first or any(
        not cover.whole(app, looked_at.first, through) for app in here
    ):
        through = None
    late = [(app, end) for app, end in ends.items() if end < today - DAY - QUIET]
    return Months(all_, looked_at, late, through)


def _by_day(entries: Sequence[Entry], waits) -> dict[int, int]:
    days = defaultdict(list)
    for entry in entries:
        days[entry.day.day].append(entry)
    return {day: add_up(some, waits).net for day, some in days.items()}


def reason(month: Month, mean: Usual | None, today: date) -> str | None:
    """Why it is not in the averages: 缺 6月1日到23日的支付宝账单"""
    if month.lacks:
        app, (first, last) = month.lacks
        days = f"{first.month}月{first.day}日" + (f"到{last.day}日" if last > first else "")
        if (first, last) == month_of(first):
            days = f"{first.month}月"
        return f"缺 {days}的{APPS[app]}账单"
    if month.begins:
        return f"{short(month.begins, today)}才开始记"
    if month.fair and not month.paid and mean and mean.earned is not None:
        return "收入还没说全"
    return None


@dataclass(frozen=True)
class Course:
    """How the spending of the month that is looked at grew, beside the month before."""

    # What was spent from the first to each day.
    line: list[int]
    before: list[int] | None
    # Up to which day both are known, and what was spent until then in the one and the other.
    compared: tuple[date, int, int] | None


def course(found: Months) -> Course:
    this, before, through = found.looked_at, found.before, found.through
    # A line that goes on flat would say that nothing was spent.
    line = _sums(this, max(max(this.by_day, default=1), through.day if through else 1))
    if before is None:
        return Course(line, None, None)
    other = _sums(before, before.last.day)
    if through is None:
        return Course(line, other, None)
    # All of a month stands beside all of another, however long they are.
    as_far = before.last.day if through == this.last else min(through.day, before.last.day)
    return Course(line, other, (through, line[through.day - 1], other[as_far - 1]))


def _sums(month: Month, last: int) -> list[int]:
    return list(accumulate(month.by_day.get(day, 0) for day in range(1, last + 1)))
