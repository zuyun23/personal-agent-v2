"""What the user changes on the pages is told to the assistant, or it takes what the chat says
for the truth and puts it back."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.accounts import service as accounts
from app.accounts.models import User
from app.chat import search
from app.core import clock
from app.core.db import lock_user
from app.domains.memory import domain as memory
from app.domains.memory import notes
from app.domains.money import domain as money
from app.domains.money.book import Said, change, save
from app.domains.money.models import Entry
from app.domains.reminders import domain as reminders
from app.domains.reminders import service as reminding
from app.domains.reminders.schedule import Schedule
from app.kernel import changes
from app.kernel.domain import Asking, by_hand
from tests.conftest import FakeModel, Says, call

DOMAINS = [memory.domain(), money.domain(), reminders.domain()]
UNDO = {kind: undo for one in DOMAINS for kind, undo in one.undo.items()}
BY_CHAT = uuid4()


@pytest.fixture
def user(db):
    with db.begin() as session:
        return accounts.add_user(session, "小林").id


@pytest.fixture
def do(db, user):
    def do(work):
        with db.begin() as session:
            lock_user(session, user)
            return work(session)

    return do


@pytest.fixture
def told(do, user):
    """The lines, without the times."""

    def told():
        asking = Asking(user, "Asia/Shanghai", clock.now())
        lines = do(lambda s: by_hand(DOMAINS, s, asking)).splitlines()
        assert not lines or lines[0] == "［对方自己在页面上改的］"
        return [line.split(" ", 3)[3] for line in lines[1:]]

    return told


@pytest.fixture
def tea(do, user):
    said = Said(16000, "spent", "购物", "买茶叶", _today())
    return do(lambda s: save(s, user, BY_CHAT, said).entry.id)


def _today():
    return clock.now().date() - timedelta(days=1)


def _cost(user, id, cents, turn):
    return lambda s: change(s, user, turn, s.get_one(Entry, id), cents=cents)


def test_only_what_was_done_by_hand(do, user, told, tea):
    assert told() == []
    do(_cost(user, tea, 18000, None))
    [line] = told()
    assert "160.00 元" in line and "→ 买茶叶 180.00 元" in line
    # Asked for in the chat since: what was done by hand is no longer how it is.
    do(_cost(user, tea, 17000, BY_CHAT))
    assert told() == []


def test_what_was_taken_back(do, user, told):
    when = Schedule(_today() + timedelta(days=9), clock.now().time().replace(tzinfo=None))
    made = do(lambda s: reminding.save(s, user, BY_CHAT, "交表", when)[1].id)
    do(lambda s: changes.undo(s, user, made, UNDO))
    [line] = told()
    assert line.startswith("撤销了：设了提醒：交表")


def test_taken_back_and_then_asked_for_again(do, user, told, tea):
    dearer = do(_cost(user, tea, 18000, BY_CHAT)).id
    do(lambda s: changes.undo(s, user, dearer, UNDO))
    [line] = told()
    assert line.startswith("撤销了：改了：买茶叶 160.00 元")
    do(_cost(user, tea, 18000, BY_CHAT))
    assert told() == []


def test_several_that_were_taken_back(do, user, told, tea):
    """With two of them every question failed: it took the one for the subject of the other."""

    def buy(text):
        return lambda s: save(s, user, BY_CHAT, Said(500, "spent", "购物", text, _today())).receipt

    for text in ("雨伞", "毛巾", "牙刷"):
        id = do(buy(text)).id
        do(lambda s, id=id: changes.undo(s, user, id, UNDO))
    dearer = do(_cost(user, tea, 18000, BY_CHAT)).id
    do(lambda s: changes.undo(s, user, dearer, UNDO))
    assert [
        word in line for word, line in zip(("雨伞", "毛巾", "牙刷", "买茶叶"), told(), strict=True)
    ]
    # Only the one that was asked for again is done with.
    do(_cost(user, tea, 18000, BY_CHAT))
    assert len(told()) == 3 and not any("买茶叶" in line for line in told())


def test_notes_that_were_taken_away_are_not_brought_up(do, user, told):
    def work(s):
        kept = notes.add(s, user, BY_CHAT, "和小周分手了", said_at=clock.now())
        notes.end(s, user, None, notes.by_ref(s, user, f"n{kept.before['id']}"))

    do(work)
    assert told() == []


def test_not_for_ever_and_not_too_many(do, user, told, tea):
    for n in range(22):
        said = Said(100 + n, "spent", "购物", f"第{n}样", _today())
        do(lambda s, said=said: save(s, user, None, said))
    lines = told()
    assert len(lines) == 20 and "第2样" in lines[0] and "第21样" in lines[-1]
    with clock.moved_to(clock.now() + timedelta(days=15)):
        assert told() == []


@pytest.mark.anyio
async def test_it_stands_next_to_the_question(serve, db):
    model = FakeModel(Says("记好了。"), Says("好。"))
    async with serve(model, [money.domain()]) as device:
        await device.ask("在吗")
        with db.begin() as session:
            user = session.scalars(select(User.id)).one()
            lock_user(session, user)
            save(session, user, None, Said(3500, "spent", "购物", "雨伞", _today()))
        await device.ask("今天好累")
    known = model.asked[-1][-2]
    assert known["role"] == "system" and "［对方自己在页面上改的］\n- " in known["content"]
    assert "雨伞" in known["content"]
    assert "［对方自己在页面上改的］\n" not in model.asked[0][-2]["content"]


@pytest.mark.anyio
async def test_a_search_in_old_talk_says_what_was_taken_back(serve, db):
    """Weeks later the talk still says “改好了”, and the assistant took that for how it is."""
    entry = {"amount": "35", "kind": "spent", "category": "购物", "text": "雨伞"}
    entry["day"] = _today().isoformat()
    booked = Says("", call("save_entries", {"entries": [entry]}))
    model = FakeModel(booked, Says("雨伞 35 元记好了。"), Says("嗯。"))
    async with serve(model, [money.domain()]) as device:
        await device.ask("买了把雨伞35")
        await device.ask("雨伞挺好用")
        [receipt] = (await device.chat())["messages"][1]["receipts"]

        def found():
            with db.begin() as session:
                user = session.scalars(select(User.id)).one()
                asking = Asking(user, "Asia/Shanghai", clock.now())
                said = search.search(session, asking, search.Search(words=["雨伞"])).data["found"]
                return [one.get("undone_later") for one in said]

        assert found() == [None, None, None]
        (await device.http.post(f"/api/changes/{receipt['id']}/undo")).raise_for_status()
        # With the question and with the answer: only one of the two may be found.
        assert found() == [[receipt["text"]], [receipt["text"]], None]


@pytest.mark.anyio
async def test_a_search_in_old_talk_says_what_was_changed_since(serve, db):
    """The price was put right on the page. The talk still has the old one, and that is what the
    assistant told three weeks later."""
    entry = {"amount": "35", "kind": "spent", "category": "购物", "text": "雨伞"}
    entry["day"] = _today().isoformat()
    booked = Says("", call("save_entries", {"entries": [entry]}))
    model = FakeModel(booked, Says("雨伞 35 元记好了。"))
    async with serve(model, [money.domain()]) as device:
        await device.ask("买了把雨伞35")

        def found():
            with db.begin() as session:
                user = session.scalars(select(User.id)).one()
                asking = Asking(user, "Asia/Shanghai", clock.now())
                said = search.search(session, asking, search.Search(words=["雨伞"])).data["found"]
                return [one.get("changed_later") for one in said]

        def put_right(yuan: int) -> None:
            with db.begin() as session:
                entry = session.scalars(select(Entry)).one()
                lock_user(session, entry.user_id)
                change(session, entry.user_id, None, entry, cents=yuan * 100)

        assert found() == [None, None]
        put_right(38)
        put_right(53)
        first, second = found()
        assert first == second and len(first) == 1 and "→ 雨伞 53.00 元" in first[0]
