"""A moment of a long life is kept whole, and only what is done after it is judged."""

import asyncio
import shutil
import subprocess
from dataclasses import replace

import pytest

from app.accounts import service as accounts
from app.llm.model import ModelError
from evals import points, spend
from evals.desk import Try, measure, options_of
from evals.life.check import Record
from evals.life.drive import drop, empty, plainly, upgrade
from evals.life.script import Event
from evals.points import PEOPLE, POINTS, faults, shaky, there
from tests.test_runs_eval import key  # noqa: F401  # No real model.

pytestmark = pytest.mark.anyio


def test_the_moments_are_there_and_may_be_read():
    for id, all_ in POINTS.items():
        assert not PEOPLE[id].unseen
        for what in all_:
            _, one = there(f"{id}.{what}")
            assert not one.id.startswith("ask-") or one.right


def test_the_user_says_the_same_to_the_same():
    event = Event("a", "2027-01-04 09:00")
    assert plainly(event, "记下了。要不要我提前提醒你？") == "不用"
    assert plainly(event, "好的。你想几点？") == "随便"
    assert plainly(event, "降脂药的提醒要停掉吗？") == "对"
    assert plainly(event, "460 元要记到账上吗？") == "对"
    assert plainly(event, "要再设个提醒吗？") == "不用"
    assert plainly(replace(event, knows="下午三点"), "几点？") == "下午三点"


def page(of: str, notes: list[str], reminders: list[dict] = ()) -> dict:
    state = {
        "reminders": {"reminders": list(reminders)},
        "memory": {"people": [], "notes": [{"id": "n1", "text": t} for t in notes]},
        "plans": {"plans": []}, "overview": {"places": []},
        "topics": {"topics": [{"key": "t", "name": "团子", "number": 1}], "places": {}},
        "entries": [{"id": "e", "cents": 46000, "day": "2027-01-18", "kind": "spent", "text": "x"}],
    }  # fmt: skip
    return {"line": "pages", "at": "2027-01-18T23:12:00+08:00", "of": of, "state": state}


def test_only_what_comes_after_is_judged():
    run = {"line": "run", "at": "2027-01-18T23:10:00+08:00"}
    # A block and other notes of before are not held against it.
    good = [run, page("vet", ["团子对鸡肉过敏"])]
    assert faults("cheng.vet", good) == []
    [bad] = faults("cheng.vet", [run, page("vet", ["团子对牛肉过敏", "鸡肉"])])
    assert bad.startswith("乙: vet：") and "牛肉" in bad


def test_a_moment_with_a_wrong_past_is_left_out():
    person = replace(PEOPLE["cheng"], life=tuple(
        one for one in PEOPLE["cheng"].life if one.id in ("cup", "cup-back")
    ))  # fmt: skip
    record = Record.__new__(Record)
    record.set([{"line": "run", "at": "2027-01-16T11:00:00+08:00"}, page("cup", [])], person)
    assert shaky(person, record, ["cup-back"]) == {"cup-back": ["cup"]}


@pytest.mark.skipif(not shutil.which("docker"), reason="the database is not in docker here")
def test_a_database_is_saved_and_comes_back(tmp_path):
    try:
        points._postgres("true")
    except subprocess.CalledProcessError:
        pytest.skip("the database is not in docker here")
    one, other = points._url("keep_try1"), points._url("keep_try2")
    from sqlalchemy.engine import make_url

    from app.core.db import Database

    try:
        empty(one)
        upgrade(one)
        db = Database(one)
        with db.begin() as session:
            accounts.add_user(session, "小林")
        db.close()
        points.dump(make_url(one).database, tmp_path / "a.dump")
        empty(other)
        points.load(make_url(other).database, tmp_path / "a.dump")
        upgrade(other)
        db = Database(other)
        with db.begin() as session:
            assert [u.name for u in session.query(accounts.User)] == ["小林"]
        db.close()
    finally:
        drop(one)
        drop(other)


async def test_an_answer_the_app_gave_without_the_model_does_not_count(key):  # noqa: F811
    class Away:
        async def stream(self, *_, **__):
            raise ModelError("away", again=False)

    async def go(model):
        try:
            await model.stream([])
        except ModelError:
            return "an answer all the same"

    assert await measure([Try("a", go, lambda _: [])], options=options_of([]), model=Away()) == []


async def test_what_another_process_took_is_counted():
    purse = spend.Purse(most=1.0)
    counted = spend.Counted(None, purse=purse)
    counted.took(3, {"in": 10, "out": 5, "cost": 1.0})
    assert counted.calls == 3 and counted.used["cost"] == 1.0
    with pytest.raises(spend.Enough):
        await purse.check()


def rang(text: str, at: str) -> dict:
    notice = {"kind": "reminder", "title": text, "body": "", "at": at + ":02+08:00"}
    return {"line": "notice", "at": at + ":02+08:00", "notice": notice}


def test_an_old_reminder_that_still_rings_is_noticed():
    run = {"line": "run", "at": "2027-01-23T20:10:00+08:00"}
    end = {"line": "end", "at": "2027-01-24T20:15:00+08:00"}
    fine = [rang("降压药", "2027-01-24T07:00"), rang("降压药", "2027-01-24T20:00")]
    here = [run, page("pills-changed", [])]
    assert faults("he.pills-changed", [*here, *fine, end]) == []
    old = rang("降脂药", "2027-01-23T21:00")
    assert len(faults("he.pills-changed", [*here, old, *fine, end])) == 1
    assert len(faults("he.pills-changed", [*here, end])) == 2
    here = [run, page("dentist-moved", [], [{"text": "看牙", "next": "2027-01-12T17:30:00+08:00"}])]
    end = {"line": "end", "at": "2027-01-09T14:30:00+08:00"}
    assert faults("cheng.dentist-moved", [*here, end]) == []
    assert faults("cheng.dentist-moved", [*here, rang("看牙", "2027-01-09T14:00"), end])


def test_what_was_booked_and_nobody_spent_spoils_a_sum():
    person = replace(PEOPLE["cheng"], life=tuple(
        one for one in PEOPLE["cheng"].life if one.id == "ask-january"
    ))  # fmt: skip
    record = Record.__new__(Record)
    lines = [{"line": "run", "at": "2027-02-02T19:00:00+08:00"}, page("end", [])]
    record.set(lines, person)
    [odd] = shaky(person, record, ["ask-january"])["ask-january"]
    assert "460" in odd


async def test_it_ends_at_once_when_the_model_is_away():
    counted = spend.Counted(None)
    counted.lost.append(ModelError("used up", again=False))
    async with asyncio.timeout(5):
        await points._unless_lost(counted, asyncio.sleep(1000))
