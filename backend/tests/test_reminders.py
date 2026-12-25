"""Reminders and tasks: when they are due, what happens then, and that it happens once."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.accounts import service as accounts
from app.chat import store
from app.chat.models import Message, Turn
from app.chat.public import ask
from app.core import clock
from app.core.dates import Yearly
from app.core.db import lock_user
from app.core.errors import NotDone
from app.core.hub import Hub
from app.domains.memory import domain as memory
from app.domains.memory import people
from app.domains.reminders import due, service, tools
from app.domains.reminders.domain import domain
from app.domains.reminders.models import Reminder
from app.domains.reminders.schedule import Schedule, moved
from app.kernel import changes, notices
from app.kernel.domain import Asking, Domain, Kit, agenda, briefs
from app.llm.model import ModelError
from tests.conftest import FakeModel, Says, call
from tests.test_chat import Shelf

pytestmark = pytest.mark.anyio
ZONE = ZoneInfo("Asia/Shanghai")
START = datetime(2026, 12, 23, 10, 0, tzinfo=ZONE)  # A Wednesday
UNDO = domain().undo


@pytest.fixture
def user(db):
    with db.begin() as session:
        return accounts.add_user(session, "小林").id


@pytest.fixture(autouse=True)
def start():
    with clock.moved_to(START):
        yield


def at(day, hour, minute=0, month=12, year=2026):
    return datetime(year, month, day, hour, minute, tzinfo=ZONE)


def nexts(schedule, count=4, after=START):
    found = schedule.checked().times(after, ZONE)
    return [f"{next(found):%m-%d %H:%M}" for _ in range(count)]


# --- when ---


@pytest.mark.parametrize(
    ("schedule", "expected", "words"),
    [
        (
            Schedule(date(2026, 12, 23), time(9), "daily"),
            ["12-24 09:00", "12-25 09:00", "12-26 09:00", "12-27 09:00"],
            "每天 09:00",
        ),
        (
            Schedule(date(2026, 12, 23), time(18), "daily", 3),
            ["12-23 18:00", "12-26 18:00", "12-29 18:00", "01-01 18:00"],
            "每3天 18:00",
        ),
        (
            Schedule(date(2026, 12, 23), time(8), "weekly", 1, "12345"),
            ["12-24 08:00", "12-25 08:00", "12-28 08:00", "12-29 08:00"],
            "工作日 08:00",
        ),
        (
            Schedule(date(2026, 12, 25), time(19), "weekly"),
            ["12-25 19:00", "01-01 19:00", "01-08 19:00", "01-15 19:00"],
            "每周的周五 19:00",
        ),
        (
            Schedule(date(2026, 12, 23), time(19), "weekly", 2, "13"),
            ["12-23 19:00", "01-04 19:00", "01-06 19:00", "01-18 19:00"],
            "每2周的周一、周三 19:00",
        ),
        (
            Schedule(date(2026, 12, 31), time(9), "monthly"),
            ["12-31 09:00", "01-31 09:00", "02-28 09:00", "03-31 09:00"],
            "每月31日 09:00",
        ),
        (
            Schedule(date(2027, 1, 15), time(9), "monthly", 3),
            ["01-15 09:00", "04-15 09:00", "07-15 09:00", "10-15 09:00"],
            "每3个月的15日 09:00",
        ),
        (
            Schedule(date(2028, 2, 29), time(9), "yearly"),
            ["02-29 09:00", "02-28 09:00", "02-28 09:00", "02-28 09:00"],
            "每年2月29日 09:00",
        ),
    ],
)
def test_when_it_comes_next(schedule, expected, words):
    assert nexts(schedule) == expected
    assert str(schedule.checked()) == words


def test_it_ends_on_the_last_day():
    schedule = Schedule(date(2026, 12, 23), time(9), "daily", last=date(2026, 12, 25))
    assert [f"{t:%d}" for t in schedule.times(START, ZONE)] == ["24", "25"]
    assert str(schedule) == "每天 09:00，到2026年12月25日为止"


def test_the_clock_on_the_wall_counts_when_the_hour_changes():
    sydney = ZoneInfo("Australia/Sydney")
    schedule = Schedule(date(2027, 4, 1), time(9), "daily")
    found = schedule.times(datetime(2027, 4, 3, 12, tzinfo=sydney), sydney)
    assert [next(found).astimezone(UTC).hour for _ in range(2)] == [23, 23]
    found = schedule.times(datetime(2027, 4, 2, 12, tzinfo=sydney), sydney)
    assert next(found).astimezone(UTC).hour == 22


@pytest.mark.parametrize(
    "wrong",
    [
        Schedule(date(2026, 12, 23), time(9), "daily", weekdays="1"),
        Schedule(date(2026, 12, 23), time(9), "daily", last=date(2026, 12, 22)),
        Schedule(date(2026, 12, 23), time(9)),  # An hour ago
        Schedule(date(9999, 12, 23), time(9)),
        Schedule(date(2027, 1, 1), time(9), "yearly", 12),
    ],
)
def test_times_that_make_no_sense(db, user, wrong):
    with db.begin() as session, pytest.raises(NotDone):
        service.save(session, user, None, "喝水", wrong)


# --- keeping them ---


def once(day, hour, minute=0):
    return Schedule(date(2026, 12, day), time(hour, minute))


def save(session, user, text, when=None, instruction=None, old=None):
    return service.save(session, user, None, text, when, instruction, old)


def kept(session, user):
    return [service.describe(r) for r in service.current(session, user)]


def test_what_else_there_is_around_that_time(db, user):
    zone = ZoneInfo("Asia/Shanghai")
    with db.begin() as s:
        save(s, user, "上瑜伽课", Schedule(date(2026, 12, 23), time(19, 30), "weekly", 1, "3"))
        save(s, user, "吃维生素", Schedule(date(2026, 12, 23), time(21), "daily"))
        save(s, user, "拿快递", once(30, 17, 59))
        save(s, user, "列清单", once(30, 20), "列出来")
        save(s, user, "买灯泡")
        dinner = save(s, user, "跟客户吃饭", once(30, 20))[0]
        # In a week, though both come sooner; no task, nothing without a time, not itself.
        assert service.near(s, dinner, zone) == ["19:30 上瑜伽课", "21:00 吃维生素"]
        daily = save(s, user, "记账", Schedule(date(2026, 12, 23), time(21), "daily"))[0]
        assert service.near(s, daily, zone) == []
        assert service.near(s, save(s, user, "修窗")[0], zone) == []


def test_words_like_tomorrow_are_meant_from_the_day_it_rings(db, user, monkeypatch):
    with db.begin() as s:
        save(s, user, "明早空腹抽血，今晚别吃夜宵", once(25, 20))
        save(s, user, "给前天那位客户回电话", once(23, 23))
        save(s, user, "交水费", once(26, 9))
    with db.begin() as s:
        brief = service.brief(s, Asking(user, "Asia/Shanghai", START))
    meant = "（从响的那天算，“明早”是12月26日星期六，“今晚”是12月25日星期五）"
    assert f"今晚别吃夜宵{meant}" in brief
    assert brief.count("从响的那天算") == 1  # Not of what rings today or names no such day.


@pytest.mark.parametrize(
    ("text", "meant"),
    [
        ("后天交表", "“后天”是12月27日星期日"),
        ("大后天开会", "“大后天”是12月28日星期一"),
        ("回大前天的信", "“大前天”是12月22日星期二"),
        ("明天天气不好，带伞", "“明天”是12月26日星期六"),
        ("以后天天吃药", None),
        ("看今日头条", None),
        ("把透明天窗擦了", None),
        ("三天前天台漏水", None),
    ],
)
def test_which_words_name_a_day(db, user, text, meant):
    with db.begin() as s:
        save(s, user, text, once(25, 20))
    with db.begin() as s:
        brief = service.brief(s, Asking(user, "Asia/Shanghai", START))
    assert f"{text}（从响的那天算，{meant}）" in brief if meant else "从响的那天算" not in brief


def test_what_is_set_is_told_which_day_its_tomorrow_is(db, user):
    """The day of a payment moved, and the reminder of the evening before was set to that day."""
    asking = Asking(user, "Asia/Shanghai", START)
    when = {"kind": "monthly", "date": "2027-01-08", "time": "20:00"}
    with db.begin() as s:
        for text, meant in (
            ("看看卡里够不够明天扣车贷", "“明天”是1月9日星期六"),
            ("今晚倒垃圾", None),
            ("交水费", None),
        ):
            told = tools.save_reminder(s, asking, tools.SaveReminder(text=text, **when)).data
            assert meant in told["check"] if meant else "check" not in told


def test_what_the_list_adds_does_not_get_into_a_reminder(db, user):
    """It is copied now and then, and makes a text too long that is not."""
    asking = Asking(user, "Asia/Shanghai", START)
    long = "明早空腹抽血" + "，带上医保卡和上次的单子" * 4
    save_as = {tool.name: tool for tool in domain().tools}
    when = {"kind": "once", "date": "2026-12-25", "time": "20:00"}
    task = {"instruction": "写明天的天气"}
    for name, key, more in (("save_reminder", "text", {}), ("save_task", "title", task)):
        for brackets in ("（）", "()"):
            added = "从响的那天算，“明早”是12月26日星期六".join(brackets)
            tool = save_as[name]
            with db.begin() as s:
                lock_user(s, user)
                tool.work(s, asking, tool.arguments(**{key: long + added}, **when, **more))
                assert service.current(s, user)[-1].text == long


def test_what_moves_to_another_day_keeps_its_own_days(db, user):
    """“明早空腹抽血”, put off by an hour past midnight, is not a day later."""
    asking = Asking(user, "Asia/Shanghai", START)
    weekly = Schedule(date(2026, 12, 24), time(23, 30), "weekly", 1, "4")
    with db.begin() as s:
        blood = save(s, user, "明早空腹抽血", once(24, 23, 30))[0].id
        rubbish = save(s, user, "今晚倒垃圾，后天交表", weekly)[0].id
        paper = save(s, user, "明天的纸样", weekly, "写一写")[0].id
    with clock.moved_to(at(24, 23, 40)):
        for id in (blood, rubbish):
            with db.begin() as s:
                assert due.fire(s, id)
        with db.begin() as s:
            # Before midnight it stays as it is.
            change = service.later(s, user, s.get(Reminder, blood), 10)
            assert s.get(Reminder, blood).text == "明早空腹抽血"
            changes.undo(s, user, change.id, UNDO)
            for id in (blood, rubbish):
                service.later(s, user, s.get(Reminder, id), 60)
            service.this_time(s, None, s.get(Reminder, paper), at(25, 0, 40), rang=False)
    with clock.moved_to(at(25, 0, 10)), db.begin() as s:
        soon = {r.text for r in service.current(s, user) if r.next_at == at(25, 0, 40)}
        # What is done on the day goes along with it, and a task has its own words for it.
        assert soon == {"12月25日早上空腹抽血", "今晚倒垃圾，12月26日交表", "明天的纸样"}
        assert "12月25日早上空腹抽血，下次" in service.brief(s, replace(asking, at=clock.now()))


def test_told_late_it_still_speaks_from_its_own_day(db, user):
    with db.begin() as s:
        id = save(s, user, "明早空腹抽血", once(24, 20))[0].id
    with clock.moved_to(at(25, 1)):
        with db.begin() as s:
            assert due.fire(s, id)
        with db.begin() as s:
            brief = service.brief(s, Asking(user, "Asia/Shanghai", clock.now()))
    assert "“明早”是12月25日星期五" in brief


def test_the_same_thing_is_not_set_twice(db, user):
    with db.begin() as session:
        first, change = save(session, user, "带妈妈去复查", once(24, 15))
        assert change.text == "设了提醒：带妈妈去复查，2026年12月24日（星期四）15:00"
        again, nothing = save(session, user, "带妈妈去复查。", once(24, 15))
        assert again is first and nothing is None
        other, change = save(session, user, "带妈妈去复查", once(25, 15))
        assert other is not first and change is not None


def test_changing_and_taking_back(db, user):
    with db.begin() as session:
        reminder, made = save(session, user, "交房租", once(24, 9))
        moved = save(session, user, "交房租", once(26, 9), old=reminder)[1]
        assert "24日（星期四）09:00 → 交房租，2026年12月26日" in moved.text
        assert save(session, user, "交房租", once(26, 9), old=reminder)[1] is None
        with pytest.raises(NotDone):
            changes.undo(session, user, made.id, UNDO)
        changes.undo(session, user, moved.id, UNDO)
        assert reminder.next_at == at(24, 9)
        changes.undo(session, user, made.id, UNDO)
        assert kept(session, user) == []


def test_cancelled_and_taken_back(db, user):
    with db.begin() as session:
        daily = save(session, user, "吃药", Schedule(date(2026, 12, 23), time(8), "daily"))[0]
        single = save(session, user, "取快递", once(23, 18))[0]
        ended = [service.end(session, user, None, r, done=False) for r in (daily, single)]
        assert ended[0].text == "取消了提醒：吃药，每天 08:00"
        assert kept(session, user) == []
    with clock.moved_to(at(25, 12)), db.begin() as session:
        # It goes on with the next time. What was for a time that has passed does not.
        changes.undo(session, user, ended[0].id, UNDO)
        assert session.get(Reminder, daily.id).next_at == at(26, 8)
        with pytest.raises(NotDone, match="已经过去"):
            changes.undo(session, user, ended[1].id, UNDO)


def test_something_to_do_some_time(db, user):
    with db.begin() as session:
        todo, change = save(session, user, "换灯泡")
        assert change.text == "设了待办：换灯泡"
        assert service.end(session, user, None, todo, done=True).text == "做完了：换灯泡"
        assert kept(session, user) == []


def test_only_ones_own(db, user):
    with db.begin() as session:
        other = accounts.add_user(session, "小陈").id
        reminder, _ = save(session, other, "交房租", once(24, 9))
        for ref in (service.ref(reminder), "r999", "x", "r" + "9" * 30, "r²"):
            with pytest.raises(NotDone):
                service.by_ref(session, user, ref)


def test_the_same_from_today_or_tomorrow(db, user):
    with db.begin() as session:
        for first in (23, 24, 1):
            daily = Schedule(date(2026, 12, first), time(8), "daily")
            save(session, user, "吃药", daily)
        assert len(kept(session, user)) == 1
        # With a pause of a day, it matters which one it begins with.
        for first in (24, 25):
            save(session, user, "浇花", Schedule(date(2026, 12, first), time(8), "daily", 2))
        assert len(kept(session, user)) == 3


def test_other_words_do_not_put_it_off(db, user):
    daily = Schedule(date(2026, 12, 23), time(8), "daily")
    with db.begin() as session:
        reminder = save(session, user, "吃药", daily)[0]
    with clock.moved_to(at(24, 8)), db.begin() as session:
        # Due this very moment, and not told yet.
        reminder = session.get(Reminder, reminder.id)
        change = save(session, user, "吃降压药", daily, old=reminder)[1]
        assert reminder.next_at == at(24, 8)
        changes.undo(session, user, change.id, UNDO)
        assert reminder.text == "吃药" and reminder.next_at == at(24, 8)


def test_what_was_told_since_stays_told(db, user):
    with db.begin() as session:
        id = save(session, user, "吃药", Schedule(date(2026, 12, 23), time(20), "daily"))[0].id
    with clock.moved_to(at(23, 20)):
        fire_due(db)
        with db.begin() as session:
            done = service.end(session, user, None, session.get(Reminder, id), done=True)
    with clock.moved_to(at(24, 20)):
        fire_due(db)
        with db.begin() as session:
            changes.undo(session, user, done.id, UNDO)
            assert session.get(Reminder, id).told_at >= at(24, 20)


def test_the_next_time_only_skipped(db, user):
    with db.begin() as session:
        reminder = save(session, user, "吃药", Schedule(date(2026, 12, 23), time(20), "daily"))[0]
        change = save(
            session, user, "吃药", Schedule(date(2026, 12, 24), time(20), "daily"), old=reminder
        )[1]
        assert reminder.next_at == at(24, 20) and change.text == "吃药：下次改到12月24日 20:00"
        changes.undo(session, user, change.id, UNDO)
        assert reminder.next_at == at(23, 20)


# --- when the time has come ---


def told(session, user):
    return [(n.title, n.body) for n in notices.after(session, user, 0, 99)]


def fire_due(db):
    with db.begin() as session:
        ready = list(due._due(session, clock.now()))
    for id in ready:
        with db.begin() as session:
            due.fire(session, id)
    return len(ready)


def test_told_once_and_kept_in_view_until_done(db, user):
    with db.begin() as session:
        reminder = save(session, user, "带妈妈去复查", once(23, 15))[0]
    with clock.moved_to(at(23, 14, 59)):
        assert fire_due(db) == 0
    with clock.moved_to(at(23, 15)):
        assert fire_due(db) == 1 and fire_due(db) == 0
        with db.begin() as session:
            assert due.fire(session, reminder.id) is None
            assert told(session, user) == [("带妈妈去复查", "")]
            brief = service.brief(session, Asking(user, "Asia/Shanghai", clock.now()))
            assert "12月23日 15:00 提醒过，还没说做没做" in brief
    with clock.moved_to(at(27, 15)), db.begin() as session:
        assert service.current(session, user) == []


def test_what_comes_again_is_not_said_to_be_undone(db, user):
    """Said of the pills every day, it made the assistant ask about them all day long."""
    with clock.moved_to(at(23, 10)), db.begin() as session:
        pills(session, user)
    with clock.moved_to(at(23, 22)):
        fire_due(db)
        with db.begin() as session:
            brief = service.brief(session, Asking(user, "Asia/Shanghai", clock.now()))
            assert "，上次 12月23日 22:00 提醒过" in brief and "做没做" not in brief


def test_done_this_time_only(db, user):
    with db.begin() as session:
        reminder = save(session, user, "吃药", Schedule(date(2026, 12, 23), time(20), "daily"))[0]
        with pytest.raises(NotDone, match="还没到"):
            service.end(session, user, None, reminder, done=True)
    with clock.moved_to(at(23, 20)):
        fire_due(db)
        with db.begin() as session:
            reminder = session.get(Reminder, reminder.id)
            assert reminder.told_at and reminder.next_at == at(24, 20)
            done = service.end(session, user, None, reminder, done=True)
            assert done.text == "这次做完了：吃药（以后照常）" and reminder.told_at is None
            assert reminder.next_at == at(24, 20) and reminder.ended_at is None


def test_after_days_without_a_server(db, user):
    with db.begin() as session:
        save(session, user, "取快递", once(23, 18))
        save(session, user, "吃药", Schedule(date(2026, 12, 23), time(8), "daily"))
        weather = Schedule(date(2026, 12, 23), time(7), "daily")
        save(session, user, "天气", weather, "查苏州今天的天气")
        save(session, user, "看汇率", once(24, 9), "查一次汇率")
    with clock.moved_to(at(26, 9, 30)):
        assert fire_due(db) == 4 and fire_due(db) == 0
        with db.begin() as session:
            found = dict(told(session, user))
            assert found["取快递"] == "原定12月23日 18:00"
            assert found["吃药"] == "原定12月26日 08:00"
            assert len(told(session, user)) == 2
            assert len(session.scalars(select(Turn)).all()) == 2
            assert [r.text for r in service.current(session, user)] == ["天气", "吃药", "取快递"]
            # Both too late to be of use: said, and not done.
            for _ in range(2):
                assert store.take_next(session, user, answers=False, history=5) is None
            assert store.waiting(session) == []
            found = dict(told(session, user))
            assert "已经太晚了" in found["天气"] and "已经太晚了" in found["看汇率"]


def test_changed_since_it_was_looked_up(db, user):
    with db.begin() as session:
        reminder = save(session, user, "取快递", once(23, 18))[0]
    with clock.moved_to(at(23, 18)):
        with db.begin() as session:
            moved = session.get(Reminder, reminder.id)
            save(session, user, "取快递", once(23, 19), old=moved)
        with db.begin() as session:
            assert due.fire(session, reminder.id) is None
            assert told(session, user) == []


def kit(db, model=None):
    domains = [memory.domain(), domain()]
    return Kit(db, Hub(), model, partial(briefs, domains), partial(agenda, domains))


async def test_days_are_told_in_the_morning_and_once(db, user):
    with db.begin() as session:
        wife = people.introduce(session, user, None, "小禾", "老婆")[0]
        people.set_day(session, user, None, wife, "生日", Yearly(12, 25))
    days = due.chores(kit(db))[1]
    for hour, day, count in ((8, 25, 0), (9, 25, 1), (12, 25, 0), (12, 26, 0)):
        with clock.moved_to(at(day, hour)):
            with db.begin() as session:
                found = days.find(session, clock.now())
            assert len(found) == count, (hour, day)
            for item in found:
                await days.do(item)
    with db.begin() as session:
        assert told(session, user) == [("今天是小禾的生日", "")]


# --- through the chat, and what the assistant does by itself ---


async def settled(device, check, seconds=8):
    async with asyncio.timeout(seconds):
        while True:
            if (found := await check()) is not None:
                return found
            await asyncio.sleep(0.05)


async def test_set_in_the_chat_told_on_the_phone(serve):
    once = {"kind": "once", "date": "2026-12-23", "time": "10:01"}
    model = FakeModel(
        Says("", call("save_reminder", once | {"text": "关火"})),
        Says("好，10:01 提醒你。"),
    )
    async with serve(model, [domain()]) as device:
        # A phone paired now does not want to hear of what was before.
        last = (await device.http.get("/api/notices")).json()["last"]
        done = (await device.ask("一分钟后提醒我关火"))[-1]["message"]
        assert done["steps"][0]["about"] == "关火"
        assert done["steps"][0]["note"] == "2026年12月23日 10:01（今天，星期三）"
        assert done["receipts"][0]["can_undo"]
        rows = (await device.http.get("/api/reminders")).json()["reminders"]
        assert rows[0]["kind"] == "reminder" and rows[0]["next"].startswith("2026-12-23T02:01")

        async def heard():
            url = f"/api/notices?after={last}"
            return (await device.http.get(url)).json()["notices"] or None

        with clock.moved_to(at(23, 10, 1)):
            notice = (await settled(device, heard))[0]
        assert notice["title"] == "关火" and notice["kind"] == "reminder"
        again = (await device.http.get(f"/api/notices?after={notice['id']}")).json()
        assert again == {"notices": [], "last": notice["id"]}
        # Ticked off from the notification. The answer got lost; and in the end it is taken back.
        assert notice["ref"] == rows[0]["id"]
        url = f"/api/reminders/{notice['ref']}/end"
        body = {"why": "done", "notice": notice["id"]}
        receipt = (await device.http.post(url, json=body)).json()["receipt"]
        assert receipt["text"].startswith("做完了：关火")
        assert (await device.http.post(url, json=body)).json()["receipt"] == receipt
        assert (await device.http.post(url, json={"why": "done"})).status_code == 409
        assert (await device.http.post(f"/api/changes/{receipt['id']}/undo")).status_code == 200


async def test_two_things_asked_for_and_one_done(serve):
    """The birthday was kept, the reminder only talked about."""
    day = {"name": "妈妈", "days": [{"month": 1, "day": 5, "what": "生日"}]}
    ahead = {"kind": "once", "date": "2027-01-04", "time": "19:00", "text": "给妈妈打电话"}
    # In whatever words it says so: what was asked for is what counts.
    said = "记下了，1 月 5 日。1 月 4 日晚上 7 点会叫你打电话。"
    model = FakeModel(
        *(Says("", call("save_person", day)), Says(said), Says("", call("save_reminder", ahead))),
        # Done as it was said: that is not asked about.
        *(Says("", call("save_reminder", ahead | {"date": "2027-01-03"})), Says(said)),
        # Something was done, and the reminder is one from before.
        *(Says("", call("save_person", day | {"name": "爸爸"})), Says(said), Says("没有")),
    )
    async with serve(model, [domain(), memory.domain()]) as device:
        for steps in (2, 1, 1):
            message = (await device.ask("妈妈1月5号生日，提前一天提醒我打电话"))[-1]["message"]
            assert message["text"] == said and len(message["steps"]) == steps
        checks = [m[-1]["content"] for m in model.asked if m[-1]["role"] == "system"]
        assert len(checks) == 2 and all("save_reminder、save_task" in check for check in checks)
        rows = (await device.http.get("/api/reminders")).json()["reminders"]
        assert len(rows) == 2


async def test_one_of_two_things_that_could_not_be_done(serve):
    """Tried and told as it is: that is not asked about, and nothing is set behind the back."""
    day = {"name": "妈妈", "days": [{"month": 1, "day": 5, "what": "生日"}]}
    past = {"kind": "once", "date": "2020-01-04", "time": "19:00", "text": "打电话"}
    honest = "生日记下了。提醒没有设成：那个时间已经过了，要改到什么时候？"
    claims = "生日记下了，提醒也设好了。"
    both = call("save_person", day), call("save_reminder", past)
    away = ModelError("HTTP 503", again=False)
    model = FakeModel(Says("", *both), Says(honest), Says("", *both), Says(claims), away)
    async with serve(model, [domain(), memory.domain()]) as device:
        question = "妈妈1月5号生日，提前一天提醒我打电话"
        assert (await device.ask(question))[-1]["message"]["text"] == honest
        assert len(model.asked) == 2
        # Said to be done all the same it is looked into. There is a receipt, but not for this.
        text = (await device.ask(question))[-1]["message"]["text"]
        assert text.startswith(claims) and "下面的回执里没有的，就是没有做成" in text


async def test_said_without_a_word_of_having_done_it(serve):
    """“好了，周五九点提醒你”, and nothing was called. A question back is no such thing."""
    said = "好了，1月8日早上 9:00 提醒你：房租 11 日要交。"
    wanted = {"kind": "once", "date": "2027-01-08", "time": "09:00", "text": "备好房租"}
    back = "哪天交？"
    model = FakeModel(Says(said), Says("", call("save_reminder", wanted)), Says(back))
    async with serve(model, [domain()]) as device:
        message = (await device.ask("房租11号交，提前三天提醒我"))[-1]["message"]
        assert message["text"] == said and len(message["receipts"]) == 1
        assert (await device.ask("到时候提醒我交水费"))[-1]["message"]["text"] == back
        assert len(model.asked) == 3


async def test_looked_into_an_answer_is_not_told_twice(serve):
    day = {"name": "妈妈", "days": [{"month": 1, "day": 5, "what": "生日"}]}
    said = "记下了，妈妈的生日是 1 月 5 日，那天早上会通知你。"
    model = FakeModel(Says(said, call("save_person", day)), Says(said), Says("没有"))
    async with serve(model, [domain(), memory.domain()]) as device:
        message = (await device.ask("妈妈1月5号生日，不用提醒我别的"))[-1]["message"]
        assert message["text"] == said and len(model.asked) == 3


@pytest.mark.parametrize(
    ("said", "answer", "whether"),
    [
        ("妈妈1月5号生日，提前一天提醒我", "记下了。", True),
        ("孙子1月5号生日，早两天跟我说一声", "记下了。", True),
        ("嗯 那个也要", "记下了。提醒也设好了：1 月 4 日晚上 7 点。", True),
        ("妈妈1月5号生日", "记下了，那天早上会提醒你一次。", False),
        ("叫我小王就行，我在杭州上班", "好的，小王。", False),
    ],
)
def test_when_a_reminder_is_called_for(said, answer, whether):
    assert tools.called_for(said, answer) is whether


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("买花的提醒，我设在 **8 月 5 日早上 9 点**。", True),
        ("前一天我另设了一条提醒：7 月 1 日上午 10 点。", True),
        ("那天早上会提醒你一次。", False),
        ("要不要我提前一天设个提醒？", False),
        ("之前给你设了一条提醒，是 27 日晚上。", False),
        ("计划本身不会提醒你，想每月提醒自己，也可以另外设一个。", False),
    ],
)
def test_what_says_that_a_reminder_was_set(text, says):
    assert tools.says_set(text) is says


TASK = {
    "title": "苏州天气",
    "instruction": "查苏州今天的天气，写两句",
    "date": "2026-12-24",
    "time": "07:30",
    "kind": "daily",
}


async def unasked(device):
    found = (await device.chat())["messages"]
    return next((m for m in found if m["role"] == "assistant" and m["origin"] == "task"), None)


async def test_a_task_looks_things_up_and_writes(serve, db):
    model = FakeModel(
        Says("", call("save_task", TASK)),
        Says("好，每天 7:30 发你。"),
        Says("", call("end_reminders", {"ids": ["r1"], "why": "cancelled"})),
        Says("**今天晴**，2 到 9 度。[天气网](https://example.com/w)"),
    )
    async with serve(model, [domain(), Domain("shelf", tools=[Shelf().tool()])]) as device:
        await device.ask("每天早上七点半告诉我苏州天气")
        with clock.moved_to(at(24, 7, 30)):
            said = await settled(device, lambda: unasked(device))
        assert said["title"] == "苏州天气" and said["text"].startswith("**今天晴**")
        assert said["receipts"] == []
        order = model.asked[2][-1]["content"]
        assert "查苏州今天的天气，写两句" in order and "不是对方刚说的话" in order
        # Nothing it reads on the web can make it change anything.
        assert "没有叫 end_reminders 的工具" in json.dumps(model.asked[3], ensure_ascii=False)
        with db.begin() as session:
            user_id = session.scalar(select(Reminder.user_id))
            assert told(session, user_id) == [("苏州天气", "今天晴，2 到 9 度。天气网")]
            assert session.scalar(select(Reminder.next_at)) == at(25, 7, 30)


async def test_a_task_waits_until_the_model_is_back(serve, db):
    used_up = ModelError("HTTP 429", again=False, back_in=timedelta(minutes=40))
    model = FakeModel(
        *(Says("", call("save_task", TASK)), Says("好，每天 7:30 发你。")),
        *(used_up, Says("今天晴，2 到 9 度。")),
    )

    async def resting():
        with db.begin() as session:
            return session.scalar(select(Turn.rests_until).where(Turn.status == "queued"))

    async with serve(model, [domain()]) as device:
        await device.ask("每天早上七点半告诉我苏州天气")
        with clock.moved_to(at(24, 7, 30)):
            until = await settled(device, resting)
            assert until in (at(24, 8, 10), at(24, 8, 11))
        with clock.moved_to(at(24, 8, 12)):
            assert (await settled(device, lambda: unasked(device)))["text"].startswith("今天晴")
        assert len(model.asked) == 4


async def test_a_task_does_not_wait_for_a_model_that_comes_back_too_late(serve):
    used_up = ModelError("HTTP 429", again=False, back_in=timedelta(days=3))
    model = FakeModel(Says("", call("save_task", TASK)), Says("好，每天 7:30 发你。"), used_up)
    async with serve(model, [domain()]) as device:
        await device.ask("每天早上七点半告诉我苏州天气")
        with clock.moved_to(at(24, 7, 30)):
            said = await settled(device, lambda: unasked(device))
        assert said["text"] == "苏州天气这次没有做：模型额度用完了。"


async def test_nothing_to_say(serve, db):
    model = FakeModel(
        Says("", call("save_task", TASK)),
        Says("好。"),
        Says("我先查一下价格。", call("look", {"what": "价格"})),
        Says("目前没有要说的。"),
    )
    async with serve(model, [domain(), Domain("shelf", tools=[Shelf().tool()])]) as device:
        await device.ask("降到 3000 以下再告诉我")

        async def over():
            with db.begin() as session:
                found = session.scalar(select(Turn).where(Turn.origin == "task"))
                return found if found and found.status == "done" else None

        with clock.moved_to(at(24, 7, 30)):
            turn = await settled(device, over)
        assert turn.answer_id is None and turn.closed_seq
        with db.begin() as session:
            assert told(session, turn.user_id) == []
        assert await unasked(device) is None


def test_no_answer_is_tried_again_later_and_then_said(db, user):
    with db.begin() as session:
        lock_user(session, user)
        wanted = {"key": "k", "origin": "task", "title": "天气", "instruction": "查天气"}
        wanted["expires_at"] = START + timedelta(hours=3)
        assert ask(session, user, **wanted) and not ask(session, user, **wanted)
    moment = START
    for attempt in range(1, store.MOST_ATTEMPTS + 1):
        with clock.moved_to(moment), db.begin() as session:
            assert (user, False) in store.waiting(session)
            work = store.take_next(session, user, answers=False, history=5)
            assert work.attempt == attempt and work.unasked
            store.fail(session, work, 1, "model", start_over=False)
            assert store.waiting(session) == []
        moment += timedelta(minutes=31)
    with db.begin() as session:
        turn = session.scalar(select(Turn))
        assert turn.status == "failed"
        assert session.get(Message, turn.answer_id).text == "天气这次没有做成。"
        assert told(session, user) == [("天气", "天气这次没有做成。")]
        assert store.retry(session, user, turn.id) is None


@pytest.mark.parametrize(
    ("answer", "silent"),
    [
        ("没有要说的", True),
        ("现价 912，高于 900。\n\n**没有要说的。**", True),
        ("降到 887 了。", False),
        ("降到 887 了，别的没有要说的。", False),
        ("没有要说的\n\n（查到的是晴天。）", True),
    ],
)
def test_when_there_is_nothing_to_say(answer, silent):
    assert store._nothing_to_say(answer) is silent


def test_an_answer_as_a_notice():
    text = "## 今天\n\n- **晴**，见[天气网](https://a.b/c)\n\n| 时间 | 度 |\n|---|---|\n| 早 | 2 |"
    assert store.plain(text) == "今天\n- 晴，见天气网\n| 时间 | 度 |\n| 早 | 2 |"


def test_tasks_are_changed_with_their_own_tool(db, user):
    asking = Asking(user, "Asia/Shanghai", START)
    with db.begin() as session:
        task = tools.save_task(session, asking, tools.SaveTask(**TASK)).data
        bulb = tools.SaveReminder(text="换灯泡", kind="todo")
        reminder = tools.save_reminder(session, asking, bulb).data
        with pytest.raises(NotDone, match="save_task"):
            wanted = tools.SaveReminder(text="天气", kind="todo", id=task["id"])
            tools.save_reminder(session, asking, wanted)
        with pytest.raises(NotDone, match="save_reminder"):
            tools.save_task(session, asking, tools.SaveTask(**TASK, id=reminder["id"]))
        later = tools.SaveTask(**{**TASK, "time": "08:00"}, id=task["id"])
        assert "每天 07:30 → 苏州天气，每天 08:00" in _last(session, user)(
            tools.save_task(session, asking, later)
        )
        gone = tools.end_reminders(
            session, asking, tools.EndReminders(ids=[task["id"], reminder["id"]], why="cancelled")
        )
        assert gone.about == "苏州天气、换灯泡"


def _last(session, user):
    def text(_):
        query = select(changes.Change.text).where(changes.Change.user_id == user)
        return session.scalar(query.order_by(changes.Change.id.desc()).limit(1))

    return text


@pytest.mark.parametrize(
    ("wanted", "lacking"),
    [
        ({"kind": "once"}, "date.*time"),
        ({"kind": "once", "time": "09:00"}, "date"),
        ({"kind": "once", "date": "2026-12-25"}, "time"),
        ({"kind": "daily"}, "time"),
        ({"kind": "weekly", "weekdays": [5]}, "time"),
        ({"kind": "weekly", "time": "09:00"}, "weekdays"),
        ({"kind": "weekly", "time": "09:00", "date": "2026-12-25"}, "weekdays"),
        # Which of the two weeks?
        ({"kind": "weekly", "time": "09:00", "weekdays": [1], "every": 2}, "date"),
        ({"kind": "daily", "time": "09:00", "every": 2}, "date"),
        ({"kind": "monthly", "time": "09:00"}, "date"),
        ({"kind": "todo", "time": "09:00"}, "todo"),
        ({"kind": "todo", "in_minutes": 20}, "todo"),
        ({"kind": "todo", "weekdays": [5]}, "todo"),
        ({"kind": "once", "in_minutes": 20, "until": "2027-01-31"}, "once"),
        ({"kind": "once", "date": "2026-12-25", "time": "09:00", "every": 3}, "once"),
        ({"kind": "daily", "in_minutes": 20}, "in_minutes"),
    ],
)
def test_what_is_left_out_is_not_guessed(wanted, lacking):
    with pytest.raises(NotDone, match=lacking):
        tools.SaveReminder(text="喝水", **wanted).schedule(START)


def test_from_when_on():
    def first(was=None, **wanted):
        reminder = tools.SaveReminder(text="喝水", time="09:00", **wanted)
        return reminder.schedule(START, was).first

    later = date(2027, 1, 10)
    assert first(kind="daily") == START.date()
    # What is there already keeps its beginning, and with it which of the two weeks it is.
    assert first(Schedule(later, time(8), "daily"), kind="daily") == later
    fortnight = Schedule(later, time(8), "weekly", 2, "7")
    assert first(fortnight, kind="weekly", every=2, weekdays=[3, 7]) == later
    for was, wanted in (
        (fortnight, {"kind": "weekly", "every": 3, "weekdays": [7]}),
        (Schedule(later, time(8), "monthly"), {"kind": "daily"}),
        # Said to be moved to the 1st, or to tomorrow, and left where it was.
        (Schedule(later, time(8), "monthly"), {"kind": "monthly"}),
        (Schedule(later, time(8)), {"kind": "once"}),
        # Counted from a Sunday, the first Saturday would be left out.
        (fortnight, {"kind": "weekly", "every": 2, "weekdays": [6]}),
        (None, {"kind": "weekly", "every": 2, "weekdays": [1], "date": "2026-12-23"}),
    ):
        with pytest.raises(NotDone, match="date"):
            first(was, **wanted)


def test_what_makes_no_sense_as_a_time():
    for wanted in (
        {"date": "2026-12-25", "time": "09:00"},  # Which kind has to be said.
        {"kind": "once", "time": "九点"},
        {"kind": "weekly", "date": "2026-12-25", "weekdays": [0]},
    ):
        with pytest.raises(ValueError):
            tools.SaveReminder(text="喝水", **wanted)
    with pytest.raises(ValueError):
        tools.SaveTask(**TASK | {"kind": "todo"})


def test_a_change_that_forgets_the_time_leaves_it_alone(db, user):
    asking = Asking(user, "Asia/Shanghai", START)
    with db.begin() as s:
        id = pills(s, user)
        with pytest.raises(NotDone, match="time"):
            tools.save_reminder(s, asking, tools.SaveReminder(text="吃钙片", kind="daily", id=id))
        [kept] = service.current(s, user)
        assert kept.text == "吃药" and kept.next_at == at(23, 22)
        # Taking the time away has to be said.
        todo = tools.save_reminder(s, asking, tools.SaveReminder(text="吃药", kind="todo", id=id))
        assert "不会提醒" in todo.data["next"] and service.current(s, user)[0].next_at is None


@pytest.mark.parametrize(
    ("more", "forgotten", "gone"),
    [
        ({"until": "2027-01-20"}, "until", {"until": None}),
        ({"every": 3}, "every", {"every": 1}),
        ({"every": 3, "until": "2027-01-20"}, "every、until", {"every": 1, "until": None}),
    ],
)
def test_a_change_does_not_lose_what_it_leaves_out(db, user, more, forgotten, gone):
    asking = Asking(user, "Asia/Shanghai", START)

    def change(**wanted):
        daily = {"text": "吃钙片", "kind": "daily", "date": "2026-12-23", "time": "21:00"}
        return tools.save_reminder(s, asking, tools.SaveReminder(**daily, id=id, **wanted))

    with db.begin() as s:
        id = pills(s, user, **more)
        was = service.current(s, user)[0].schedule
        with pytest.raises(NotDone, match=f"没有写 {forgotten}"):
            change()
        assert service.current(s, user)[0].schedule == was
        change(**more)
        assert service.current(s, user)[0].schedule == replace(was, at=time(21))
        change(**gone)
        assert str(service.current(s, user)[0].schedule) == "每天 21:00"


def test_in_a_while(db, user):
    soon = tools.SaveReminder(text="关火", kind="once", in_minutes=30).schedule(START)
    assert soon == Schedule(date(2026, 12, 23), time(10, 30))
    late = tools.SaveReminder(text="关火", kind="once", in_minutes=30).schedule(at(31, 23, 45))
    assert late == Schedule(date(2027, 1, 1), time(0, 15))
    with pytest.raises(NotDone):
        wanted = {"kind": "once", "in_minutes": 30, "date": "2026-12-24"}
        tools.SaveReminder(text="关火", **wanted).schedule(START)


@pytest.mark.parametrize(
    ("usual", "later", "to", "meant"),
    [
        ((23, 22), True, "11:00", (23, 23)),
        ((23, 22), True, "23:00", (23, 23)),
        ((23, 23, 30), True, "00:30", (24, 0, 30)),
        ((23, 23, 30), True, "12:30", (24, 0, 30)),
        ((23, 7), True, "08:00", (23, 8)),
        ((23, 19), True, "20:30", (23, 20, 30)),
        ((23, 9), True, "03:00", (23, 15)),
        ((23, 20), False, "07:00", (23, 19)),
        ((23, 7), False, "06:30", (23, 6, 30)),
        ((23, 0, 30), False, "11:00", (22, 23)),
    ],
)
def test_this_one_time_at_another_hour(usual, later, to, meant):
    assert moved(at(*usual), later, time.fromisoformat(to)) == at(*meant)


def this_time(s, user, id, which="coming", **wanted):
    asking = Asking(user, "Asia/Shanghai", clock.now())
    return tools.change_this_time(s, asking, tools.ThisTime(id=id, which=which, **wanted))


def last_receipt(s):
    return s.scalars(select(changes.Change).order_by(changes.Change.id.desc())).first()


def pills(s, user, **more):
    asking = Asking(user, "Asia/Shanghai", clock.now())
    daily = {"text": "吃药", "date": "2026-12-23", "time": "22:00", "kind": "daily"}
    return tools.save_reminder(s, asking, tools.SaveReminder(**daily | more)).data["id"]


def test_only_this_time(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
        done = this_time(s, user, id, change="later", time="11:00")
        assert "12月23日 23:00" in done.data["this_time"]
        assert "12月24日 22:00" in done.data["usual"]
        single, kept = service.current(s, user)
        assert (kept.schedule.repeat, single.schedule.repeat) == ("daily", "once")
        assert kept.next_at == at(24, 22) and single.next_at == at(23, 23)
        skipped = this_time(s, user, id, change="skip", day="2026-12-24")
        assert skipped.note == "12月24日不提醒"
        assert skipped.data["not_told"] == ["2026年12月24日 22:00（明天，星期四）"]
        assert kept.next_at == at(25, 22)
        early = this_time(s, user, id, change="earlier", minutes=30)
        assert early.data["this_time"].startswith("2026年12月25日 21:30")
        moved_on = this_time(s, user, id, change="later", time="09:00", day="2026-12-27")
        assert moved_on.data["this_time"].startswith("2026年12月27日 09:00")
        for wrong in ({"change": "later"}, {"change": "later", "time": "23:00", "minutes": 5}):
            with pytest.raises(NotDone):
                this_time(s, user, id, **wrong)
        with pytest.raises(NotDone, match="不重复"):
            this_time(s, user, service.ref(single), change="skip", day="2026-12-23")


def test_this_time_after_it_rang(db, user):
    """The user means the one that just rang. The next one stays where it is."""
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
    with clock.moved_to(at(23, 22, 1)):
        with db.begin() as s:
            assert due.fire(s, int(id[1:]))
        with db.begin() as s:
            done = this_time(s, user, id, "rang", change="later", time="11:00")
            assert "12月23日 23:00" in done.data["this_time"]
            kept = service.by_ref(s, user, id)
            assert kept.next_at == at(24, 22) and kept.told_at is None
            [change] = s.scalars(
                select(changes.Change).where(changes.Change.kind == "reminders.this_time")
            )
            changes.undo(s, user, change.id, UNDO)
            assert [r.next_at for r in service.current(s, user)] == [at(24, 22)]
            assert kept.told_at  # Asked about again.
            soon = this_time(s, user, id, "rang", change="later", minutes=20)
            assert "22:21" in soon.data["this_time"]
        with db.begin() as s, pytest.raises(NotDone, match="已经提醒过"):
            kept = service.by_ref(s, user, id)
            kept.told_at = clock.now()
            this_time(s, user, id, "rang", change="earlier", minutes=20)


def test_one_receipt_takes_both_back(db, user):
    with clock.moved_to(at(23, 10)):
        with db.begin() as s:
            id = pills(s, user)
            this_time(s, user, id, change="later", time="23:00")
            [change] = s.scalars(
                select(changes.Change).where(changes.Change.kind == "reminders.this_time")
            )
            assert change.text == "吃药：这一次改到12月23日 23:00，以后照旧"
        with db.begin() as s:
            changes.undo(s, user, change.id, UNDO)
            assert [r.next_at for r in service.current(s, user)] == [at(23, 22)]
            this_time(s, user, id, change="skip", day="2026-12-23")
            change = last_receipt(s)
    with clock.moved_to(at(23, 23)), db.begin() as s, pytest.raises(NotDone, match="过去"):
        changes.undo(s, user, change.id, UNDO)


def test_not_next_week_but_today_all_the_same(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
        kept = service.by_ref(s, user, id)
        with pytest.raises(NotDone, match="写 day.*2026年12月23日 22:00"):
            this_time(s, user, id, change="skip")
        done = this_time(s, user, id, change="skip", day="2026-12-28", until="2027-01-03")
        assert len(done.data["not_told"]) == 7 and "12月23日 22:00" in done.data["usual"]
        assert kept.next_at == at(23, 22)
        change = last_receipt(s)
        assert change.text == "吃药：12月28日到1月3日不用了，以后照旧"
        assert "（12月28日到1月3日不用）" in service.describe(kept)
        # At another hour it does not ring then either.
        pills(s, user, id=id, time="21:00")
        assert kept.schedule.off and kept.next_at == at(23, 21)
        with pytest.raises(NotDone, match="后来又改过"):
            changes.undo(s, user, change.id, UNDO)
        with pytest.raises(NotDone, match="本来就没有"):
            this_time(s, user, id, change="skip", day="2026-12-30")
    with clock.moved_to(at(27, 21)):
        fire_due(db)
        with db.begin() as s:
            assert service.by_ref(s, user, id).next_at == at(4, 21, month=1, year=2027)
    with clock.moved_to(at(28, 9)), db.begin() as s:
        done = this_time(s, user, id, change="as_usual")
        assert "12月28日 21:00" in done.data["next"]
        change = last_receipt(s)
        changes.undo(s, user, change.id, UNDO)
        kept = service.by_ref(s, user, id)
        assert kept.off and kept.next_at == at(4, 21, month=1, year=2027)
    with clock.moved_to(at(4, 21, month=1, year=2027)):
        fire_due(db)
        with db.begin() as s:
            kept = service.by_ref(s, user, id)
            assert kept.off == [] and kept.next_at == at(5, 21, month=1, year=2027)


def test_what_was_moved_stays_moved_when_days_count_again(db, user):
    """Tomorrow's was put off by an hour. A holiday taken back must not ring at both."""
    with clock.moved_to(at(23, 22, 30)), db.begin() as s:
        id = pills(s, user, date="2026-12-24")
        kept = service.by_ref(s, user, id)
        this_time(s, user, id, change="later", time="23:00")
        assert kept.next_at == at(25, 22)
        this_time(s, user, id, change="skip", day="2026-12-28")
        change = last_receipt(s)
        changes.undo(s, user, change.id, UNDO)
        assert kept.next_at == at(25, 22) and kept.off == []
        this_time(s, user, id, change="skip", day="2026-12-28")
        this_time(s, user, id, change="as_usual")
        assert kept.next_at == at(25, 22) and kept.off == []
        changes.undo(s, user, last_receipt(s).id, UNDO)
        assert kept.next_at == at(25, 22) and kept.off == [["2026-12-28", "2026-12-28"]]


def test_only_some_of_the_days_count_again(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
        kept = service.by_ref(s, user, id)
        this_time(s, user, id, change="skip", day="2026-12-23", until="2026-12-26")
        this_time(s, user, id, change="skip", day="2027-02-05", until="2027-02-12")
        this_time(s, user, id, change="as_usual", day="2026-12-25")
        assert kept.next_at == at(25, 22)
        assert [two[0] for two in kept.off] == ["2026-12-23", "2026-12-26", "2027-02-05"]
        with pytest.raises(NotDone, match="本来就是照常"):
            this_time(s, user, id, change="as_usual", day="2026-12-25")
        # The same again is the same one, though it is not wanted on some days.
        assert pills(s, user) == id


def test_not_only_what_rang_today_but_the_days_to_come(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
    with clock.moved_to(at(23, 22, 1)):
        fire_due(db)
        with db.begin() as s:
            this_time(s, user, id, "rang", change="skip", day="2026-12-23", until="2026-12-26")
            assert service.by_ref(s, user, id).next_at == at(27, 22)


def test_the_days_off_are_taken_back(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
        this_time(s, user, id, change="skip", day="2026-12-23", until="2026-12-25")
        kept, change = service.by_ref(s, user, id), last_receipt(s)
        assert kept.next_at == at(26, 22)
    with clock.moved_to(at(24, 10)), db.begin() as s:
        changes.undo(s, user, change.id, UNDO)
        kept = service.by_ref(s, user, id)
        assert kept.off == [] and kept.next_at == at(24, 22)


def test_done_is_told_from_not_wanted_any_more(db, user):
    """“不用吃了” ended only this one time, and the answer said that it was cancelled."""
    asking = Asking(user, "Asia/Shanghai", clock.now())
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)
    with clock.moved_to(at(23, 22)):
        fire_due(db)
        with db.begin() as s:
            done = tools.end_reminders(s, asking, tools.EndReminders(ids=[id], why="done"))
            assert "还会照样提醒" in done.data["still"] and id in done.data["still"]
            gone = tools.end_reminders(s, asking, tools.EndReminders(ids=[id], why="cancelled"))
            assert "still" not in gone.data and not service.current(s, user)


def test_the_31st_stays_the_31st(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user, date="2026-12-31", kind="monthly", time="09:00")
        this_time(s, user, id, change="skip", day="2026-12-31", until="2027-01-31")
        kept = service.by_ref(s, user, id)
        assert kept.next_at == at(28, 9, month=2, year=2027)
        this_time(s, user, id, change="skip", day="2027-02-28")
        assert kept.next_at == at(31, 9, month=3, year=2027)


def test_not_now_but_later(db, user):
    """The button under a notification, for one that rings once and one that comes again."""
    with clock.moved_to(at(23, 10)), db.begin() as s:
        daily, once = pills(s, user), pills(s, user, text="取快递", kind="once")
        todo = pills(s, user, text="买灯泡", kind="todo", date=None, time=None)
    with clock.moved_to(at(23, 22)):
        with db.begin() as s:
            assert due.fire(s, int(daily[1:])) and due.fire(s, int(once[1:]))
        with db.begin() as s:
            for id in (daily, once):
                service.later(s, user, service.by_ref(s, user, id), 60)
                # The same again, from a page that does not know yet. Tomorrow's stays.
                with pytest.raises(NotDone, match="处理过"):
                    service.later(s, user, service.by_ref(s, user, id), 60)
            now_kept = [(r.text, r.next_at) for r in service.current(s, user) if r.next_at]
            expected = {("吃药", at(23, 23)), ("吃药", at(24, 22)), ("取快递", at(23, 23))}
            assert set(now_kept) == expected and len(now_kept) == 3
            with pytest.raises(NotDone, match="没有时间"):
                service.later(s, user, service.by_ref(s, user, todo), 60)


def test_the_buttons_of_an_old_notification(db, user):
    """Yesterday's is still on the phone when today's comes."""
    with clock.moved_to(at(23, 10)), db.begin() as s:
        id = pills(s, user)

    def rung(day) -> int:
        with clock.moved_to(at(day, 22)), db.begin() as s:
            assert due.fire(s, int(id[1:]))
            return notices.latest_about(s, user, id)

    def press(notice=None, action="later", told=None):
        def do(s, reminder):
            return service.later(s, user, reminder, 60)

        return service.answer(s, user, id, action, do, notice=notice, told=told)

    old, new = rung(23), rung(24)
    assert old < new
    with clock.moved_to(at(24, 22, 5)), db.begin() as s:
        with pytest.raises(NotDone, match="处理过"):
            press(old)
        # So is a page that still shows yesterday's.
        with pytest.raises(NotDone, match="处理过"):
            press(told=at(23, 22))
        change = press(new)
        # Pressed twice, or sent twice: put off once.
        assert press(new).id == change.id
        # But the other button did something else, and must not look as if it had been done.
        with pytest.raises(NotDone, match="处理过"):
            press(new, "done")
        singles = [r.next_at for r in service.current(s, user) if r.id != int(id[1:])]
        assert singles == [at(24, 23, 5)]


def test_every_second_week_goes_on_from_the_time_after(db, user):
    with clock.moved_to(at(23, 10)), db.begin() as s:
        asking = Asking(user, "Asia/Shanghai", clock.now())
        wanted = {
            "text": "浇花",
            "date": "2026-12-24",
            "time": "09:00",
            "kind": "weekly",
            "weekdays": [4],
        }
        saved = tools.save_reminder(s, asking, tools.SaveReminder(**wanted, every=2))
        this_time(s, user, saved.data["id"], change="skip", day="2026-12-24")
        assert service.current(s, user)[0].next_at == at(7, 9, month=1, year=2027)
