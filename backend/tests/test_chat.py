"""The chat as a device sees it: against a real server, with a scripted model."""

import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError

from app.accounts import service
from app.accounts.models import User
from app.chat import public, store
from app.chat.models import Message, Turn, TurnEvent
from app.chat.runner import Runner
from app.core.hub import Hub
from app.kernel.domain import Link, Result, Tool
from app.llm.model import ModelError
from tests.conftest import CHINESE, FakeModel, Says, call, written

pytestmark = pytest.mark.anyio


class Look(BaseModel):
    what: str


class Shelf:
    """A tool that counts how often it really ran."""

    def __init__(self, fail=False, hold: asyncio.Event | None = None) -> None:
        self.ran: list[str] = []
        self.fail, self.hold = fail, hold

    async def run(self, _, look: Look) -> Result:
        self.ran.append(look.what)
        if self.hold and look.what == "慢":
            await self.hold.wait()
        if self.fail:
            raise RuntimeError("secret detail")
        return Result(
            {"found": look.what}, note="1 个结果", links=(Link("页", "https://a.example"),)
        )

    def tool(self) -> Tool:
        return Tool(
            "look", "看看", Look, "查资料", lambda look: look.what, run=self.run, changes=False
        )


async def test_an_answer_arrives_in_pieces_and_stays(serve):
    async with serve(FakeModel(Says("你好，今天想聊什么？"))) as device:
        events = await device.ask("在吗")
        assert [e["label"] for e in events if e["kind"] == "status"] == [
            "正在看之前的对话",
            "正在思考",
            "正在写回复",
        ]
        assert written(events[:-1]) == "你好，今天想聊什么？"
        assert events[-1]["message"]["text"] == "你好，今天想聊什么？"
        chat = await device.chat()
        assert [(m["role"], m["text"]) for m in chat["messages"]] == [
            ("user", "在吗"),
            ("assistant", "你好，今天想聊什么？"),
        ]
        assert chat["messages"][0]["turn"]["status"] == "done"
        assert chat["more"] is False


async def test_steps_come_from_what_was_done(serve):
    shelf = Shelf()
    model = FakeModel(
        Says("我查一下。", call("look", {"what": "菜馆"}), call("look", {"what": "地铁"})),
        Says("去这家。"),
    )
    async with serve(model, [shelf.tool()]) as device:
        events = await device.ask("周六去哪吃")
        labels = [e["label"] for e in events if e["kind"] == "status"]
        assert "正在查资料：菜馆，还有 1 项" in labels
        steps = [e for e in events if e["kind"] == "step"]
        assert {(s["verb"], s["about"], s["ok"], s["note"]) for s in steps} == {
            ("查资料", "菜馆", True, "1 个结果"),
            ("查资料", "地铁", True, "1 个结果"),
        }
        assert steps[0]["links"] == [{"title": "页", "url": "https://a.example"}]
        # What was said before the tools is part of the answer, never replaced.
        assert written(events[:-1]) == written(events) == "我查一下。\n\n去这家。"
        answer = (await device.chat())["messages"][1]
        assert {s["about"] for s in answer["steps"]} == {"菜馆", "地铁"}
        results = {m["content"] for m in model.asked[1] if m["role"] == "tool"}
        assert results == {'{"found": "菜馆"}', '{"found": "地铁"}'}


async def test_a_failed_step_is_shown_as_failed(serve):
    model = FakeModel(Says("", call("look", {"what": "菜馆"})), Says("没查到。"))
    async with serve(model, [Shelf(fail=True).tool()]) as device:
        step = next(e for e in await device.ask("查一下") if e["kind"] == "step")
        assert (step["ok"], step["note"]) == (False, "没有成功")
        assert "secret" not in str(model.asked[1])


async def test_calls_that_make_no_sense_are_no_steps(serve):
    shelf = Shelf()
    model = FakeModel(
        Says("", call("look", {"wrong": 1}), call("look", "not json"), call("nothing", {})),
        Says("好。"),
    )
    async with serve(model, [shelf.tool()]) as device:
        events = await device.ask("查一下")
        assert not [e for e in events if e["kind"] == "step"]
        assert events[-1]["kind"] == "done" and shelf.ran == []
        assert sum(m["role"] == "tool" for m in model.asked[1]) == 3


@pytest.mark.parametrize(
    ("first", "then", "whole"),
    [
        (
            "好，那就不记。工资卡余额已经更新成 21,000 元了。",
            "好了，工资卡余额已更新为 21,000 元；那笔差额就不记了。",
            "好了，工资卡余额已更新为 21,000 元；那笔差额就不记了。",
        ),
        (
            "我先查一下这个月的账。",
            "这个月到现在支出 232 元，主要是加气。",
            "我先查一下这个月的账。\n\n这个月到现在支出 232 元，主要是加气。",
        ),
        ("好。", "好。", "好。"),
    ],
)
async def test_an_answer_given_twice_is_said_once(serve, first, then, whole):
    shelf = Shelf()
    model = FakeModel(Says(first, call("look", {"what": "账"})), Says(then))
    async with serve(model, [shelf.tool()]) as device:
        events = await device.ask("看看")
        assert events[-1]["message"]["text"] == whole


async def test_the_model_has_to_answer_in_the_end(serve):
    shelf = Shelf()
    script = [Says("", call("look", {"what": str(i)})) for i in range(7)]
    model = FakeModel(*script, Says("就这些。"))
    async with serve(model, [shelf.tool()]) as device:
        assert written(await device.ask("查")) == "就这些。"
        assert model.may_call == [True] * 7 + [False]
        # And it is told so: it wrote its calls into the answer when it was only not let.
        told = ["不能再查" in str(asked[-1]["content"]) for asked in model.asked]
        assert told == [False] * 7 + [True]


async def test_a_call_that_breaks_off_is_repeated_from_its_start(serve):
    cut = Says("这句话会断掉，后面没有了", error=ModelError("cut", again=True))
    async with serve(FakeModel(cut, Says("完整的一句。"))) as device:
        events = await device.ask("在吗")
        assert "模型没有回应，正在重试（第 2 次）" in [e.get("label") for e in events]
        assert written(events[:-1]) == "完整的一句。"


async def test_thinking_aloud_is_written_again(serve):
    shelf = Shelf()
    aloud = "这周跑了 3 次：周二和周三？Hmm—don't invent days. Just say 3/3."
    model = FakeModel(
        Says("我看一下。", call("look", {"what": "跑步"})), Says(aloud), Says("够了。")
    )
    async with serve(model, [shelf.tool()]) as device:
        events = await device.ask("跑够了吗")
        assert "写乱了，正在重写（第 2 次）" in [e.get("label") for e in events]
        assert written(events[:-1]) == "我看一下。\n\n够了。"
        assert events[-1]["message"]["text"] == "我看一下。\n\n够了。"


async def test_an_answer_that_could_not_be_written_again_is_kept(serve):
    """It took the tries that were left, and a good answer was lost with them."""
    note = "贴在冰箱上：Keep short, 就写这句。"
    down = ModelError("down", again=True)
    for script in ([Says(note), down, down], [Says(note), ModelError("no", again=False)]):
        async with serve(FakeModel(*script)) as device:
            events = await device.ask("写个英文便条")
            assert events[-1]["message"]["text"] == written(events[:-1]) == note


@pytest.mark.parametrize(
    ("text", "again"),
    [
        ("不客气可以说 Don't mention it。", False),
        ("周三Hmm—再想想。", True),
        ("一共3次Just say 3/3。", True),
        ("Just say yes, and don't repeat it.", False),
    ],
)
async def test_when_it_talks_to_itself(serve, text, again):
    async with serve(FakeModel(Says(text), Says("好。"))) as device:
        assert (await device.ask("怎么说"))[-1]["message"]["text"] == ("好。" if again else text)


async def test_what_the_user_wants_in_english_gets_through(serve):
    note = "贴在冰箱上：Keep short, 就写 Don't say a word."
    model = FakeModel(Says(note), Says(note))
    async with serve(model) as device:
        assert written((await device.ask("写个英文便条"))[:-1]) == note
        assert len(model.asked) == 2  # Once more, and not again and again.


async def test_a_failure_can_be_tried_again(serve):
    down = [ModelError("down", again=True)] * 3
    async with serve(FakeModel(*down, Says("回来了。"))) as device:
        message = await device.say("在吗")
        events = await device.events(message)
        assert (events[-1]["kind"], events[-1]["error"]) == ("failed", "model")
        asked = (await device.chat())["messages"][0]
        assert asked["turn"]["status"] == "failed"
        url = f"/api/turns/{message['turn']['id']}/retry"
        assert (await device.http.post(url)).status_code == 202
        # A device that saw the failure, and one that only opens the page now.
        for after in (events[-1]["seq"], 0):
            again = await device.events(message, after)
            assert "failed" not in [e["kind"] for e in again]
            assert written(again) == "回来了。"
        assert (await device.http.post(url)).status_code == 409


async def test_a_model_used_up_says_when_it_is_back(serve):
    used_up = ModelError("HTTP 429", again=False, back_in=timedelta(hours=2))
    model = FakeModel(used_up, Says("回来了。"))
    async with serve(model) as device:
        message = await device.say("在吗")
        last = (await device.events(message))[-1]
        assert (last["kind"], last["error"]) == ("failed", "model")
        assert len(model.asked) == 1  # No use to try it again right away.
        turn = (await device.chat())["messages"][0]["turn"]
        assert turn["until"] == last["until"]
        away = datetime.fromisoformat(turn["until"]) - datetime.now(UTC)
        assert timedelta(minutes=119) < away <= timedelta(minutes=121)
        assert datetime.fromisoformat(turn["until"]).second == 0  # It is shown without them.
        # Tried earlier all the same, it does not wait until then.
        url = f"/api/turns/{message['turn']['id']}/retry"
        assert (await device.http.post(url)).status_code == 202
        assert written(await device.events(message, last["seq"])) == "回来了。"
        assert (await device.chat())["messages"][0]["turn"]["until"] is None


async def test_a_second_try_shows_the_steps_of_the_first(serve):
    shelf = Shelf()
    model = FakeModel(
        Says("", call("look", {"what": "菜馆"})),
        *[ModelError("down", again=True)] * 3,
        Says("好。"),
    )
    async with serve(model, [shelf.tool()]) as device:
        message = await device.say("去哪吃")
        assert (await device.events(message))[-1]["kind"] == "failed"
        await device.http.post(f"/api/turns/{message['turn']['id']}/retry")
        events = await device.events(message)
        assert events[-1]["message"]["text"] == "好。"
        assert [s["about"] for s in events[-1]["message"]["steps"]] == ["菜馆"]
        assert shelf.ran == ["菜馆"]


async def test_an_answer_cut_off_by_its_length_says_so(serve):
    async with serve(FakeModel(Says("从前有座山", finish="length"))) as device:
        text = (await device.ask("讲个长故事"))[-1]["message"]["text"]
        assert text.startswith("从前有座山\n\n（太长了")


@pytest.mark.parametrize(
    ("name", "times"), [("take_next", 2), ("add_event", 2), ("finish", 1), ("fail", 2)]
)
async def test_a_database_that_fails_for_a_moment_leaves_nothing_hanging(
    serve, monkeypatch, name, times
):
    real, left = getattr(store, name), [times]

    def broken(*args, **more):
        if left[0]:
            left[0] -= 1
            raise OperationalError("", {}, Exception("gone"))
        return real(*args, **more)

    model = FakeModel(ModelError("no", again=False)) if name == "fail" else FakeModel()
    async with serve(model) as device:
        monkeypatch.setattr(store, name, broken)
        last = (await device.ask("在吗"))[-1]
        assert left == [0]
        assert last["kind"] == ("done" if name == "take_next" else "failed")


async def test_a_refused_call_is_not_repeated(serve):
    model = FakeModel(ModelError("HTTP 400", again=False))
    async with serve(model) as device:
        assert (await device.ask("在吗"))[-1]["error"] == "refused"
        assert len(model.asked) == 1


async def test_a_lost_connection_misses_nothing(serve):
    hold = asyncio.Event()
    async with serve(FakeModel(Says("前半句，后半句。", hold=hold))) as device:
        message = await device.say("在吗")
        before = await device.events(message, until=lambda e: e["kind"] == "text")
        assert written(before) == "前半句，"
        hold.set()
        after = await device.events(message, before[-1]["seq"])
        assert min(e["seq"] for e in after) > before[-1]["seq"]
        assert written(before + after) == "前半句，后半句。"
        # Opened once it is all over: just the result.
        assert [e["kind"] for e in await device.events(message)] == ["done"]


async def test_leaving_does_not_stop_the_work(serve):
    async with serve(FakeModel(Says("写完了。"))) as device:
        await device.say("在吗")
        for _ in range(200):
            if len((await device.chat())["messages"]) == 2:
                break
            await asyncio.sleep(0.02)
        assert (await device.chat())["messages"][1]["text"] == "写完了。"


async def test_a_restart_goes_on_without_repeating_finished_steps(serve, db):
    shelf = Shelf(hold=asyncio.Event())  # never set: one of the two calls hangs
    both = call("look", {"what": "快"}), call("look", {"what": "慢"})
    async with serve(FakeModel(Says("先查一下。", *both)), [shelf.tool()]) as device:
        message = await device.say("帮我查")
        seen = await device.events(message, until=lambda e: e["kind"] == "step")
        assert sorted(shelf.ran) == ["快", "慢"]
    with db.begin() as session:
        assert session.scalar(select(Turn.status)) == "running"

    second_shelf, second = Shelf(), FakeModel(Says("查好了。"))
    async with serve(second, [second_shelf.tool()]) as device:
        rest = await device.events(message, seen[-1]["seq"])
        assert second_shelf.ran == ["慢"]
        whole = "先查一下。\n\n查好了。"
        assert written((seen + rest)[:-1]) == written(rest) == whole
        chat = (await device.chat())["messages"]
        assert [m["text"] for m in chat] == ["帮我查", whole]
        assert [s["about"] for s in chat[1]["steps"]] == ["快", "慢"]
        assert sum(m["role"] == "tool" for m in second.asked[0]) == 2


async def test_a_sentence_cut_off_by_a_restart_is_written_anew(serve):
    hold = asyncio.Event()  # never set
    async with serve(FakeModel(Says("写到一半就停在这里", hold=hold))) as device:
        message = await device.say("在吗")
        seen = await device.events(message, until=lambda e: e["kind"] == "text")
        assert written(seen)
    async with serve(FakeModel(Says("完整的回答。"))) as device:
        rest = await device.events(message, seen[-1]["seq"])
        assert written((seen + rest)[:-1]) == "完整的回答。"


async def test_a_message_waiting_at_a_restart_is_answered(serve, db):
    hold = asyncio.Event()
    async with serve(FakeModel(Says("写到一半就停", hold=hold))) as device:
        one = await device.say("第一条")
        await device.say("第二条")
        await device.events(one, until=lambda e: e["kind"] == "text")
    async with serve(FakeModel(Says("答一。"), Says("答二。"))) as device:
        assert written(await device.events(one)) == "答一。"
        await asyncio.sleep(0.3)
        texts = [m["text"] for m in (await device.chat())["messages"]]
        assert texts == ["第一条", "答一。", "第二条", "答二。"]


async def test_messages_sent_meanwhile_wait_their_turn(serve):
    hold = asyncio.Event()
    model = FakeModel(Says("第一个回答。", hold=hold), Says("第二个回答。"))
    async with serve(model) as device:
        one = await device.say("第一条")
        await device.events(one, until=lambda e: e["kind"] == "text")
        two = await device.say("第二条")
        hold.set()
        assert written(await device.events(two)) == "第二个回答。"
        read = [
            [m["content"].split("\n")[-1] for m in asked if m["role"] != "system"]
            for asked in model.asked
        ]
        assert read == [["第一条"], ["第一条", "第一个回答。", "第二条"]]
        texts = [m["text"] for m in (await device.chat())["messages"]]
        assert texts == ["第一条", "第一个回答。", "第二条", "第二个回答。"]


async def test_sending_the_same_message_twice_changes_nothing(serve, db):
    async with serve(FakeModel()) as device:
        id = uuid4()
        first, second = await asyncio.gather(device.say("在吗", id), device.say("在吗", id))
        assert first["id"] == second["id"] and first["turn"]["id"] == second["turn"]["id"]
        await device.events(first)
        with db.begin() as session:
            assert len(session.scalars(select(Message)).all()) == 2


async def test_many_messages_at_once_are_all_answered(serve):
    async with serve(FakeModel()) as device:
        sent = await asyncio.gather(*(device.say(f"第{i}条") for i in range(8)))
        await asyncio.gather(*(device.events(m) for m in sent))
        assert len((await device.chat())["messages"]) == 16


async def test_the_chat_is_read_page_by_page(serve):
    async with serve(FakeModel()) as device:
        for i in range(4):
            await device.ask(f"第{i}条")
        pages, before = [], None
        while True:
            page = await device.chat(limit=3, **({"before": before} if before else {}))
            pages = page["messages"] + pages
            if not page["more"]:
                break
            before = "-".join(map(str, page["messages"][0]["place"]))
        assert [m["text"] for m in pages] == [t for i in range(4) for t in (f"第{i}条", "好的。")]


async def test_a_chat_is_its_users_own(serve):
    async with serve(FakeModel()) as mine:
        message = await mine.say("我的秘密")
        await mine.events(message)
        token = mine.http.headers["Authorization"]
        async with serve(FakeModel(), name="小周") as other:
            assert (await other.chat())["messages"] == []
            turn = f"/api/turns/{message['turn']['id']}"
            assert (await other.http.get(f"{turn}/events")).status_code == 404
            assert (await other.http.post(f"{turn}/retry")).status_code == 409
        assert token


async def test_only_the_last_event_is_kept(serve, db):
    async with serve(FakeModel(Says("一段比较长的回答，分好几次写出来。"))) as device:
        await device.ask("在吗")
    with db.begin() as session:
        assert [e.kind for e in session.scalars(select(TurnEvent))] == ["done"]


async def test_what_the_user_reads_is_chinese(serve):
    model = FakeModel(
        ModelError("x", again=True), Says("", call("look", {"what": "书"})), Says("好")
    )
    async with serve(model, [Shelf().tool()]) as device:
        labels = [e["label"] for e in await device.ask("查") if e["kind"] == "status"]
        assert labels and all(CHINESE.search(label) for label in labels)


# --- turns nobody asked for ---


def begin_task(db, name="小林", key="task:1"):
    with db.begin() as session:
        user = session.scalar(select(User.id).where(User.name == name))
        session.add(Turn(user_id=user, origin="task", key=key, instruction="写今天的早报"))


async def test_a_task_is_done_next_to_a_question(serve, db):
    slow = asyncio.Event()
    model = FakeModel(Says("问题的回答。", hold=slow), Says("早报在这里。"), Says("好。"))
    async with serve(model) as device:
        question = await device.say("在吗")
        await device.events(question, until=lambda e: e["kind"] == "text")
        begin_task(db)
        async with asyncio.timeout(8):
            while len(chat := (await device.chat())["messages"]) < 2:
                await asyncio.sleep(0.05)
        assert [m["text"] for m in chat] == ["在吗", "早报在这里。"]
        assert chat[1]["origin"] == "task"
        # The open question is not for the task to answer, and it is no word of the user.
        sent = model.asked[1]
        assert "写今天的早报" in sent[-1]["content"] and "不是对方刚说的话" in sent[-1]["content"]
        assert not any("在吗" in m["content"] for m in sent)
        slow.set()
        await device.events(question)
        await device.ask("谢谢")
        assert [m["text"] for m in (await device.chat())["messages"]] == [
            "在吗",
            "问题的回答。",
            "早报在这里。",
            "谢谢",
            "好。",
        ]
        assert "早报在这里。" in [m["content"] for m in model.asked[-1]]


def test_exchanges_are_read_once_in_the_order_they_ended(db):
    with db.begin() as session:
        user = service.add_user(session, "小林").id
        first = store.say(session, user, uuid4(), "一")[1].id
        store.say(session, user, uuid4(), "二")
        session.add(Turn(user_id=user, origin="task", key="t", instruction="早报"))

    def end(answers, text):
        with db.begin() as session:
            work = store.take_next(session, user, answers, 10)
        with db.begin() as session:
            if text:
                store.finish(session, work, 9, text)
            else:
                store.fail(session, work, 9, "model", start_over=False)

    def read(after):
        with db.begin() as session:
            found = public.exchanges(session, user, after=after, limit=10)
            return [(e.question, e.answer) for e in found], found[-1].number if found else after

    end(False, "早报")
    seen, place = read(0)
    assert seen == [(None, "早报")]
    end(True, None)
    seen, place = read(place)
    assert seen == [("一", None)]
    end(True, "二的回答")
    seen, place = read(place)
    assert seen == [("二", "二的回答")]
    with db.begin() as session:
        store.retry(session, user, first)
    end(True, "一的回答")
    assert read(place)[0] == []


async def test_a_turn_taken_over_elsewhere_changes_nothing(serve, db):
    hold = asyncio.Event()
    async with serve(FakeModel(Says("旧的回答。", hold=hold))) as device:
        question = await device.say("在吗")
        await device.events(question, until=lambda e: e["kind"] == "text")
        with db.begin() as session:
            session.execute(update(Turn).values(attempts=Turn.attempts + 1))
        hold.set()
        await asyncio.sleep(0.3)
        assert [m["text"] for m in (await device.chat())["messages"]] == ["在吗"]


async def test_a_turn_that_keeps_stopping_the_server_is_given_up(serve, db):
    async with serve(FakeModel()) as device:
        await device.ask("在吗")
    with db.begin() as session:
        user = session.scalar(select(User.id))
        turn = store.say(session, user, uuid4(), "坏的")[1]
        turn.status, turn.attempts = "running", store.MOST_ATTEMPTS
    async with serve(FakeModel()) as device:
        for _ in range(100):  # The server looks at what was left right after it has started.
            turn = (await device.chat())["messages"][-1]["turn"]
            if turn["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert (turn["status"], turn["error"]) == ("failed", "internal")


async def test_a_database_away_at_the_start_is_waited_for(serve, monkeypatch):
    put_back, times = store.put_back, []

    def broken(session):
        times.append(1)
        if len(times) < 3:
            raise OperationalError("put_back", {}, Exception("gone"))
        put_back(session)

    monkeypatch.setattr(store, "put_back", broken)
    async with serve(FakeModel(Says("在。"))) as device:
        assert (await device.ask("在吗"))[-1]["message"]["text"] == "在。"


async def test_a_lost_lock_stops_the_server(serve, db, monkeypatch):
    lost = asyncio.Event()
    monkeypatch.setattr("app.chat.runner.LOOK_EVERY", 0.05)
    monkeypatch.setattr("app.chat.runner._lock_lost", lost.set)
    async with serve(FakeModel()) as device:
        await device.ask("在吗")
        with db.begin() as session:
            session.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory' "
                    "AND pid <> pg_backend_pid() AND database = "
                    "(SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            )
        async with asyncio.timeout(5):
            await lost.wait()


async def test_a_model_that_calls_when_it_must_answer(serve, monkeypatch):
    monkeypatch.setattr("app.chat.engine.MAX_ROUNDS", 2)
    look = call("look", {"what": "a"})
    model = FakeModel(Says("", look), Says("就这些。", call("look", {"what": "b"})))
    shelf = Shelf()
    async with serve(model, [shelf.tool()]) as device:
        assert (await device.ask("查"))[-1]["message"]["text"] == "就这些。"


async def test_a_server_stopped_while_starting_holds_nothing(db):
    """The next one could not start: only one at a time does the work."""
    taking = threading.Event()

    class Slow(Runner):
        def _take_lock(self) -> bool:
            taking.set()
            time.sleep(0.1)
            return super()._take_lock()

    first = Slow(db, Hub(), FakeModel(), ())
    first.start()
    await asyncio.to_thread(taking.wait)
    await first.stop()
    second = Runner(db, Hub(), FakeModel(), ())
    second.start()
    async with asyncio.timeout(8):
        await second.ready.wait()
    await second.stop()
