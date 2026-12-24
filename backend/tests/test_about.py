"""What the page about the user is made of: where notes are shown, and the portrait."""

import asyncio
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.accounts import service as accounts
from app.core import clock
from app.core.db import lock_user
from app.core.errors import NotDone
from app.core.hub import Hub
from app.domains.memory import notes, people, portrait, sorter
from app.domains.memory.domain import domain
from app.domains.memory.models import Portrait
from app.kernel import changes
from app.kernel.domain import Kit
from app.llm.model import ModelError
from tests.conftest import FakeModel

pytestmark = pytest.mark.anyio
TODAY = date(2026, 12, 23)


@pytest.fixture
def user(db):
    with db.begin() as session:
        return accounts.add_user(session, "小林").id


def add(session, user, text, **more):
    more.setdefault("said_at", clock.now())
    return notes.add(session, user, None, text, **more)


async def until(true, seconds=5):
    async with asyncio.timeout(seconds):
        while not (found := true()):
            await asyncio.sleep(0.03)
    return found


# --- topics ---


def placed(session, user):
    """What is shown where, and who put it there."""
    rows = notes.current(session, user, TODAY)
    return {note.text: (note.topic, note.sorted_by) for note in rows}


def test_a_changed_note_stays_where_the_user_put_it(db, user):
    with db.begin() as session:
        lock_user(session, user)
        add(session, user, "每天跑步")
        [note] = notes.current(session, user, TODAY)
        notes.move(note, "health")
        add(session, user, "每天游泳", replaces=note)
        assert placed(session, user) == {"每天游泳": ("health", "user")}
        # Put there by the model, it is looked at again, and stays there until then.
        [note] = notes.current(session, user, TODAY)
        note.sorted_by = "model"
        add(session, user, "在泳池上班", replaces=note)
        assert placed(session, user) == {"在泳池上班": ("health", None)}


def test_taking_back_a_change_keeps_what_was_moved_since(db, user):
    with db.begin() as session:
        lock_user(session, user)
        add(session, user, "每月存 2000")
        [note] = notes.current(session, user, TODAY)
        change = add(session, user, "每月存 3000", replaces=note)
        [note] = notes.current(session, user, TODAY)
        notes.move(note, "money")
        changes.undo(session, user, change.id, domain().undo)
        assert placed(session, user) == {"每月存 2000": ("money", "user")}


def test_only_notes_about_the_user_are_moved_and_only_to_what_there_is(db, user):
    with db.begin() as session:
        lock_user(session, user)
        people.introduce(session, user, None, "阿青", "老婆")
        add(session, user, "在学游泳", about="阿青")
        add(session, user, "不吃香菜")
        hers, own = notes.current(session, user, TODAY)
        with pytest.raises(NotDone):
            notes.move(hers, "health")
        with pytest.raises(NotDone):
            notes.move(own, "people")


def apart(chores):
    """Only these, and often."""

    def often(kit):
        return [replace(chore, every=0.05) for chore in chores(kit)]

    return replace(domain(), chores=often)


async def test_notes_are_sorted_once_however_the_model_answers(serve, db):
    model = FakeModel()
    answer = {"notes": [{"id": 1, "topic": "health"}, {"id": 2, "topic": "work"}, {"id": 9}]}
    model.finds["sort notes"] = [answer]
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        lock_user(session, user)
        people.introduce(session, user, None, "阿青", "老婆")
        add(session, user, "在学游泳", about="阿青")
        for text in ("不吃香菜", "在银行上班", "喜欢爬山"):
            add(session, user, text)
    async with serve(model, [apart(sorter.chores)]) as device:

        def done():
            with db.begin() as session:
                found = placed(session, user)
            return found if found["喜欢爬山"][1] else None

        assert await until(done) == {
            "在学游泳": (None, None),  # Shown with her.
            "不吃香菜": ("health", "model"),
            "在银行上班": (None, "model"),
            "喜欢爬山": (None, "model"),
        }
        await asyncio.sleep(0.2)
        assert [purpose for purpose, _ in model.judged] == ["sort notes"]
        page = (await device.http.get("/api/memory")).json()
        # All in one list, as the app on the phone expects them.
        assert {note["text"]: note["topic"] for note in page["notes"]} == {
            "不吃香菜": "health",
            "在银行上班": None,
            "喜欢爬山": None,
        }
        assert [topic["key"] for topic in page["topics"]] == ["money", "health"]
        # The user has the last word.
        url = f"/api/memory/notes/{page['notes'][0]['id']}"
        assert (await device.http.patch(url, json={"topic": "money"})).status_code == 200
        assert (await device.http.patch(url, json={"topic": "t12"})).status_code == 409
        with db.begin() as session:
            assert ("money", "user") in placed(session, user).values()


@pytest.mark.parametrize("its_own", [True, False])
async def test_what_the_model_refuses_to_sort_is_not_asked_for_ever(serve, db, its_own):
    model = FakeModel()
    model.finds["sort notes"] = [ModelError("no", again=False, its_own=its_own)]
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        lock_user(session, user)
        add(session, user, "不吃香菜")
    async with serve(model, [apart(sorter.chores)]):
        await until(lambda: model.judged)
        await asyncio.sleep(0.2)
        assert len(model.judged) == 1
        with db.begin() as session:
            # A model that is away is asked again later, with longer and longer pauses.
            assert placed(session, user)["不吃香菜"] == (None, "model" if its_own else None)


async def test_a_reworded_note_stays_where_it_was_when_the_model_says_nothing(db, user):
    model = FakeModel()
    [chore] = sorter.chores(Kit(db, Hub(), model, None, None))
    refused = ModelError("no", again=False, its_own=True)
    for answer in ({"notes": []}, refused):
        model.finds["sort notes"] = [answer]
        with db.begin() as session:
            lock_user(session, user)
            add(session, user, "每天跑步")
            note = notes.current(session, user, TODAY)[-1]
            note.topic, note.sorted_by = "health", "model"
            add(session, user, "每天游泳", replaces=note)
        await chore.do(user)
        with db.begin() as session:
            assert placed(session, user) == {"每天游泳": ("health", "model")}
            for note in notes.current(session, user, TODAY):
                note.ended_at = clock.now()


async def test_moved_while_the_model_was_thinking(db, user):
    with db.begin() as session:
        lock_user(session, user)
        add(session, user, "不吃香菜")
        add(session, user, "想早睡")

    class Slow(FakeModel):
        async def stream(self, *args, **more):
            with db.begin() as session:
                first, second = notes.current(session, user, TODAY)
                notes.move(first, None)
                notes.end(session, user, None, second)
            return await super().stream(*args, **more)

    model = Slow()
    model.finds["sort notes"] = [
        {"notes": [{"id": 1, "topic": "health"}, {"id": 2, "topic": "health"}]}
    ]
    [chore] = sorter.chores(Kit(db, Hub(), model, None, None))
    await chore.do(user)
    with db.begin() as session:
        assert placed(session, user) == {"不吃香菜": (None, "user")}
        assert not chore.find(session, clock.now())


# --- the portrait ---


def sentences(*found):
    return {"sentences": [{"text": text, "notes": list(ids)} for text, ids in found]}


async def test_the_portrait_says_only_what_still_holds(serve, db):
    model = FakeModel()
    model.finds["portrait"] = [
        sentences(
            ("你在银行上班。", [1]),
            ("最近在学游泳，每周 3 次。", [2]),  # Nobody said how often.
            ("老婆阿青在备考。", [3]),
            ("明年想去日本。", []),
            ("周五有面试。", [4, 7]),
        )
    ]
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        lock_user(session, user)
        people.introduce(session, user, None, "阿青", "老婆")
        add(session, user, "在银行上班")
        add(session, user, "在学游泳")
        add(session, user, "在备考", about="阿青")
    async with serve(model, [apart(portrait.chores)]) as device:

        async def seen():
            page = (await device.http.get("/api/memory")).json()
            return [sentence["text"] for sentence in page["portrait"]]

        await until(lambda: model.judged)
        while not (first := await seen()):
            await asyncio.sleep(0.03)
        assert first == ["你在银行上班。", "老婆阿青在备考。"]
        [(_, asked)] = model.judged
        assert asked["notes"][2]["about"] == "阿青（老婆）"
        # A changed note is another one: the sentence about the old one goes at once.
        with db.begin() as session:
            lock_user(session, user)
            job = notes.current(session, user, TODAY)[0]
            change = add(session, user, "在医院上班", replaces=job)
        assert await seen() == ["老婆阿青在备考。"]
        await asyncio.sleep(0.2)
        assert len(model.judged) == 1  # There is still something to show: it can wait.
        assert (await device.http.post(f"/api/changes/{change.id}/undo")).status_code == 200
        assert await seen() == ["你在银行上班。", "老婆阿青在备考。"]
        # Nothing left to show: at once.
        with db.begin() as session:
            lock_user(session, user)
            bank, swims, studies = notes.current(session, user, TODAY)
            notes.doubt(session, user, None, bank)
            notes.end(session, user, None, studies)
            for text in ("在考虑换工作", "喜欢爬山"):
                add(session, user, text)
        model.finds["portrait"] = [sentences(("你在学游泳。", [1]))]
        await until(lambda: len(model.judged) == 2)
        while not (last := await seen()):
            await asyncio.sleep(0.03)
        assert last == ["你在学游泳。"]


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("2027年2月要交论文", True),
        ("2 月要交论文；", True),
        ("今年2月要交论文。", False),
        ("3 月要交论文。", False),
        ("为了毕业，2月要交论文。", False),
        ("。", False),
    ],
)
async def test_what_nobody_said_is_left_out(text, kept):
    model = FakeModel()
    model.finds["portrait"] = [sentences((text, [1]))]
    known = [portrait.Known(7, "2027年2月交论文初稿", TODAY)]
    found = await portrait.write(model, known)
    assert found == ([{"text": text.rstrip("。；") + "。", "notes": [7]}] if kept else [])


def test_an_event_that_is_over_is_not_in_the_portrait(db, user):
    with db.begin() as session:
        lock_user(session, user)
        add(session, user, "12月25日有面试", until=TODAY)
        [note] = notes.current(session, user, TODAY)
        session.add(
            Portrait(
                user_id=user,
                sentences=[{"text": "周五有面试。", "notes": [note.id]}],
                of="",
                made_at=clock.now(),
            )
        )
        session.flush()
        assert len(portrait.shown(session, user, TODAY)) == 1
        assert portrait.shown(session, user, TODAY + timedelta(days=1)) == []


class Endless(FakeModel):
    async def stream(self, *args, **more):
        await asyncio.sleep(60)


@pytest.mark.parametrize("fails", ["refused", "nothing sound", "too long"])
async def test_a_failed_portrait_leaves_the_one_before(db, user, monkeypatch, fails):
    model = Endless() if fails == "too long" else FakeModel()
    monkeypatch.setattr("app.llm.ask.SECONDS", 0.05)
    refused = ModelError("no", again=False, its_own=True)
    model.finds["portrait"] = [refused if fails == "refused" else sentences(("你 30 岁。", [1]))]
    with db.begin() as session:
        lock_user(session, user)
        for text in ("在银行上班", "在学游泳", "喜欢爬山"):
            add(session, user, text)
        first = notes.current(session, user, TODAY)[0]
        made = [{"text": "你在银行上班。", "notes": [first.id]}]
        ago = clock.now() - portrait.REST
        session.add(Portrait(user_id=user, sentences=made, of="", made_at=ago))
    [chore] = portrait.chores(Kit(db, Hub(), model, None, None))
    await chore.do(user)
    with db.begin() as session:
        assert [one["text"] for one in portrait.shown(session, user, TODAY)] == ["你在银行上班。"]
        # And it is not asked again before something is different.
        later = clock.now() + 2 * portrait.REST
        assert not chore.find(session, later)


async def test_a_portrait_is_written_from_the_newest(db, user, monkeypatch):
    monkeypatch.setattr(portrait, "CHARS", 10)
    model = FakeModel()
    model.finds["portrait"] = [sentences(("你喜欢爬山。", [2]))]
    with db.begin() as session:
        lock_user(session, user)
        for text in ("在银行上班", "在学游泳", "喜欢爬山"):
            add(session, user, text)
    [chore] = portrait.chores(Kit(db, Hub(), model, None, None))
    await chore.do(user)
    [(_, asked)] = model.judged
    assert [note["text"] for note in asked["notes"]] == ["在学游泳", "喜欢爬山"]
    with db.begin() as session:
        assert not chore.find(session, clock.now())


async def test_a_portrait_that_came_to_nothing_waits_for_something_new(serve, db):
    model = FakeModel()
    model.finds["portrait"] = [ModelError("no", again=False, its_own=True)]
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        lock_user(session, user)
        for text in ("在银行上班", "在学游泳"):
            add(session, user, text)
    async with serve(model, [apart(portrait.chores)]):
        await asyncio.sleep(0.2)
        assert not model.judged  # Two notes say more by themselves.
        with db.begin() as session:
            lock_user(session, user)
            add(session, user, "喜欢爬山")
        await until(lambda: model.judged)
        await asyncio.sleep(0.2)
        assert len(model.judged) == 1
