"""Making plans, noting how they go, and taking all of that back. Callers hold the user's lock."""

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.core.clock import now
from app.core.dates import short
from app.core.errors import NotDone
from app.core.text import one_line
from app.domains.plans.models import NAME, TEXT, UNIT, Mark, Plan, Step
from app.domains.plans.progress import MONEY, Standing, number, stand
from app.kernel.changes import Change, record
from app.kernel.gauges import Gauge, Gauges
from app.kernel.things import Thing

# By the domain they come from.
type Sources = Mapping[str, Gauges]
FIELDS = ("name", "until", "target", "unit", "down", "weekly", "follows", "start")
ENDED = {"done": "做到了", "dropped": "不做了"}


@dataclass(frozen=True)
class Look:
    plan: Plan
    steps: list[Step]
    marks: list[Mark]
    gauge: Gauge | None
    standing: Standing


def today_of(session: Session, user_id: UUID) -> date:
    return now().astimezone(ZoneInfo(session.get_one(User, user_id).timezone)).date()


def ref(plan: Plan) -> str:
    return f"g{plan.id}"


def step_ref(step: Step) -> str:
    return f"s{step.id}"


def _found(session: Session, table: type, letter: str, text: str) -> Any:
    digits = text.strip().lower().removeprefix(letter)
    known = digits.isdecimal() and len(digits) < 18
    return session.get(table, int(digits)) if known else None


def by_ref(session: Session, user_id: UUID, text: str, *, ended: bool = False) -> Plan:
    plan = _found(session, Plan, "g", text)
    if plan is None or plan.user_id != user_id or plan.ended_as == "undone":
        raise NotDone(f"没有编号是 {text} 的计划")
    if plan.ended_at and not ended:
        raise NotDone(f"“{plan.name}”已经结束了")
    return plan


def step_by_ref(session: Session, user_id: UUID, text: str) -> tuple[Plan, Step]:
    step = _found(session, Step, "s", text)
    if step is None or step.ended_at:
        raise NotDone(f"没有编号是 {text} 的步骤")
    return by_ref(session, user_id, ref(session.get_one(Plan, step.plan_id))), step


def mark_ref(mark: Mark) -> str:
    return f"m{mark.id}"


def mark_by_ref(session: Session, user_id: UUID, text: str) -> tuple[Plan, Mark]:
    mark = _found(session, Mark, "m", text)
    if mark is None or mark.ended_at:
        raise NotDone("这一条已经不在了")
    return by_ref(session, user_id, ref(session.get_one(Plan, mark.plan_id))), mark


def gauges_now(session: Session, user_id: UUID, sources: Sources) -> dict[str, Gauge]:
    """All numbers there are to follow, as they are stored: money:p3."""
    return {
        f"{domain}:{gauge.key}": gauge
        for domain, read in sources.items()
        for gauge in read(session, user_id)
    }


def look(
    session: Session, user_id: UUID, today: date, sources: Sources, only: Plan | None = None
) -> list[Look]:
    """The plans that go on, those with the nearest end first."""
    if only is None:
        found = select(Plan).where(Plan.user_id == user_id, Plan.ended_at.is_(None))
        plans = list(session.scalars(found.order_by(Plan.until.nulls_last(), Plan.id)))
    else:
        plans = [only]
    ids = [plan.id for plan in plans]
    steps, marks = defaultdict(list), defaultdict(list)
    for table, by_plan, order in ((Step, steps, Step.place), (Mark, marks, Mark.day)):
        rows = select(table).where(table.plan_id.in_(ids), table.ended_at.is_(None))
        for row in session.scalars(rows.order_by(order, table.id)):
            by_plan[row.plan_id].append(row)
    followed = any(plan.follows for plan in plans)
    gauges = gauges_now(session, user_id, sources) if followed else {}
    return [
        Look(
            plan,
            steps[plan.id],
            marks[plan.id],
            gauge := gauges.get(plan.follows),
            stand(plan, steps[plan.id], marks[plan.id], gauge, today),
        )
        for plan in plans
    ]


def things(session: Session, user_id: UUID) -> list[Thing]:
    rows = select(Plan).where(Plan.user_id == user_id, Plan.ended_at.is_(None))
    return [Thing(ref(plan), ref(plan), plan.name) for plan in session.scalars(rows)]


def ended(session: Session, user_id: UUID) -> list[Plan]:
    found = select(Plan).where(Plan.user_id == user_id, Plan.ended_as.in_(ENDED))
    return list(session.scalars(found.order_by(Plan.ended_at.desc())))


# --- what is planned ---


@dataclass(frozen=True)
class Wanted:
    """Fields of the plan, only those that are to be other than they are, None to empty one."""

    fields: Mapping[str, Any]
    # The number there is at the beginning, of a new plan.
    now: Decimal | None = None
    # All that are still to be done, in their order.
    steps: Sequence[str] | None = None
    # Those of a new plan that were done before it was made.
    done: Sequence[str] = ()
    # It is to become less, which only the number there is now would show.
    less: bool = False


@dataclass
class _Edit:
    """What the receipt says of a change, and what undoing it needs."""

    fields: dict[str, Any] = field(default_factory=dict)
    steps: dict[str, list[Any]] = field(default_factory=dict)
    words: list[str] = field(default_factory=list)

    @property
    def before(self) -> dict[str, Any]:
        return {"fields": self.fields, "steps": self.steps}


def save(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    today: date,
    sources: Sources,
    wanted: Wanted,
    plan: Plan | None = None,
) -> tuple[Plan, Change | None]:
    """A new plan, or another shape for one there is. No change when it is like that already."""
    new = plan is None
    if new:
        plan = Plan(user_id=user_id, name="")
    fields = dict(wanted.fields)
    if "name" in fields:
        fields["name"] = one_line(fields["name"], NAME)
    if not fields.get("name", plan.name):
        raise NotDone("要给计划起个名字")
    if fields.get("unit"):
        fields["unit"] = one_line(fields["unit"], UNIT)
    if new:
        _like_no_other(session, user_id, fields["name"])
    if (until := fields.get("until")) and until != plan.until and until < today:
        raise NotDone(f"{until} 已经过了")
    _measure(session, user_id, plan, fields, wanted, sources)

    edit = _Edit()
    for key in FIELDS:
        if key in fields and fields[key] != getattr(plan, key):
            edit.fields[key] = _stored(getattr(plan, key))
            if not new:
                edit.words += _changed(plan, key, fields[key], today)
            setattr(plan, key, fields[key])
    if new:
        session.add(plan)
        session.flush()
        edit.fields = {"ended_as": "undone"}
        if wanted.now is not None and not plan.follows:
            session.add(Mark(plan_id=plan.id, day=today, value=wanted.now, sets=True))
        for place, text in enumerate(filter(None, (one_line(text, TEXT) for text in wanted.done))):
            session.add(Step(plan_id=plan.id, text=text, place=place, done_on=today))
    if wanted.steps is not None:
        _rewrite(session, plan, wanted.steps, edit)
    if new:
        text = f"定了计划：{plan.name}{_described(plan, wanted, today)}"
    elif edit.fields or edit.steps:
        text = f"计划“{plan.name}”：{'，'.join(edit.words) or '换了单位'}"
    else:
        return plan, None
    session.flush()
    return plan, _receipt(session, plan, turn_id, text, edit.before)


def _like_no_other(session: Session, user_id: UUID, name: str) -> None:
    same = session.scalar(
        select(Plan).where(Plan.user_id == user_id, Plan.name == name, Plan.ended_at.is_(None))
    )
    if same:
        raise NotDone(f"已经有这个计划了，是 {ref(same)}。要改它就写 id")


def _measure(
    session: Session,
    user_id: UUID,
    plan: Plan,
    fields: dict[str, Any],
    wanted: Wanted,
    sources: Sources,
) -> None:
    """Whether what it is measured by fits together. Fills in what follows from the rest."""
    after = {key: fields.get(key, getattr(plan, key)) for key in FIELDS}
    first, new = wanted.now, plan.id is None
    counted = not new and _has_marks(session, plan)
    steps = wanted.steps or wanted.done or (not new and _steps(session, plan))
    if after["target"] is not None and after["weekly"]:
        raise NotDone("一个计划要么到一个数，要么每周几次。另一样另起一个计划")
    if steps and (after["target"] is not None or after["weekly"]):
        if wanted.steps or wanted.done:
            raise NotDone("到一个数的、每周几次的计划没有步骤，不要写 steps")
        raise NotDone(f"“{plan.name}”是分步骤做的，不能又有数。先结束它，再定一个新的")
    fields["unit"] = unit = after["unit"] if after["target"] is not None else None
    if counted and _way(plan) != (bool(after["weekly"]), unit):
        raise NotDone(
            f"已经{'按' + plan.unit if plan.unit else ''}记过进展了，不能换一种算法、换单位。"
            "先结束它，再定一个新的"
        )
    if after["target"] is None:
        if first is not None or fields.get("follows"):
            raise NotDone("要写 target：到多少算做到")
        fields["down"] = fields["follows"] = fields["start"] = None
        return
    if follows := fields.get("follows"):
        gauges = gauges_now(session, user_id, sources)
        key = next((key for key in gauges if key.partition(":")[2] == follows.lower()), None)
        if key is None:
            raise NotDone(f"没有编号是 {follows} 的余额")
        gauge = gauges[key]
        if unit not in (None, gauge.unit):
            raise NotDone(f"{gauge.name}的单位是{gauge.unit}")
        if first not in (None, gauge.value):
            raise NotDone(f"{gauge.name}记着的是 {number(gauge.value)}，不对就用 save_balances 改")
        _alone(session, plan, user_id, key)
        fields["follows"], fields["unit"] = key, gauge.unit
        if plan.follows != key:
            fields["start"], fields["down"] = gauge.value, gauge.down
        return
    if after["follows"] and unit != plan.unit:
        raise NotDone(f"它跟着的余额是按{plan.unit}记的，不能换单位")
    if "follows" in fields and plan.follows:
        fields["start"] = None
    if not unit:
        raise NotDone("要写 unit，如 元、公斤、本")
    if plan.target is None:
        fields["down"] = _down(after["target"], unit, first, wanted.less)


def _down(target: Decimal, unit: str, first: Decimal | None, less: bool) -> bool | None:
    if target == 0:
        return True
    if first is not None:
        return first > target  # Nobody plans what is reached already.
    if less:
        return True
    # Of money one saves; of anything else the first number says it.
    return False if unit == MONEY else None


def _way(plan: Plan) -> tuple[bool, str | None]:
    """How it is counted. What was noted in one way means nothing in another."""
    return bool(plan.weekly), plan.unit


def _has_marks(session: Session, plan: Plan) -> bool:
    mark = select(Mark.id).where(Mark.plan_id == plan.id, Mark.ended_at.is_(None)).limit(1)
    return session.scalar(mark) is not None


def _alone(session: Session, plan: Plan, user_id: UUID, follows: str | None) -> None:
    """Two plans on the same money would both be reached by it."""
    other = select(Plan).where(
        Plan.user_id == user_id, Plan.follows == follows, Plan.ended_at.is_(None)
    )
    if follows and (found := session.scalar(other)) and found is not plan:
        raise NotDone(f"这一处已经算在“{found.name}”里了，一处钱只能给一个计划")


def _steps(session: Session, plan: Plan) -> list[Step]:
    there = select(Step).where(Step.plan_id == plan.id, Step.ended_at.is_(None))
    return list(session.scalars(there.order_by(Step.place, Step.id)))


def _rewrite(session: Session, plan: Plan, texts: Sequence[str], edit: _Edit) -> None:
    """The steps that are not done yet become these. Done ones stay where they are."""
    old = _steps(session, plan)
    done = [step for step in old if step.done_on]
    ahead = {step.text: step for step in old if not step.done_on}
    # They are read as "s11 科目二", and sometimes written that way too.
    words = (one_line(re.sub(r"^s\d+\s+", "", text), TEXT) for text in texts)
    names = list(dict.fromkeys(filter(None, words)))
    names = [name for name in names if name not in {step.text for step in done}]
    if names == [step.text for step in old if not step.done_on]:
        return
    place = max((step.place for step in done), default=-1) + 1
    added = []
    for at, name in enumerate(names, place):
        if step := ahead.pop(name, None):
            edit.steps[str(step.id)] = [step.place, True]
            step.place = at
        else:
            added.append(Step(plan_id=plan.id, text=name, place=at))
    session.add_all(added)
    session.flush()
    edit.steps |= {str(step.id): [step.place, False] for step in added}
    for step in ahead.values():
        edit.steps[str(step.id)] = [step.place, True]
        step.ended_at = now()
    if added:
        edit.words.append(f"加了{'、'.join(step.text for step in added)}")
    if ahead:
        edit.words.append(f"去掉了{'、'.join(ahead)}")
    if not (added or ahead):
        edit.words.append("换了步骤的顺序")


def _changed(plan: Plan, key: str, new: Any, today: date) -> list[str]:
    match key:
        case "name":
            return [f"改叫“{new}”"]
        case "until":
            return [f"期限改到{short(new, today)}" if new else "没有期限了"]
        case "target" if new is not None:
            was = f"{number(plan.target)} → " if plan.target is not None else ""
            return [f"目标 {was}{number(new)}"]
        case "weekly" if new:
            return [f"每周 {new} 次"]
        case "target" | "weekly":
            return ["不再算数"]
        case "follows":
            return ["跟着余额走" if new else "不再跟着余额走"]
    return []


def _described(plan: Plan, wanted: Wanted, today: date) -> str:
    parts = [
        plan.weekly and f"每周 {plan.weekly} 次",
        plan.target is not None and f"目标 {number(plan.target)} {plan.unit}",
        wanted.now is not None and f"现在 {number(wanted.now)} {plan.unit}",
        (wanted.steps or wanted.done) and f"{len(wanted.done) + len(wanted.steps or ())} 步",
        wanted.done and f"做完了 {len(wanted.done)} 步",
        plan.until and f"到{short(plan.until, today)}",
    ]
    return f"（{'，'.join(filter(None, parts))}）" if any(parts) else ""


def end(session: Session, turn_id: UUID | None, plan: Plan, how: str, standing: Standing) -> Change:
    before = {"ended_as": None}
    plan.ended_at, plan.ended_as = now(), how
    text = f"计划“{plan.name}”{ENDED[how]}"
    if standing.figure and not plan.weekly:
        text += f"（{standing.figure}）"
    return _receipt(session, plan, turn_id, text, {"fields": before, "steps": {}})


def reopen(session: Session, turn_id: UUID | None, plan: Plan) -> Change:
    if plan.ended_at is None:
        raise NotDone("它还在进行")
    _alone(session, plan, plan.user_id, plan.follows)
    ended = {"ended_as": plan.ended_as, "ended_at": plan.ended_at.isoformat()}
    before = {"fields": ended, "steps": {}}
    plan.ended_at = plan.ended_as = None
    return _receipt(session, plan, turn_id, f"计划“{plan.name}”重新开始", before)


def _receipt(
    session: Session, plan: Plan, turn_id: UUID | None, text: str, before: dict[str, Any]
) -> Change:
    subject = f"plan:{plan.id}"
    return record(session, plan.user_id, turn_id, "plans.saved", subject, text, before)


def _stored(value: Any) -> Any:
    return value if value is None or isinstance(value, int) else str(value)


def _restored(key: str, value: Any) -> Any:
    if value is None:
        return None
    if key in ("target", "start"):
        return Decimal(value)
    return date.fromisoformat(value) if key == "until" else value


def undo_saved(session: Session, change: Change) -> None:
    plan = session.get(Plan, _id(change))
    if plan is None:
        raise NotDone("这个计划已经不在了")
    fields = dict(change.before["fields"])
    way = bool(fields.get("weekly", plan.weekly)), fields.get("unit", plan.unit)
    if way != _way(plan) and _has_marks(session, plan):
        raise NotDone("改了以后又记过进展，先撤销那些")
    at = fields.pop("ended_at", None)
    if "ended_as" in fields:
        how = fields.pop("ended_as")
        if how is None:
            _alone(session, plan, plan.user_id, plan.follows)
        plan.ended_as = how
        plan.ended_at = how and (datetime.fromisoformat(at) if at else now())
    if "follows" in fields:
        _alone(session, plan, plan.user_id, fields["follows"])
    for key, value in fields.items():
        setattr(plan, key, _restored(key, value))
    for id, (place, there) in change.before["steps"].items():
        step = session.get_one(Step, int(id))
        step.place, step.ended_at = place, None if there else now()


def _id(change: Change) -> int:
    return int(change.subject.partition(":")[2])


# --- how it goes ---


def mark(
    session: Session,
    turn_id: UUID | None,
    today: date,
    seen: Look,
    *,
    sets: Decimal | None = None,
    add: Decimal | None = None,
    day: date | None = None,
    text: str | None = None,
) -> Change | None:
    """The number there is now, or so much more; of a weekly plan, that it was done that day. No
    change when that is known."""
    plan, latest = seen.plan, seen.marks[-1] if seen.marks else None
    if day and day > today:
        raise NotDone(f"{day} 还没到")
    if plan.follows:
        if seen.gauge is None:
            raise NotDone("它跟着的那处余额不再记了。先用 save_plan 换一处，或者 clear 写 follows")
        raise NotDone(f"“{plan.name}”跟着{seen.gauge.name}走，用 save_balances 改那里的数")
    text = one_line(text, TEXT) or None
    if plan.weekly:
        if sets is not None or add is not None:
            raise NotDone(f"“{plan.name}”只记哪天做了，不记数")
        day = day or today
        if any(one.day == day for one in seen.marks):
            raise NotDone(f"{short(day, today)}已经记过了，一天算一次")
        new = Mark(plan_id=plan.id, day=day, value=Decimal(1), sets=False, text=text)
        words = f"{plan.name}：{short(day, today)}做了"
    elif plan.target is None:
        raise NotDone(f"“{plan.name}”没有要到的数，也不是每周几次，没有可记的")
    elif (sets is None) == (add is None):
        raise NotDone("写现在一共多少，或者又加了多少，写一个")
    else:
        was = seen.standing.now
        if add is not None and (was or 0) + add < 0:
            raise NotDone(
                "减得比原来还多，先问现在是多少" if was else "还不知道原来是多少，先问现在是多少"
            )
        # Who has travelled west since may be a day behind what they said there.
        day = day or (max(today, latest.day) if latest else today)
        if sets is not None and latest and (sets, day) == (was, latest.day):
            return None
        new = Mark(plan_id=plan.id, day=day, value=sets if add is None else add, sets=add is None)
        new.text = text
        words = _said(plan, new, was, latest, today)
    session.add(new)
    session.flush()
    return _marked(session, plan, turn_id, new, words + (f"（{text}）" if text else ""), False)


def _said(plan: Plan, new: Mark, was: Decimal | None, latest: Mark | None, today: date) -> str:
    unit = plan.unit
    if latest and new.day < latest.day:
        # It may not be the present number that changes.
        what = number(new.value) if new.sets else f"{number(new.value)}（加上的）"
        return f"{plan.name}：{short(new.day, today)}是 {what} {unit}"
    if new.sets:
        before = f"{number(was)} → " if was not in (None, new.value) else ""
        return f"{plan.name}：{before}{number(new.value)} {unit}"
    verb = "加" if new.value >= 0 else "减"
    total = number((was or Decimal(0)) + new.value)
    return f"{plan.name}：{verb} {number(abs(new.value))}，现在 {total} {unit}"


def unmark(session: Session, plan: Plan, mark: Mark, today: date) -> Change:
    mark.ended_at = now()
    what = "" if plan.weekly else f" {number(mark.value)} {plan.unit}"
    text = f"{plan.name}：去掉了{short(mark.day, today)}记的{what}"
    return _marked(session, plan, None, mark, text, True)


def _marked(
    session: Session, plan: Plan, turn_id: UUID | None, mark: Mark, text: str, there: bool
) -> Change:
    # How it goes is not news of the user: they would be read again after every run.
    before = {"there": there, "way": list(_way(plan))}
    subject = f"mark:{mark.id}"
    return record(session, plan.user_id, turn_id, "plans.marked", subject, text, before, news=False)


def undo_marked(session: Session, change: Change) -> None:
    mark = session.get(Mark, _id(change))
    if mark is None:
        raise NotDone("这个计划已经不在了")
    there = change.before["there"]
    if there and tuple(change.before["way"]) != _way(session.get_one(Plan, mark.plan_id)):
        raise NotDone("这个计划后来换了一种算法，这条放不回去了")
    mark.ended_at = None if there else now()


def tick(
    session: Session, turn_id: UUID | None, plan: Plan, step: Step, done_on: date | None
) -> Change | None:
    if (step.done_on is None) == (done_on is None):
        return None
    before = {"done_on": _stored(step.done_on)}
    step.done_on = done_on
    text = f"{plan.name}：{step.text}{'做完了' if done_on else '还没做完'}"
    subject = f"step:{step.id}"
    return record(session, plan.user_id, turn_id, "plans.step", subject, text, before, news=False)


def undo_tick(session: Session, change: Change) -> None:
    step = session.get(Step, _id(change))
    if step is None or step.ended_at:
        raise NotDone("这一步已经不在了")
    done_on = change.before["done_on"]
    step.done_on = done_on and date.fromisoformat(done_on)
