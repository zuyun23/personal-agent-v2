"""How a plan stands, in numbers and in words. The only place that says it: the page, the phone
and the assistant all show what comes from here.

It never says that somebody is behind. Who saves on the 10th would be behind on every 9th, and
who has not said anything may well have done it. What is left and the time for it say enough."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from app.core.dates import short
from app.domains.plans.models import Mark, Plan, Step
from app.kernel.gauges import Gauge

MONEY = "元"
MONTH = Decimal("30.4375")
# After so long a number may well be another one, and nothing is worked out from it.
OLD = timedelta(days=30)
# With less time than this, so much a month says nothing.
SOON = 60
WEEKDAYS = "一二三四五六日"


@dataclass(frozen=True)
class Standing:
    # 18,000 / 30,000 元
    figure: str = ""
    # The one thing that is most worth knowing: 每月约 4,000 元，到5月31日
    says: str = ""
    # How much of it is done, from 0 to 1. None when there is nothing to measure.
    share: float | None = None
    reached: bool = False
    now: Decimal | None = None
    # So much a month brings it there in time.
    monthly: Decimal | None = None
    # The days of this week on which it was done, from Monday.
    week: tuple[bool, ...] | None = None


def number(value: Decimal) -> str:
    """1,234.5"""
    return f"{value.normalize():,f}"


def counted(marks: Iterable[Mark]) -> tuple[Decimal | None, Decimal | None, date | None]:
    """The first number, the present one, and the day it is of."""
    first = present = day = None
    for mark in sorted(marks, key=lambda mark: (mark.day, mark.id)):
        present = mark.value if mark.sets else (present or 0) + mark.value
        # What is only added to began at nothing.
        first = (present if mark.sets else Decimal(0)) if first is None else first
        day = mark.day
    return first, present, day


def stand(
    plan: Plan, steps: Sequence[Step], marks: Sequence[Mark], gauge: Gauge | None, today: date
) -> Standing:
    if plan.weekly:
        return _weekly(plan, marks, today)
    if plan.target is not None:
        return _numbered(plan, marks, gauge, today)
    return _stepwise(plan, steps, today)


def _until(plan: Plan, today: date) -> str:
    return f"到{short(plan.until, today)}" if plan.until else ""


def _late(plan: Plan, today: date) -> str:
    """5月31日到期, when that day is over."""
    over = plan.until is not None and plan.until < today
    return f"{short(plan.until, today)}到期" if over else ""


def _stepwise(plan: Plan, steps: Sequence[Step], today: date) -> Standing:
    late, until = _late(plan, today), _until(plan, today)
    if not steps:
        return Standing(says=late or until)
    done = sum(step.done_on is not None for step in steps)
    ahead = next((f"下一步：{step.text}" for step in steps if step.done_on is None), "")
    says = "，".join(filter(None, (late, ahead, "" if late else until)))
    return Standing(
        figure=f"{done} / {len(steps)} 步",
        says=says if ahead else "每一步都做完了",
        share=done / len(steps),
        reached=not ahead,
    )


def _weekly(plan: Plan, marks: Sequence[Mark], today: date) -> Standing:
    days = {mark.day for mark in marks}
    monday = today - timedelta(days=today.weekday())
    week = tuple(monday + timedelta(days=n) in days for n in range(7))
    before = sum(monday - timedelta(days=7) <= day < monday for day in days)
    done, last = sum(week), max(days, default=None)
    if says := _late(plan, today):
        pass
    elif done >= plan.weekly:
        says = "这周够了"
    elif last and today - last > timedelta(days=14):
        says = f"上次是{short(last, today)}"
    else:
        says = "，".join(filter(None, (f"上周 {before} 次" if before else "", _until(plan, today))))
    return Standing(
        figure=f"这周 {done} / {plan.weekly} 次",
        says=says,
        share=min(1.0, done / plan.weekly),
        reached=done >= plan.weekly,
        week=week,
    )


def _numbered(plan: Plan, marks: Sequence[Mark], gauge: Gauge | None, today: date) -> Standing:
    start, now, day = counted(marks)
    if plan.follows:
        start, now, day = plan.start, gauge and gauge.value, gauge and gauge.day
    target, unit = plan.target, plan.unit
    if now is None:
        said = "跟着的那处不再记了" if plan.follows else "还没说现在是多少"
        return Standing(f"目标 {number(target)} {unit}", _late(plan, today) or said)

    # Nothing is reached by growing to 0.
    down = target == 0 or (target < start if plan.down is None else plan.down)
    left = now - target if down else target - now
    if not down:
        figure, share = f"{number(now)} / {number(target)} {unit}", now / target
    else:
        share = (start - now) / (start - target) if start > target else Decimal(left <= 0)
        figure = f"{number(now)} → {number(target)} {unit}"
        if target == 0:
            figure = f"{'还欠' if unit == MONEY else '还剩'} {number(now)} {unit}"
    monthly = None
    if left <= 0:
        more = f"，多 {number(-left)} {unit}" if left and not down else ""
        says = "还清了" if target == 0 and unit == MONEY else f"到了{more}"
    else:
        # What is said of a debt is all of it already.
        gap = "" if target == 0 else f"还差 {number(left)} {unit}"
        days = (plan.until - today).days if plan.until else None
        if late := _late(plan, today):
            says = "，".join(filter(None, (late, gap)))
        elif today - day > OLD:
            says = f"{short(day, today)}说的"
        elif days is not None and days >= SOON and (unit == MONEY or not down):
            monthly = _rounded(left / (days / MONTH))
            # A tenth of a book a month helps nobody, and neither does the last small rest.
            if unit != MONEY and monthly < 1 or left * 10 <= target:
                monthly = None
            says = f"每月约 {number(monthly)} {unit}" if monthly else gap
            says = "，".join(filter(None, (says, _until(plan, today))))
        else:
            time = _until(plan, today)
            if days is not None and days < SOON:
                time = f"还有 {days} 天" if days else "今天到期"
            says = "，".join(filter(None, (gap, time)))
    return Standing(figure, says, float(min(1, max(0, share))), left <= 0, now, monthly)


def _rounded(value: Decimal) -> Decimal:
    """Up, to two digits: nobody saves 3,562.17 a month."""
    digits = value.adjusted() - 1
    return value.quantize(Decimal(1).scaleb(digits), ROUND_CEILING).normalize()


def together(all_: Iterable[tuple[Plan, Standing]]) -> str:
    """What the plans with a day to save until take in a month, when there are several. To be
    held against what is left in a month, so it says when it is not all of them."""
    due = [
        one.monthly for plan, one in all_ if plan.unit == MONEY and plan.until and not one.reached
    ]
    need = list(filter(None, due))
    if len(need) < 2:
        return ""
    more = f"，另有 {len(due) - len(need)} 个没算在内" if len(due) > len(need) else ""
    return f"有期限的 {len(need)} 个，合起来每月约要存 {number(sum(need))} 元{more}"
