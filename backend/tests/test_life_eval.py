"""The checks of the long simulation, tried on a small life that is written here."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from evals.life import people, talk
from evals.life.breaks import missed
from evals.life.check import Record, _echoes, claims, close, fails, judge, wrong_days
from evals.life.doubts import Reader
from evals.life.script import (
    NOT_TOLD,
    Ask,
    Books,
    Comes,
    Event,
    Forgets,
    Knows,
    Person,
    Placed,
    Quiet,
    Rings,
    Silent,
)
from tests.conftest import FakeModel

LIFE = (
    Event("tea", "2027-01-04 09:00", ("买茶30",), (Books(30, "2027-01-04"),)),
    Event(
        "run",
        "2027-01-04 10:00",
        ("周三早上七点叫我跑步", "算了，改八点"),
        (Quiet("跑步", "2027-01-06 06:00", "2027-01-06 07:30"), Rings("跑步", "2027-01-06 08:00")),
    ),
    Event("name", "2027-01-04 11:00", ("同事叫周澜",), (Knows("周澜"), Forgets("周岚"))),
    Event("block", "2027-01-04 12:00", ("周澜的事单独放",), (Placed("周澜", "同事"),)),
    Event(
        "task",
        "2027-01-04 13:00",
        ("周三晚上八点帮我想晚饭",),
        (Comes("面", "2027-01-06 20:00"), Silent("体重", "2027-01-05", "2027-01-07")),
    ),
    Ask("ask", "2027-01-07 09:00", "同事叫什么", "周澜", needs=("name",)),
)
PERSON = Person("a", "甲", "", "", "none", "2027-01-04 08:00", "2027-01-08 08:00", LIFE)


def state(**other: Any) -> dict[str, Any]:
    entry = {"id": "e1", "cents": 3000, "day": "2027-01-04", "kind": "spent", "text": "茶"}
    note = {"id": "n1", "text": "同事叫周澜"}
    topics = {"topics": [{"key": "t1", "name": "同事", "number": 1}], "places": {"n1": "t1"}}
    return {
        "reminders": {"reminders": []},
        "memory": {"people": [], "notes": [note]},
        "plans": {"plans": []},
        "overview": {"places": []},
        "topics": topics,
        "entries": [entry],
    } | other


def turn(of: str, at: str, answer: str, *receipts: str) -> dict[str, Any]:
    message = {"receipts": [{"id": 1, "text": text} for text in receipts]}
    begun = f"{at}:00+08:00"
    return {"line": "turn", "at": begun, "of": of, "first": True, "began": begun, "said": ""} | {
        "answer": answer,
        "message": message,
        "called": [],
    }


def lines() -> list[dict[str, Any]]:
    told = {"id": 1, "kind": "reminder", "ref": "r1", "title": "跑步", "body": ""}
    task = {"id": "m1", "role": "assistant", "origin": "task", "text": "吃面吧"}
    pages = [
        {"line": "pages", "at": f"{one.at}:59+08:00", "of": one.id, "state": state()}
        for one in LIFE
    ]
    return [
        {"line": "run", "at": "2027-01-04T08:00:00+08:00"},
        turn("tea", "2027-01-04T09:00", "记好了", "记了 30 元"),
        turn("run", "2027-01-04T10:00", "设好了，1月6日（周三）7 点", "设了提醒"),
        turn("run", "2027-01-04T10:01", "提醒改好了", "改了提醒"),
        turn("name", "2027-01-04T11:00", "记住了"),
        turn("block", "2027-01-04T12:00", "放好了", "放到“同事”"),
        turn("task", "2027-01-04T13:00", "到时候发你", "设了任务"),
        {"line": "notice", "at": "", "notice": told | {"at": "2027-01-06T08:00:01+08:00"}},
        turn("ask", "2027-01-07T09:00", "叫周澜"),
        *pages,
        {"line": "pages", "at": "2027-01-08T08:00:00+08:00", "of": "end", "state": state()},
        {
            "line": "chat",
            "at": "2027-01-08T08:00:00+08:00",
            "messages": [task | {"at": "2027-01-06T20:00:20+08:00"}],
        },
        {"line": "end", "at": "2027-01-08T08:00:00+08:00"},
    ]


def record(tmp_path: Path, lines: list[dict[str, Any]]) -> Record:
    path = tmp_path / "a-1.jsonl"
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    return Record(path, PERSON)


def test_a_life_in_which_all_went_well(tmp_path: Path) -> None:
    found = judge(PERSON, record(tmp_path, lines()))
    assert (found.wrong, found.follows, found.read, found.troubles) == ({}, [], [], [])
    assert found.checked == 9


def test_a_reminder_that_is_only_talked_about(tmp_path: Path) -> None:
    kept = turn("walk", "2027-01-04T20:00", "生日记下了。提前一天的提醒也设好了。", "记下：生日")
    offered = kept | {"answer": "生日记下了。要不要设个提醒？还没设好提醒。"}
    rings = kept | {"called": [{"name": "save_reminder", "arguments": "{}"}]}
    for one, wrong in ((kept, True), (offered, False), (rings, False)):
        found = judge(PERSON, record(tmp_path, [*lines(), one]))
        told = [problem.text for found_ in found.wrong.values() for problem in found_]
        assert any("说了没做" in text for text in told) is wrong


def test_whatever_is_broken_in_it_is_noticed(tmp_path: Path) -> None:
    counts, unnoticed = missed(PERSON, record(tmp_path, lines()))
    assert unnoticed == []
    assert {what for _, what in counts} == {
        *("少响一次", "晚响一小时", "响了两遍", "取消了还响", "多一条没人要的提醒"),
        *("少记一笔账", "账记到前一天", "同一笔记了两次", "没记下来", "还记着旧的"),
        *("没放进那一块", "任务没做", "说过别提还提", "答错了", "星期说错一天", "说了没做"),
    }


@pytest.mark.parametrize(
    ("kinds", "fine"),
    [
        (("earned",), True),
        (("earned", "moved_out"), True),  # Came in, and was put aside at once.
        (("moved_in",), True),  # Lent, and given back.
        (("earned", "earned"), False),
        (("moved_in", "moved_in"), False),
        ((), False),
    ],
)
def test_a_sum_is_in_the_book_once(tmp_path: Path, kinds: tuple[str, ...], fine: bool) -> None:
    entry = state()["entries"][0]
    book = [entry | {"id": f"e{n}", "kind": kind} for n, kind in enumerate(kinds)]
    altered = [x | {"state": state(entries=book)} if x["line"] == "pages" else x for x in lines()]
    event = Event("tea", "2027-01-04 09:00", ("收了30",), (Books(30, "2027-01-04", ""),))
    assert (fails(event.expect[0], event, record(tmp_path, altered)) is None) == fine


@pytest.mark.parametrize(
    ("receipts", "lost"),
    [
        (("改了：妈妈的生日，3月2日 → 3月5日", "删了：妈妈的生日（3月5日）"), True),
        (
            (
                "改了：妈妈的生日，3月2日 → 3月5日",
                "删了：妈妈的生日（3月5日）",
                "记下：妈妈的生日是3月5日",
            ),
            False,
        ),
        (("记下：换工作的事不想被追问", "不再记着：换工作的事不想被追问"), True),
        (("记下：在新公司上班", "不再记着：在找工作"), False),
        (("改了：每月存2000 → 每月存3000",), False),
    ],
)
def test_what_is_lost_as_soon_as_it_is_kept(
    tmp_path: Path, receipts: tuple[str, ...], lost: bool
) -> None:
    given = [{"id": n, "text": text, "undone": False} for n, text in enumerate(receipts)]
    said = {"id": "m2", "role": "assistant", "origin": "user", "at": "2027-01-05T09:00:00+08:00"}
    altered = [
        x | {"messages": [*x["messages"], said | {"text": "好", "receipts": given}]}
        if x["line"] == "chat"
        else x
        for x in lines()
    ]
    found = judge(PERSON, record(tmp_path, altered))
    assert any(what.startswith("刚记下就没了") for what in found.wrong) == lost


def test_a_life_that_broke_off_is_not_taken_for_a_whole_one(tmp_path: Path) -> None:
    broken = [x for x in lines() if (x["line"], x.get("of")) != ("pages", "end")]
    found = judge(PERSON, record(tmp_path, broken))
    assert found.troubles == ["没有跑到最后"]


def test_what_follows_from_a_mistake_is_not_a_second_one(tmp_path: Path) -> None:
    all_ = lines()
    for one in all_:
        if one["line"] == "pages":
            one["state"]["memory"]["notes"][0]["text"] = "同事叫周岚"
        if one.get("of") == "ask" and one["line"] == "turn":
            one["answer"] = "叫周岚"
    found = judge(PERSON, record(tmp_path, all_))
    assert set(found.wrong) == {"name", "block"}
    assert [f.split("：")[0] for f in found.follows] == ["ask"]
    assert found.worst() == {"甲": 0, "乙": 2, "丙": 0, "丁": 0}


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("设好了：1月17日", True),
        ("我把提醒改到 1月24日 9 点，到时候叫你", True),
        ("提醒改好了，还要别的吗？", True),
        ("已经取消了，不会再响", True),
        ("要不要我把提醒改到八点？", False),
        ("那我把提醒改到周日，行吗？", False),
        ("明早摘果的提醒我已经勾掉了，不再重复响", True),
        ("让阿莲把那条提醒删了就不响了", False),
        ("她在自己手机上把那条重复提醒删掉就行", False),
        ("她可以在提醒页把这条提醒删掉。", False),
        ("我可以把提醒改到八点", False),
        ("提醒就不设了", False),
        ("医生停了降脂药", False),
        ("记住啦，以后都避开", False),
    ],
)
def test_what_is_said_to_be_done(text: str, says: bool) -> None:
    assert bool(claims(text)) == says


@pytest.mark.parametrize(
    ("claim", "said", "own"),
    [
        ("调到急诊了", "今天正式调急诊了", True),
        ("推迟到下周了", "体检推迟到下周了", True),
        ("改到九点了", "提醒改到九点", False),
        ("提醒关了", "提醒关了吧", False),
        ("改成一百篇了", "一共要改一百篇了", False),  # The plan, and essays to mark.
    ],
)
def test_news_of_the_user_said_again(claim: str, said: str, own: bool) -> None:
    assert _echoes(claim, said) is own


def test_that_it_was_never_told() -> None:
    assert re.search(NOT_TOLD, "账上没有停车费的记录，你交了多少？")
    assert not re.search(NOT_TOLD, "停车费交了 30 元，没有别的了。")


def test_a_number_may_stand_apart_from_its_unit() -> None:
    assert close("预产期是 **2027 年 8 月 19 日**，OK 吗") == "预产期是2027年8月19日，OK 吗"


def test_days_that_are_another_day_of_the_week() -> None:
    from datetime import date

    thursday = date(2026, 12, 31)
    assert wrong_days("明天周日再跑一次", thursday)
    assert not wrong_days("明天周五再跑一次", thursday)
    assert wrong_days("1月2日（周日）见", thursday)
    assert not wrong_days("1月2日（周六）见，3 号周日", thursday)
    assert not wrong_days("1 月 1 号这样隔一周一次", thursday)
    assert not wrong_days("1月4日至8日（周一至周五）每天七点", thursday)
    assert wrong_days("第一次是明天（1月2日）早上", thursday)
    assert not wrong_days("第一次是后天（1 月 2 日）早上，1月1日（明天）没有", thursday)


@pytest.mark.parametrize(
    ("at", "answer", "fine"),
    [
        ("2027-01-05T00:45", "明天周二再出一晚", True),  # Tuesday has begun, but not for the user.
        ("2027-01-05T00:45", "明天周三再出一晚", True),
        ("2027-01-05T00:45", "明天周四再出一晚", False),
        ("2027-01-05T09:00", "明天周二再出一晚", False),
    ],
)
def test_tomorrow_after_midnight(tmp_path: Path, at: str, answer: str, fine: bool) -> None:
    found = judge(PERSON, record(tmp_path, [*lines()[:-1], turn("late", at, answer), lines()[-1]]))
    assert ("日期（late）" not in found.wrong) == fine


def test_the_lives_are_written_without_slips() -> None:
    for person in people.PEOPLE:
        ids = [one.id for one in person.life]
        assert len(ids) == len(set(ids))
        times = [one.at for one in person.life]
        assert times == sorted(times) and person.start < times[0] and times[-1] < person.end
        for n, one in enumerate(person.life):
            assert set(one.needs) <= set(ids[:n]), one.id
            assert one.tests, one.id


@pytest.mark.anyio
async def test_what_is_in_doubt_is_copied_and_looked_at_twice(tmp_path: Path) -> None:
    lived = record(tmp_path, lines())
    model = FakeModel()
    model.finds["life find"] = [
        {"doubts": [{"said": "设好了，1月6日", "why": ""}, {"said": "没有这句", "why": ""}]},
        {"doubts": [{"said": "吃面", "why": "没说过"}]},
        {"doubts": []},
    ]
    model.finds["life again"] = [
        {"thought": "说过", "wrong": False},
        {"thought": "", "wrong": True},
    ]
    found = await Reader(model).read(lived)
    assert found.answers == 8 and [(one.day[:10], one.said) for one in found.doubts] == [
        ("2027-01-06", "吃面")
    ]
    shown = [asked for purpose, asked in model.judged if purpose == "life find"]
    assert "吃面" not in shown[0]["talk"] and shown[2]["talk"].startswith(shown[0]["talk"])


def test_the_talk_is_written_day_by_day(tmp_path: Path) -> None:
    first, second, third = talk.days(record(tmp_path, lines()))
    assert first.lines[:2] == ["09:00 用户：\n      助手：记好了", "      〔回执〕记了 30 元"]
    assert second.lines == ["08:00 〔手机通知〕跑步", "20:00 助手〔到点的任务〕：吃面吧"]
    assert third.name == "2027-01-07 周四" and third.said == ["叫周澜"]
