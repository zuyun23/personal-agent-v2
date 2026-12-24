"""The portrait on the page about the user."""

import asyncio
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.accounts import service as accounts
from app.core import clock
from app.core.db import lock_user
from app.core.hub import Hub
from app.domains.memory import notes, people, portrait
from app.domains.memory.domain import domain
from app.domains.memory.models import Portrait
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


def apart(chores):
    """Only these, and often."""

    def often(kit):
        return [replace(chore, every=0.05) for chore in chores(kit)]

    return replace(domain(), chores=often)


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
