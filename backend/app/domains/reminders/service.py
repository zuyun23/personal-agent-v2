"""Keeping, changing and ending reminders and tasks, each with a receipt."""

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from itertools import takewhile
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.core import dates
from app.core.clock import now
from app.core.errors import NotDone
from app.domains.reminders import lunar
from app.domains.reminders.models import INSTRUCTION, TEXT, Reminder
from app.domains.reminders.schedule import FARTHEST, Range, Schedule, span
from app.kernel import notices
from app.kernel.changes import Change, record
from app.kernel.domain import Asking
from app.kernel.things import Thing

MOST, MOST_TASKS = 200, 10
# Told but not said to be done: it stays in view this long.
IN_VIEW = timedelta(days=3)
SHOWN = 40
NEAR, MOST_NEAR = timedelta(hours=2), 5


def zone_of(session: Session, user_id: UUID) -> ZoneInfo:
    return ZoneInfo(session.get_one(User, user_id).timezone)


def ref(reminder: Reminder) -> str:
    return f"r{reminder.id}"


def by_ref(session: Session, user_id: UUID, text: str) -> Reminder:
    number = text.strip().lower().removeprefix("r")
    known = number.isdecimal() and len(number) < 18
    reminder = session.get(Reminder, int(number)) if known else None
    if reminder is None or reminder.user_id != user_id or reminder.ended_at is not None:
        raise NotDone(f"没有编号是 {text} 的提醒或任务")
    return reminder


def current(session: Session, user_id: UUID) -> list[Reminder]:
    """What is still to come or to be done, soonest first; then what has no time."""
    rows = session.scalars(
        select(Reminder)
        .where(Reminder.user_id == user_id, Reminder.ended_at.is_(None))
        .order_by(Reminder.next_at.asc().nulls_last(), Reminder.id)
    )
    since = now() - IN_VIEW
    return [r for r in rows if r.next_at or r.first is None or (r.told_at and r.told_at > since)]


def near(session: Session, reminder: Reminder, zone: ZoneInfo) -> list[str]:
    """What else there is around the time of something that happens once. The assistant has it all
    in view and still overlooks that somebody cannot be in two places."""
    at = reminder.next_at
    if at is None or reminder.schedule.repeat != "once":
        return []
    begins, ends = at - NEAR, at + NEAR
    found = []
    for other in current(session, reminder.user_id):
        if other.id == reminder.id or other.instruction or not other.next_at:
            continue
        when = other.next_at
        if when < begins:
            when = other.schedule.next(begins, zone) or when
        if begins <= when <= ends:
            found.append(f"{when.astimezone(zone):%H:%M} {other.text}")
    return found[:MOST_NEAR]


def things(session: Session, user_id: UUID) -> list[Thing]:
    return [Thing(ref(r), ref(r), r.text) for r in current(session, user_id)]


def what(reminder: Reminder) -> str:
    return "定时任务" if reminder.instruction else "提醒" if reminder.first else "待办"


def describe(reminder: Reminder) -> str:
    when = reminder.schedule
    return f"{reminder.text}，{when}" if when else reminder.text


def save(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    text: str,
    when: Schedule | None,
    instruction: str | None = None,
    old: Reminder | None = None,
) -> tuple[Reminder, Change | None]:
    """A new one, or another version of `old`. No receipt when it is there already."""
    text = " ".join(text.split())[:TEXT]
    if not text:
        raise NotDone("没有写是什么事")
    if instruction is not None and not 0 < len(instruction) <= INSTRUCTION:
        raise NotDone("任务的要求要写清楚，不超过 1000 字")
    when = when.checked() if when else None
    if when and when.repeat != "once" and old is not None and old.schedule:
        when = replace(when, off=old.schedule.off)  # Another hour is no reason to ring then.
    if when and when.first > now().date() + FARTHEST:
        raise NotDone("日子太远了")
    if old is not None and old.next_at and old.schedule == when:
        next_at = old.next_at  # It may be due this very moment; other words do not put it off.
    else:
        next_at = when.next(now(), zone_of(session, user_id)) if when else None
    if when and next_at is None:
        raise NotDone(f"{when} 已经过去了")
    kept = current(session, user_id)
    if old is None:
        for other in kept:
            # In words: "every day" is the same from today or from tomorrow.
            # Not wanted on some days, it is the same all the same.
            theirs = other.schedule and replace(other.schedule, off=())
            same = (_plain(other.text), str(theirs), other.instruction)
            if same == (_plain(text), str(when), instruction) and (
                other.off or other.next_at == next_at
            ):
                return other, None
        if len(kept) >= MOST:
            raise NotDone("提醒太多了，先清掉一些不用的")
        if instruction and sum(r.instruction is not None for r in kept) >= MOST_TASKS:
            raise NotDone(f"定时任务最多 {MOST_TASKS} 个，先停掉一个")
        reminder = Reminder(user_id=user_id)
        session.add(reminder)
        before = None
    else:
        reminder, before = old, _as_data(old)
        was = describe(old)
    if reminder.next_at != next_at:
        reminder.told_at = None
    reminder.text, reminder.instruction, reminder.schedule = text, instruction, when
    reminder.next_at = next_at
    session.flush()
    if before is None:
        words = f"设了{what(reminder)}：{describe(reminder)}"
    elif before == _as_data(reminder):
        return reminder, None
    else:
        words = f"改了{what(reminder)}：{was} → {describe(reminder)}"
        if was == describe(reminder):
            words = f"改了{what(reminder)}的要求：{text}"
            if next_at and before["first"] != when.first.isoformat():
                local = next_at.astimezone(zone_of(session, user_id))
                words = f"{text}：下次改到{local.month}月{local.day}日 {local:%H:%M}"
    before = {"id": reminder.id, "old": before}
    return reminder, _receipt(session, turn_id, reminder, "saved", words, before)


def this_time(
    session: Session, turn_id: UUID | None, reminder: Reminder, at: datetime | None, *, rang: bool
) -> tuple[Reminder | None, Change]:
    """One time of a repeating one at another hour, or not at all: a single one takes its place
    and the rest goes on as it was. `rang`: the time that was told already, not the next one."""
    when, usual = reminder.schedule, reminder.next_at
    if when is None or when.repeat == "once":
        raise NotDone("这条不重复，直接改它")
    zone, before, single = zone_of(session, reminder.user_id), _as_data(reminder), None
    was_told = reminder.told_at
    if rang:
        reminder.told_at = None
    else:
        reminder.next_at = usual and when.next(usual, zone)
        if reminder.next_at is None:
            raise NotDone("这是最后一次了，直接改它")
    words = f"{reminder.text}：这一次不用了"
    if at is not None:
        if at <= now():
            raise NotDone(f"{at.astimezone(zone):%H:%M} 已经过去了")
        at = at.astimezone(zone).replace(second=0, microsecond=0)
        text, day = reminder.text, (was_told if rang else usual).astimezone(zone).date()
        if day != at.date() and not reminder.instruction:
            text = _dated(text, day)
        single = Reminder(user_id=reminder.user_id, text=text, next_at=at)
        single.instruction, single.schedule = reminder.instruction, Schedule(at.date(), at.time())
        session.add(single)
        session.flush()
        words = f"{reminder.text}：这一次改到{at.month}月{at.day}日 {at:%H:%M}，以后照旧"
    before = {
        "id": reminder.id,
        "old": before,
        "single": single.id if single else None,
        "usual": None if rang else usual.isoformat(),
    }
    return single, _receipt(session, turn_id, reminder, "this_time", words, before)


def skip(
    session: Session, turn_id: UUID | None, reminder: Reminder, first: date, last: date
) -> tuple[list[datetime], Change]:
    """Not on these days, both included, and then as before. Which times that takes away."""
    when, upcoming = reminder.schedule, reminder.next_at
    if when is None or when.repeat == "once" or upcoming is None:
        raise NotDone("这条不重复，直接改它")
    if last < first:
        raise NotDone("最后一天早于第一天")
    zone, before = zone_of(session, reminder.user_id), _as_data(reminder)
    since = upcoming - timedelta(microseconds=1)
    until = takewhile(lambda at: at.astimezone(zone).date() <= last, when.times(since, zone))
    gone = [at for at in until if at.astimezone(zone).date() >= first]
    today = now().astimezone(zone).date()
    if not gone:
        raise NotDone(f"{span(first, last)}本来就没有，下次是 {moment(upcoming, zone, today)}")
    when = replace(when, off=(*when.off, (first, last)))
    next_at = when.next(since, zone)
    if next_at is None:
        raise NotDone("后面没有别的了，直接取消它")
    reminder.schedule, reminder.next_at = when, next_at
    both = [first.isoformat(), last.isoformat()]
    before = {"id": reminder.id, "old": before, "single": None, "off": both}
    before["usual"] = gone[-1].isoformat()
    words = f"{reminder.text}：{span(first, last)}不用了，以后照旧"
    return gone, _receipt(session, turn_id, reminder, "this_time", words, before)


def as_usual(
    session: Session, turn_id: UUID | None, reminder: Reminder, days: Range | None = None
) -> Change:
    """Wanted after all on days on which it was not: on these, or on all of them."""
    before, when = _as_data(reminder), reminder.schedule
    off = when.off if when else ()
    first, last = days or (date.min, date.max)
    back = [(max(a, first), min(b, last)) for a, b in off if a <= last and b >= first]
    if not back:
        raise NotDone("那几天本来就是照常的")
    kept = [(a, first - timedelta(days=1)) for a, b in off if a < first <= b]
    kept += [(last + timedelta(days=1), b) for a, b in off if a <= last < b]
    kept += [two for two in off if two[1] < first or two[0] > last]
    reminder.schedule = replace(when, off=tuple(sorted(kept)))
    reminder.next_at = _on_again(session, reminder, back)
    words = f"{reminder.text}：{'、'.join(span(*two) for two in back)}也照常提醒"
    before = {"id": reminder.id, "old": before, "single": None, "usual": None, "on": True}
    return _receipt(session, turn_id, reminder, "this_time", words, before)


def _on_again(session: Session, reminder: Reminder, days: Sequence[Range]) -> datetime:
    """The next time when these days count again. A time of another day that was moved or
    skipped stays so: only what these days bring back can be sooner."""
    zone = zone_of(session, reminder.user_id)
    for at in reminder.schedule.times(now(), zone):
        day = at.astimezone(zone).date()
        if at >= reminder.next_at or any(first <= day <= last for first, last in days):
            return min(at, reminder.next_at)
    return reminder.next_at


def undo_this_time(session: Session, change: Change) -> None:
    before = change.before
    reminder = session.get(Reminder, before["id"])
    if reminder is None or reminder.ended_at:
        raise NotDone("这条提醒已经不在了")
    if before["usual"]:
        usual = datetime.fromisoformat(before["usual"])
        if usual <= now():
            raise NotDone("原来的时间已经过去了，要的话重新设一个")
        if off := before.get("off"):
            reminder.off = [two for two in reminder.off if two != off]
            first, last = map(date.fromisoformat, off)
            usual = _on_again(session, reminder, [(first, last)])
        reminder.next_at = usual
    if before.get("on"):
        reminder.off = before["old"]["off"]
        since = reminder.next_at - timedelta(microseconds=1)
        reminder.next_at = reminder.schedule.next(since, zone_of(session, change.user_id))
    if before["single"] and (single := session.get(Reminder, before["single"])):
        single.ended_at, single.next_at = single.ended_at or now(), None
    if told := before["old"]["told_at"]:
        reminder.told_at = reminder.told_at or datetime.fromisoformat(told)


HANDLED = "这条提醒已经处理过，或者后来又提醒过了"


def later(session: Session, user_id: UUID, reminder: Reminder, minutes: int) -> Change | None:
    """Not now, in a while, once it has been told: the button under a notification."""
    at, when = now() + timedelta(minutes=minutes), reminder.schedule
    if when is None:
        raise NotDone("这条没有时间，不会提醒")
    if reminder.told_at is None:
        raise NotDone(HANDLED)
    if when.repeat != "once":
        return this_time(session, None, reminder, at, rang=True)[1]
    local = at.astimezone(zone_of(session, user_id)).replace(second=0, microsecond=0)
    new = Schedule(local.date(), local.time())
    text, instruction = reminder.text, reminder.instruction
    if local.date() != when.first and not instruction:
        text = _dated(text, when.first)
    return save(session, user_id, None, text, new, instruction, reminder)[1]


def answer(
    session: Session,
    user_id: UUID,
    text: str,
    action: str,
    do: Callable[[Session, Reminder], Change | None],
    *,
    notice: int | None = None,
    told: datetime | None = None,
) -> Change | None:
    """Something done with a reminder by touching it on a phone. What was on the screen may be
    yesterday's, and today's time is not to be ticked off with it: `notice` is the notification
    that was touched, `told` when the page says it was told. And the answer to the phone may
    get lost, so the same button of the same notification again gets the same receipt."""
    if notice is not None:
        done = session.scalar(
            select(Change).where(
                Change.user_id == user_id,
                Change.kind.startswith("reminders."),
                Change.before["notice"].as_integer() == notice,
                Change.undone_at.is_(None),
            )
        )
        if done is not None:
            if done.before["action"] != action:
                raise NotDone(HANDLED)
            return done
    reminder = by_ref(session, user_id, text)
    if notice is not None and (
        reminder.told_at is None or notices.latest_about(session, user_id, ref(reminder)) != notice
    ):
        raise NotDone(HANDLED)
    if told is not None and reminder.told_at != told:
        raise NotDone(HANDLED)
    change = do(session, reminder)
    if change is not None and notice is not None:
        change.before = {**change.before, "notice": notice, "action": action}
    return change


def end(
    session: Session, user_id: UUID, turn_id: UUID | None, reminder: Reminder, *, done: bool
) -> Change:
    """Done, or not wanted any more. One time of several being done ends nothing."""
    before = _as_data(reminder)
    if done and reminder.next_at is not None and reminder.schedule.repeat != "once":
        if reminder.told_at is None:
            raise NotDone(f"{reminder.text}这一次还没到时间")
        reminder.told_at = None
        words = f"这次做完了：{reminder.text}（以后照常）"
    else:
        reminder.ended_at, reminder.next_at = now(), None
        verb = "做完了" if done else f"取消了{what(reminder)}"
        words = f"{verb}：{describe(reminder)}"
    before = {"id": reminder.id, "old": before}
    return _receipt(session, turn_id, reminder, "ended", words, before)


def _receipt(
    session: Session,
    turn_id: UUID | None,
    reminder: Reminder,
    kind: str,
    words: str,
    before: dict[str, Any],
) -> Change:
    subject = f"reminder:{reminder.id}"
    return record(session, reminder.user_id, turn_id, f"reminders.{kind}", subject, words, before)


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def _as_data(reminder: Reminder) -> dict[str, Any]:
    kept = ("text", "instruction", "first", "at", "repeat", "every", "weekdays", "last", "off")
    kept += ("told_at",)
    return {
        key: value.isoformat() if isinstance(value, date | time) else value
        for key in kept
        for value in [getattr(reminder, key)]
    }


def undo(session: Session, change: Change) -> None:
    reminder = session.get(Reminder, change.before["id"])
    if reminder is None:
        raise NotDone("这条提醒已经不在了")
    old = change.before["old"]
    if old is None:
        reminder.ended_at, reminder.next_at = now(), None
        return
    read = {"first": date, "at": time, "last": date, "told_at": datetime}
    was, told = reminder.schedule, reminder.told_at
    for key, value in old.items():
        setattr(reminder, key, read[key].fromisoformat(value) if value and key in read else value)
    # What was told since then stays told.
    reminder.told_at = max(filter(None, (told, reminder.told_at)), default=None)
    when = reminder.schedule
    if reminder.next_at is None or when != was:
        reminder.next_at = when.next(now(), zone_of(session, change.user_id)) if when else None
    if when and reminder.next_at is None and reminder.told_at is None:
        raise NotDone("原来的时间已经过去了，要的话重新设一个")
    reminder.ended_at = None


def moment(at: datetime, zone: ZoneInfo, today: date) -> str:
    local = at.astimezone(zone)
    return f"{dates.written(local.date())} {local:%H:%M}（{dates.away(local.date(), today)}）"


# Not 以后天天, 三天前天气 or 说明天气.
_THAT_DAY = re.compile(
    r"[今昨][天早晚]|(?<![说透声证表文发])明[天早晚]"
    r"|大后天|(?<![以之今然往])后天|大前天|(?<![天年月])前天"
)
_WHOLE = {"大后天": 3, "后天": 2, "前天": -2, "大前天": -3}


def _away(word: str) -> int:
    return _WHOLE[word] if word in _WHOLE else {"昨": -1, "今": 0, "明": 1}[word[0]]


def _then(text: str, day: date, today: date) -> str:
    """A reminder speaks from the day it rings on. Read on another day, "fasting tomorrow
    morning" sent someone to the hospital a day early."""
    words = days_meant(text, day) if day != today else []
    # Which day that is, too: asked to ring "on the day itself", it took the day of the ring.
    return f"{text}（从响的那天算，{'，'.join(words)}）" if words else text


def days_meant(text: str, day: date) -> list[str]:
    """What the "tomorrow" in a reminder is when it rings on `day`."""
    meant = {word: day + timedelta(days=_away(word)) for word in _THAT_DAY.findall(text)}
    return [
        f"“{word}”是{d.month}月{d.day}日星期{dates.WEEKDAYS[d.weekday()]}"
        for word, d in meant.items()
    ]


def _speaks_from(reminder: Reminder, zone: ZoneInfo) -> date | None:
    """The day it is meant for: one that was told late, after a stop, is not meant for that day."""
    if reminder.first and reminder.schedule.repeat == "once":
        return reminder.first
    rings = reminder.next_at or reminder.told_at
    return rings and rings.astimezone(zone).date()


def bare(text: str) -> str:
    """Without what _then adds, which now and then is copied into a reminder that is changed."""
    return re.sub(r"[（(]从响的那天算[^（()）]*[）)]", "", text).strip()


def _dated(text: str, day: date) -> str:
    """A reminder written for `day` that is to ring on another one: its “明早” is a date now.
    “今晚倒垃圾” goes along with it."""

    def on(found: re.Match[str]) -> str:
        if not (away := _away(found[0])):
            return found[0]
        d = day + timedelta(days=away)
        return f"{d.month}月{d.day}日" + {"早": "早上", "晚": "晚上"}.get(found[0][-1], "")

    dated = _THAT_DAY.sub(on, text)
    return dated if len(dated) <= TEXT else text


def brief(session: Session, asking: Asking) -> str:
    zone = ZoneInfo(asking.timezone)
    today = asking.at.astimezone(zone).date()
    rows = current(session, asking.user_id)
    lines = ["［提醒和定时任务］"]
    for reminder in rows[:SHOWN]:
        text = _then(reminder.text, _speaks_from(reminder, zone) or today, today)
        parts = [f"{ref(reminder)} {what(reminder)}：{text}"]
        if reminder.next_at:
            if reminder.schedule.repeat != "once":
                parts.append(str(reminder.schedule))
            parts.append(f"下次 {moment(reminder.next_at, zone, today)}")
        if reminder.told_at and not reminder.instruction:
            told = reminder.told_at.astimezone(zone)
            words = f"{told.month}月{told.day}日 {told:%H:%M} 提醒过"
            # Of what comes every day it is always so, and said here it made the assistant ask
            # about the pills after every coffee that was booked.
            goes_on = reminder.next_at is not None
            parts.append(f"上次 {words}" if goes_on else f"{words}，还没说做没做")
        if reminder.instruction:
            parts.append(f"要求：{reminder.instruction}")
        lines.append("- " + "，".join(parts))
    if not rows:
        lines.append("一个都没有。")
    if len(rows) > SHOWN:
        lines.append(f"还有 {len(rows) - SHOWN} 条时间更晚的没有列出。")
    return "\n\n".join(filter(None, ["\n".join(lines), lunar.told(asking.question, today)]))
