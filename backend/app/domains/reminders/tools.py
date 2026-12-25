import re
from datetime import date as Day
from datetime import datetime, timedelta
from datetime import time as Clock
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, BeforeValidator, Field, field_validator
from sqlalchemy.orm import Session

from app.core.errors import NotDone
from app.domains.reminders import service
from app.domains.reminders.models import INSTRUCTION, TEXT, Reminder
from app.domains.reminders.schedule import Repeat, Schedule, moved, span
from app.kernel.changes import Change
from app.kernel.domain import Asking, Result, Tool

# What the list adds to a text is taken off before the length is looked at.
Words = Annotated[
    str, BeforeValidator(lambda text: service.bare(text) if isinstance(text, str) else text)
]

GUIDE = """\
# 提醒和定时任务
- 对方要你到时候提醒，就用 save_reminder 直接设，不用先确认；说好某个时间由你去查、去写的（每天早上的天气、每周的总结、价格降到多少告诉我），或者每次由你想出新内容的（讲个笑话、出道题、问几个问题、说几句话），用 save_task。到点以后会发到对方手机上。
- 对方让你记下要买的、要做的，又没有日子，就是待办：用 save_reminder，kind 写 todo。
- 没说几点就按常理定一个，回复里说清楚定在几点。日子说得含糊（“过几天”“有空的时候”）又不是待办，先问是哪天。
- 对方只是提到一件有日子的事，没有要你提醒，不要自己设，可以问一句要不要。
- 改时间、推迟、换内容，用［提醒和定时任务］里原来那条的编号改，不要另设一条。原来那条说的是同一件事才改；换了一件事、一个城市、一个人，就新设一条，原来的留着。
- 重复的只有这一次要推迟、提前，或者某天、某几天不用（“今晚晚点再叫我”“明天不用”“放假那几天别叫”），用 change_this_time，不要动原来那条。刚响过、对方说等会儿再叫的，也是它，which 写 rang。
- 对方说做完了，或者以后都不用了，用 end_reminders。重复的说做完了，只是这一次，以后照样响；以后都不用了要写 cancelled。标着“提醒过，还没说做没做”的，对方说到相关的事时可以问一句，别的时候不要追问。
- 定时任务到点时能查、能写给对方看，但是不能记账、改余额和计划、改记忆，也不能设提醒、改提醒。\
对方要你以后每次自己去做这些，照实说现在还不能自动做，改用 save_reminder 到那天提醒对方，\
要做的写清楚（记什么、多少钱），对方回一句你就办。别设一个到时候做不了的任务，也别答应到时候自己去办。
- 最短每天一次。一天要提醒几次，就设几条；做不到一直盯着，只能按定好的时间去查。
- 家人朋友的生日、纪念日用 save_person 记，当天早上会自动通知一次，不用再设提醒。\
不会提前通知，别说“会提前告诉你”；对方要提前的，另设一条提醒。\
对方说的农历日子，旁边都换算好了是公历哪天，照着填，不要自己算，也不用上网查。\
yearly 按公历重复，农历的日子每年不一样，不能用：只设最近这一次，照实说以后每年要再跟你说一声。"""


class When(BaseModel):
    """What is left out is asked for and never guessed: now and then a call forgets the time, and
    then the answer says "10:20, I will remind you" of something that would never ring."""

    kind: Repeat = Field(description="once 只有一次；daily、weekly、monthly、yearly 重复")
    date: Day | None = Field(
        None,
        description="哪天。重复的写第一次是哪天；每月、每年重复就按这天的几号、"
        "几月几号；每月最后一天，就写一个 31 号。改已有的每天、每周的，日子不变就不写",
    )
    time: str | None = Field(
        None,
        description="几点，24 小时制，如 08:30。对方没说就按常理定一个，没有更合适的写 09:00。"
        "对方说的“九点”是早上还是晚上，看这件事平时在什么时候、原来那条提醒是几点",
    )
    in_minutes: int | None = Field(
        None, ge=1, le=2880, description="“半小时后”这种，写多少分钟以后，不写 date 和 time"
    )
    every: int = Field(1, ge=1, le=30, description="每隔几天、几周、几个月、几年；每两周写 2")
    weekdays: list[int] = Field(
        default_factory=list, max_length=7, description="每周重复的要写，周一是 1，周日是 7"
    )
    until: Day | None = Field(None, description="重复到哪天为止，那天也算")
    id: str | None = Field(
        None, description="改已有的哪一条，写编号，如 r3。改的时候时间和内容都要写全"
    )

    @field_validator("id", mode="before")
    @classmethod
    def _id(cls, value: str | None) -> str | None:
        # "null" and "" are how some calls say that there is none.
        return value if value and any(map(str.isdecimal, value)) else None

    @field_validator("time")
    @classmethod
    def _time(cls, value: str | None) -> str | None:
        if value is not None:
            Clock.fromisoformat(value)
        return value

    @field_validator("weekdays")
    @classmethod
    def _weekdays(cls, value: list[int]) -> list[int]:
        if any(not 1 <= day <= 7 for day in value):
            raise ValueError("周一是 1，周日是 7")
        return sorted(set(value))

    def schedule(self, at: datetime, was: Schedule | None = None) -> Schedule | None:
        """`at` is now, on the user's clock; `was` is what it had, when it is one to change."""
        if self.kind in ("todo", "once") and (self.every > 1 or self.weekdays or self.until):
            raise NotDone(f"{self.kind} 不重复，不写 every、weekdays、until；要重复就改 kind")
        if self.kind == "todo":
            if self.date or self.time or self.in_minutes:
                raise NotDone("todo 没有时间；要到时候提醒就改 kind")
            return None
        if self.in_minutes:
            if self.date or self.time or self.kind != "once":
                raise NotDone("写了 in_minutes，kind 就写 once，不要再写 date 和 time")
            then = at + timedelta(minutes=self.in_minutes)
            return Schedule(then.date(), then.time().replace(second=0, microsecond=0))
        if was and self.kind != "once":
            had = {"every": was.every > 1, "until": was.last}
            if lost := [name for name in had if had[name] and name not in self.model_fields_set]:
                raise NotDone(
                    f"原来是{was}，没有写 {'、'.join(lost)}。不变就照原来的写，"
                    "不要了就写 every 1、until null"
                )
        first = self.date
        if first is None and self.kind in ("daily", "weekly"):
            if was is None:
                first = at.date() if self.every == 1 else None  # From now on.
            elif (was.repeat, was.every) == (self.kind, self.every):
                first = was.first  # Which of the two weeks is easily got wrong.
        lacking = [
            what
            for what, given in (
                ("date（哪天，重复的写第一次是哪天）", first),
                ("time（几点）", self.time),
                ("weekdays（星期几）", self.weekdays or self.kind != "weekly"),
            )
            if not given
        ]
        if lacking:
            before = f"。原来是{was}，从 {was.first} 算起" if was else ""
            raise NotDone(f"没有写 {'，也没有写 '.join(lacking)}{before}")
        if self.kind == "weekly" and self.every > 1 and first.isoweekday() not in self.weekdays:
            raise NotDone(f"date 要写第一次提醒的那天，{first} 不是 weekdays 里的星期几")
        return Schedule(
            first,
            Clock.fromisoformat(self.time).replace(second=0, microsecond=0, tzinfo=None),
            self.kind,
            self.every,
            "".join(map(str, self.weekdays)),
            self.until,
        )


class SaveReminder(When):
    kind: Literal["todo", "once", "daily", "weekly", "monthly", "yearly"] = Field(
        description="once 到时候提醒一次；daily、weekly、monthly、yearly 重复提醒；"
        "todo 是没有日子的待办，不会提醒"
    )
    text: Words = Field(
        max_length=TEXT,
        description="到时候要做什么，短句，如“带妈妈去复查”。改已有的，原来写的“明天”“后天”要照样"
        "留着：提前响的提醒，那是从响的那天算的",
    )


class SaveTask(When):
    title: Words = Field(max_length=TEXT, description="短名字，如“苏州天气”")
    instruction: str = Field(
        max_length=INSTRUCTION,
        description="到点时要做什么，写给到时候的自己看，要完整：查什么、哪个城市、写哪些内容、多长、"
        "什么情况下才告诉对方",
    )


class ThisTime(BaseModel):
    id: str = Field(description="重复的那条的编号，如 r3")
    which: Literal["rang", "coming"] = Field(
        description="哪一次：rang 是刚提醒过的这次（对方看到了，说等会儿再叫、今天不用了），"
        "coming 是还没到的"
    )
    change: Literal["later", "earlier", "skip", "as_usual"] = Field(
        description="照对方的话选：说晚点、等会儿就是 later，说早点就是 earlier，不要拿几点去比；"
        "skip 是不用了；as_usual 是之前说过不用的那几天又要照常了，只是其中几天就写 day、until"
    )
    time: str | None = Field(
        None, description="改到几点，照对方说的写，如 11:00；是早上还是晚上由程序按平时的时间算"
    )
    minutes: int | None = Field(None, ge=1, le=1440, description="只说了晚多久、早多久时写")
    day: Day | None = Field(
        None,
        description="挪到另外一天（“明早再叫我”）时，写那天。还没到的不用了，必须写：不用的是哪天，"
        "连着几天就写头一天。没说不用的日子照样会响，不要算进去",
    )
    until: Day | None = Field(None, description="连着几天都不用时，写最后一天")

    @field_validator("time")
    @classmethod
    def _time(cls, value: str | None) -> str | None:
        return value and f"{Clock.fromisoformat(value.zfill(5)):%H:%M}"


class EndReminders(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=20, description="编号，如 r3")
    why: Literal["done", "cancelled"] = Field(
        description="done 是做完了，重复的只算这一次，以后照样响；"
        "cancelled 是不要了，以后都不再响。几条的原因不一样就分开写"
    )


def _here(asking: Asking) -> datetime:
    return asking.at.astimezone(ZoneInfo(asking.timezone))


def _saved(session: Session, asking: Asking, reminder: Reminder, change: Change | None) -> Result:
    zone = ZoneInfo(asking.timezone)
    today = _here(asking).date()
    told: dict[str, object] = {"id": service.ref(reminder), "is": service.describe(reminder)}
    if reminder.next_at:
        told["next"] = service.moment(reminder.next_at, zone, today)
        rings = reminder.next_at.astimezone(zone).date()
        told |= ahead(reminder.text, rings) if not reminder.instruction else {}
    else:
        told["next"] = "没有时间，不会提醒"
    if change is None:
        told["note"] = "已经有一样的了，没有再设"
    elif others := service.near(session, reminder, zone):
        told["near"] = (
            f"前后两小时内还有：{'；'.join(others)}。"
            "两件事赶不过来才跟对方说一句，不碍事的（吃药、带东西）不要提"
        )
    when = service.moment(reminder.next_at, zone, today) if reminder.next_at else "没有时间"
    return Result(told, note=when)


def ahead(text: str, rings: Day) -> dict[str, object]:
    """For a reminder that speaks of another day than its own. When the day of a payment moved,
    it was at times set to that day, and still said "tomorrow"."""
    words = [w for w in service.days_meant(text, rings) if not w.startswith("“今")]
    if not words:
        return {}
    return {
        "check": f"响的时候，{'，'.join(words)}。对一下：对方说的那件事是在这一天吗？"
        "不是，就是 date 写错了，先改好再回答"
    }


def save_reminder(session: Session, asking: Asking, wanted: SaveReminder) -> Result:
    old = service.by_ref(session, asking.user_id, wanted.id) if wanted.id else None
    if old is not None and old.instruction:
        raise NotDone(f"{wanted.id} 是定时任务，用 save_task 改")
    saved = service.save(
        session,
        asking.user_id,
        asking.turn_id,
        wanted.text,
        wanted.schedule(_here(asking), old and old.schedule),
        old=old,
    )
    return _saved(session, asking, *saved)


def save_task(session: Session, asking: Asking, wanted: SaveTask) -> Result:
    old = service.by_ref(session, asking.user_id, wanted.id) if wanted.id else None
    if old is not None and not old.instruction:
        raise NotDone(f"{wanted.id} 是提醒，用 save_reminder 改")
    saved = service.save(
        session,
        asking.user_id,
        asking.turn_id,
        wanted.title,
        wanted.schedule(_here(asking), old and old.schedule),
        wanted.instruction.strip(),
        old,
    )
    return _saved(session, asking, *saved)


def change_this_time(session: Session, asking: Asking, wanted: ThisTime) -> Result:
    old = service.by_ref(session, asking.user_id, wanted.id)
    zone = ZoneInfo(asking.timezone)
    if wanted.change == "as_usual":
        days = (wanted.day, wanted.until or wanted.day) if wanted.day else None
        text = service.as_usual(session, asking.turn_id, old, days).text
        return Result({"done": text, "next": _moment(asking, old.next_at)}, about=old.text)
    rang = wanted.which == "rang" and old.told_at is not None
    usual = old.told_at if rang else old.next_at
    if usual is None:
        raise NotDone("这条不重复，直接改它")
    beyond = max(filter(None, (wanted.day, wanted.until)), default=None)
    if wanted.change == "skip" and rang and beyond and beyond > usual.astimezone(zone).date():
        rang = False  # Not only what rang today, but the days to come.
    if wanted.change == "skip" and not rang:
        return _skipped(session, asking, old, wanted)
    at = None if wanted.change == "skip" else _moved(usual.astimezone(zone), wanted, asking, rang)
    single, _ = service.this_time(session, asking.turn_id, old, at, rang=rang)
    told: dict[str, object] = {}
    if old.next_at:
        told["usual"] = f"{old.text}照旧，下次 {_moment(asking, old.next_at)}"
    if single:
        told["this_time"] = _moment(asking, single.next_at)
    note = f"这次改到 {told['this_time']}" if single else "这次不提醒"
    return Result(told, about=old.text, note=note)


def _skipped(session: Session, asking: Asking, old: Reminder, wanted: ThisTime) -> Result:
    if wanted.day is None:
        raise NotDone(f"写 day，不用的是哪天。下次是 {_moment(asking, old.next_at)}")
    last = wanted.until or wanted.day
    gone, _ = service.skip(session, asking.turn_id, old, wanted.day, last)
    told = {
        "not_told": [_moment(asking, at) for at in gone[:10]],
        "usual": f"{old.text}照旧，下次 {_moment(asking, old.next_at)}",
    }
    return Result(told, about=old.text, note=f"{span(wanted.day, last)}不提醒")


def _moved(usual: datetime, wanted: ThisTime, asking: Asking, rang: bool) -> datetime:
    to = Clock.fromisoformat(wanted.time) if wanted.time else None
    if wanted.day and wanted.day != usual.date():
        return datetime.combine(wanted.day, to or usual.time(), usual.tzinfo)
    if (to is None) == (wanted.minutes is None):
        raise NotDone("写改到几点，或者早晚多少分钟，写一个")
    later = wanted.change == "later"
    if rang and not later:
        raise NotDone("这一次已经提醒过了，不能再提前")
    if to:
        return moved(usual, later, to)
    away = timedelta(minutes=wanted.minutes)
    # “再过半小时叫我” counts from when it is said.
    return _here(asking) + away if rang else usual + away * (1 if later else -1)


def _moment(asking: Asking, at: datetime) -> str:
    return service.moment(at, ZoneInfo(asking.timezone), _here(asking).date())


def end_reminders(session: Session, asking: Asking, wanted: EndReminders) -> Result:
    found = [service.by_ref(session, asking.user_id, id) for id in dict.fromkeys(wanted.ids)]
    done = wanted.why == "done"
    told: dict[str, object] = {
        "done": [
            service.end(session, asking.user_id, asking.turn_id, r, done=done).text for r in found
        ]
    }
    if on := [f"{service.ref(r)} {r.text}" for r in found if r.ended_at is None]:
        told["still"] = f"以后还会照样提醒：{'、'.join(on)}。以后都不用的，再用 cancelled 取消"
    return Result(told, about="、".join(r.text for r in found))


_SET = "(设|定|加|建|安排|改|挪|调|换)"
# “提前一天的提醒也设好了”, “买花的提醒，我设在 8 月 5 日”, “我另外设了一条提醒”, “设在 7 点叫你”.
_SAYS_SET = re.compile(
    rf"提醒(，?我)?[^，。！？；：\n]{{0,8}}{_SET}(好|上|下|了|在|到|成)"
    rf"|(?<!没){_SET}(好|上|下)?了[^，。！？；\n]{{0,10}}提醒"
    r"|(设|定)在[^。！？；\n]{0,30}(提醒|叫)你"
)
# “要不要设个提醒？”, “之前设了一条提醒”.
_NOT_NOW = re.compile(
    r"[？?吗]|要不要|如果|要是|想要|可以|没有?(设|定)|不用|告诉我|说一声|之前|原来|已有"
)


# Asked for in the same breath as something else. Not “叫我小王就行”.
_ASKED = re.compile(r"提醒|闹钟|[叫喊](醒)?我(?![小老阿])|说一声|通知我")


def called_for(said: str, answer: str) -> bool:
    """Whether a reminder was to be set. The user's words tell it better than the answer, which can
    say that it was done in any number of ways."""
    return bool(_ASKED.search(said)) or says_set(answer)


def says_set(text: str) -> bool:
    """Whether an answer says that a reminder was set just now."""
    sentences = re.split(r"(?<=[。！？?；\n])", text.replace("*", ""))
    return any(_SAYS_SET.search(s) and not _NOT_NOW.search(s) for s in sentences)


def tools() -> list[Tool]:
    return [
        Tool(
            "save_reminder",
            "设一个提醒：到时间在手机上通知对方。也用来记没有日子的待办，改已有的提醒。",
            SaveReminder,
            "设提醒",
            lambda w: w.text,
            work=save_reminder,
            changes=True,
            called_for=called_for,
        ),
        Tool(
            "save_task",
            "设一个定时任务：到时间由你自己去查、去写，把结果发给对方。到时候不能记账、设提醒、"
            "改任何东西。也用来改已有的定时任务。",
            SaveTask,
            "设定时任务",
            lambda w: w.title,
            work=save_task,
            changes=True,
            called_for=called_for,
        ),
        Tool(
            "change_this_time",
            "重复的提醒或定时任务，只有接下来这一次推迟、提前，或者某天、某几天不用，以后照旧。",
            ThisTime,
            "改这一次",
            lambda w: "",
            work=change_this_time,
            changes=True,
            called_for=called_for,
        ),
        Tool(
            "end_reminders",
            "提醒、待办做完了，或者提醒、定时任务不要了。",
            EndReminders,
            "清提醒",
            lambda w: "、".join(w.ids),
            work=end_reminders,
            changes=True,
            called_for=called_for,
        ),
    ]
