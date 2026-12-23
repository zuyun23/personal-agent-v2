"""The assistant speaks first: when it may, that it is said once, and that silence leaves none."""

import asyncio
from datetime import datetime, timedelta
from threading import Barrier, Thread
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.accounts import service as accounts
from app.accounts.models import User
from app.chat import context, store
from app.chat import public as chat
from app.chat.models import Message, Turn
from app.core import clock
from app.core.db import lock_user
from app.core.hub import Hub
from app.domains.memory import domain as memory
from app.domains.outreach import domain as outreach
from app.domains.outreach.judge import Remark
from app.domains.outreach.models import OutreachLook
from app.kernel import notices
from app.kernel.domain import Kit, Occasion
from app.kernel.notices import Notice
from app.llm.model import ModelError
from tests.conftest import FakeModel

pytestmark = pytest.mark.anyio
ZONE = ZoneInfo("Asia/Shanghai")
REMARK = Remark("12月22日面试（12月19日）", "昨天的面试怎么样？")
SEND = {"invented": "无", "answered": "无", "hurts": "无。", "repeated": "无", "send": True}


def at(day, hour, minute=0, zone=ZONE):
    return datetime(2026, 12, day, hour, minute, tzinfo=zone)


@pytest.fixture
def user(db):
    with db.begin() as session:
        user = accounts.add_user(session, "小林")
        accounts.pair(session, accounts.new_code(session, "小林"), "手机", is_phone=True)
        return user.id


def says(db, user, when, text="在吗"):
    with clock.moved_to(when), db.begin() as session:
        turn = store.say(session, user, uuid4(), text)[1]
        turn.status = "done"
        store._close(session, turn)


def may(db, user, when):
    with db.begin() as session:
        found = outreach.may(session, session.get(User, user), when)
        return found and (found.day.day, found.look)


def write(db, user, when, remark=REMARK):
    with clock.moved_to(when), db.begin() as session:
        due = outreach.may(session, session.get(User, user), when)
        return due is not None and outreach.write(session, user, due, remark)


def count(db, what):
    with db.begin() as session:
        return session.scalar(select(func.count()).select_from(what))


# --- when ---


@pytest.mark.parametrize(
    ("hour", "minute", "look"),
    [(9, 0, None), (11, 59, None), (12, 0, "noon"), (16, 59, "noon"), (17, 0, None)]
    + [(18, 59, None), (19, 0, "evening"), (20, 59, "evening"), (21, 0, None), (2, 0, None)],
)
def test_the_hours(db, user, hour, minute, look):
    says(db, user, at(20, 8))
    assert may(db, user, at(23, hour, minute)) == (look and (23, look))


def test_not_while_the_user_is_here(db, user):
    assert may(db, user, at(23, 12)) is None  # Never wrote at all.
    says(db, user, at(23, 11, 30))
    assert may(db, user, at(23, 13)) is None
    assert may(db, user, at(23, 13, 31)) == (23, "noon")


def test_once_a_day_and_silence_leaves_the_evening(db, user):
    says(db, user, at(20, 8))
    assert write(db, user, at(23, 12), None) is False
    assert may(db, user, at(23, 13)) is None
    assert write(db, user, at(23, 19)) is True
    assert may(db, user, at(23, 20)) is None
    says(db, user, at(23, 21))
    # In the evening and again at noon is far enough apart.
    assert may(db, user, at(24, 12)) == (24, "noon")
    assert write(db, user, at(24, 12)) is True
    assert may(db, user, at(24, 19)) is None


def test_a_day_made_longer_by_a_journey(db, user):
    says(db, user, at(20, 8))
    assert write(db, user, at(23, 19))
    with db.begin() as session:
        session.get(User, user).timezone = "America/Los_Angeles"
    says(db, user, at(23, 19, 30))
    west = ZoneInfo("America/Los_Angeles")
    assert may(db, user, at(23, 12, zone=west)) is None  # The 23rd again.
    assert may(db, user, at(23, 19, zone=west)) is None
    assert may(db, user, at(24, 12, zone=west)) == (24, "noon")


def test_rarely_when_nobody_answers_and_then_not_at_all(db, user):
    says(db, user, at(1, 8))
    # The pause grows by a day each time.
    for day in (2, 4, 7, 11, 16):
        assert may(db, user, at(day - 1, 19)) is None or day == 2
        assert write(db, user, at(day, 12))
    assert may(db, user, at(30, 12)) is None  # Five: given up,
    says(db, user, at(30, 8))
    assert may(db, user, at(30, 12)) == (30, "noon")  # until the user is back.


def test_only_who_can_be_reached(db, user):
    with db.begin() as session:
        accounts.add_user(session, "小周")
        accounts.pair(session, accounts.new_code(session, "小周"), "网页")
    with db.begin() as session:
        assert [u.name for u in accounts.with_phone(session)] == ["小林"]
        device = session.scalar(select(accounts.Device).where(accounts.Device.is_phone))
        accounts.sign_out(session, device.id)
        assert not accounts.with_phone(session) and not accounts.has_phone(session, user)
    says(db, user, at(20, 8))
    assert write(db, user, at(23, 12)) is False


# --- what is said ---


def test_it_is_an_answer_like_any_other(db, user):
    says(db, user, at(20, 8))
    assert write(db, user, at(23, 12))
    with db.begin() as session:
        last = store.timeline(session, user, None, 10)[-1]
        assert (last["text"], last["origin"], last["title"]) == (REMARK.text, "outreach", None)
        last = chat.exchanges(session, user, limit=5)[-1]
        assert (last.question, last.answer) == (None, REMARK.text)
        assert chat.exchanges(session, user, up_to=0, limit=5) == []
        notice = session.scalar(select(Notice))
        assert (notice.kind, notice.title, notice.body) == ("chat", REMARK.text, "")
        # An answer to it is read together with it, by the model as well.
    with clock.moved_to(at(23, 12, 5)), db.begin() as session:
        store.say(session, user, uuid4(), "还行")
        work = store.take_next(session, user, True, 10)
        assert [line.text for line in context.recent(work.earlier, work.question.at)][-1] == (
            REMARK.text
        )


def test_two_at_the_same_time_say_it_once(db, user):
    says(db, user, at(20, 8))
    ready, said = Barrier(2), []

    def one():
        with db.begin() as session:
            due = outreach.may(session, session.get(User, user), at(23, 12))
        ready.wait()
        with db.begin() as session:
            said.append(outreach.write(session, user, due, REMARK))

    with clock.moved_to(at(23, 12)):
        threads = [Thread(target=one) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert sorted(said) == [False, True]
    assert count(db, Notice) == count(db, OutreachLook) == 1 and count(db, Message) == 2


# --- the whole of it, with a scripted model ---


def kit(db, model):
    return Kit(
        db,
        Hub(),
        model,
        briefs=lambda s, asking, skip: "［关于对方］\n- 12月22日下午面试（12月19日）\n- 怕冷",
        agenda=lambda s, user, first, last: [Occasion("memory:1", last, "妈妈的生日")],
    )


async def look(db, model, user, when=None):
    with clock.moved_to(when or at(23, 12)):
        chore = outreach.chores(kit(db, model))[0]
        found = await db.run(lambda s: chore.find(s, clock.now()))
        for one in found:
            await chore.do(one)
        return found


async def test_from_the_material_to_the_chat(db, user):
    says(db, user, at(22, 9), "今天下午面试")
    with clock.moved_to(at(23, 9)), db.begin() as session:
        lock_user(session, user)
        notices.notify(session, user, "day:1", "day", "今天是小雪的生日", "")
    model = FakeModel()
    model.finds["outreach pick"] = [{"kind": "after", "line": 1, "text": "昨天的面试\n怎么样？"}]
    model.finds["outreach check"] = [SEND]
    assert await look(db, model, user) == [user]
    seen = model.judged[0][1]
    assert seen["现在"] == "2026年12月23日 星期三 12:00"
    assert seen["他的情况"] == ["［关于对方］", "1. 12月22日下午面试（12月19日）", "2. 怕冷"]
    assert seen["接下来的日子"] == ["3. 1月6日（14天后，星期三）：妈妈的生日"]
    assert seen["最近的对话"] == ["4. 他：12月22日 星期二 09:00 今天下午面试"]
    assert seen["最近通知过的"] == ["12月23日 星期三 09:00 今天是小雪的生日"]
    with db.begin() as session:
        assert session.scalar(select(OutreachLook)).about == "12月22日下午面试（12月19日）"
        assert session.scalar(select(Turn).where(Turn.key == "outreach:2026-12-23"))
    # What was said is there the next time.
    assert await look(db, model, user) == []
    model.finds["outreach pick"] = [{"kind": "none"}]
    await look(db, model, user, at(25, 12))
    assert "昨天的面试 怎么样？" in model.judged[-1][1]["你主动说过的"][0]


@pytest.mark.parametrize(
    ("pick", "check"),
    [
        ({"kind": "none"}, SEND),
        ({"kind": "after", "line": 99, "text": "怎么样？"}, SEND),
        ({"kind": "after", "line": 1, "text": "  "}, SEND),
        ({"kind": "after", "line": 1, "text": "长" * 81}, SEND),
        ({"kind": "after", "line": 1, "text": "下午 5 点那场怎么样？"}, SEND),
        ({"kind": "whatever", "line": 1, "text": "怎么样？"}, SEND),
        ({"kind": "after", "line": 1, "text": "怎么样？"}, {"send": False}),
        ({"kind": "after", "line": 1, "text": "怎么样？"}, {"hurts": "无"}),
        (ModelError("refused", again=False, its_own=True), SEND),
    ],
)
async def test_any_doubt_is_silence(db, user, pick, check):
    says(db, user, at(20, 8))
    model = FakeModel()
    model.finds = {"outreach pick": [pick], "outreach check": [check]}
    assert await look(db, model, user) == [user]
    assert count(db, OutreachLook) == 1 and count(db, Notice) == 0 and count(db, Message) == 1
    assert await look(db, model, user) == []


async def test_a_model_that_is_away_is_asked_again(db, user):
    says(db, user, at(20, 8))
    model = FakeModel()
    model.finds["outreach pick"] = [
        ModelError("away", again=False),
        {"kind": "after", "line": 1, "text": "面试怎么样？"},
    ]
    model.finds["outreach check"] = [SEND]
    with pytest.raises(ModelError):
        await look(db, model, user)
    assert count(db, OutreachLook) == 0
    await look(db, model, user)
    assert count(db, OutreachLook) == count(db, Notice) == 1


async def test_a_reason_against_it_is_enough(db, user):
    """Whatever it concludes from its own reasons."""
    says(db, user, at(20, 8))
    model = FakeModel()
    model.finds["outreach pick"] = [{"kind": "after", "line": 1, "text": "面试怎么样？"}]
    model.finds["outreach check"] = [SEND | {"hurts": "他说过别问"}]
    await look(db, model, user)
    assert count(db, OutreachLook) == 1 and count(db, Notice) == 0


async def test_tasks_do_not_crowd_out_what_the_user_said(db, user):
    says(db, user, at(20, 8), "面试过了")
    with clock.moved_to(at(21, 8)), db.begin() as session:
        lock_user(session, user)
        for n in range(20):
            chat.post(session, user, key=f"task:{n}", origin="task", text=f"天气 {n}")
    model = FakeModel()
    model.finds["outreach pick"] = [{"kind": "none"}]
    await look(db, model, user)
    [(_, material)] = model.judged
    assert any("面试过了" in line for line in material["最近的对话"])


def test_given_up_stays_given_up(db, user):
    """Also when the five without an answer are more than a year ago."""
    says(db, user, at(20, 8))
    with db.begin() as session:
        lock_user(session, user)
        for n in range(outreach.GIVEN_UP):
            then = at(21, 13) + timedelta(days=5 * n)
            look = {"day": then.date(), "look": "noon", "at": then}
            session.add(OutreachLook(user_id=user, about="面试", text="怎么样？", **look))
    assert may(db, user, at(21, 13) + timedelta(days=700)) is None


@pytest.mark.parametrize("meanwhile", ["writes", "too late"])
async def test_what_changed_while_the_model_thought(db, user, meanwhile):
    says(db, user, at(20, 8))
    thinking, go_on = asyncio.Event(), asyncio.Event()

    class Slow(FakeModel):
        async def stream(self, *args, **kwargs):
            thinking.set()
            await go_on.wait()
            return await super().stream(*args, **kwargs)

    model = Slow()
    model.finds["outreach pick"] = [{"kind": "after", "line": 1, "text": "面试怎么样？"}]
    model.finds["outreach check"] = [SEND]
    began = at(23, 20, 58)
    with clock.moved_to(began):
        work = asyncio.create_task(outreach.chores(kit(db, model))[0].do(user))
        await thinking.wait()
    if meanwhile == "writes":
        says(db, user, began)
    with clock.moved_to(began + timedelta(minutes=0 if meanwhile == "writes" else 3)):
        go_on.set()
        await work
    assert count(db, OutreachLook) == count(db, Notice) == 0


async def test_the_memory_reads_an_answer_with_what_was_asked(db, user):
    says(db, user, at(20, 8))
    assert write(db, user, at(23, 12))
    says(db, user, at(23, 12, 5), "过了，下周二面")
    model = FakeModel()
    model.finds["read notes"] = [{}]
    with clock.moved_to(at(23, 12, 10)):
        chore = memory.domain().chores(kit(db, model))[0]
        for one in await db.run(lambda s: chore.find(s, clock.now())):
            await chore.do(one)
    assert REMARK.text in str(model.judged[-1][1])
