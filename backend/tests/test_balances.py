"""What the user has and owes, as they said it."""

import random
from datetime import date, datetime, timedelta

import pytest

from app.accounts import service as accounts
from app.core import clock
from app.core.errors import NotDone
from app.domains.money import balances
from app.domains.money.domain import brief, domain
from app.domains.money.models import CHINA
from app.kernel import changes
from app.kernel.domain import Asking
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio
TODAY = date(2026, 12, 24)
DAY = timedelta(days=1)
UNDO = domain().undo


@pytest.fixture
def s(db):
    with db.begin() as session:
        yield session


@pytest.fixture
def user(s):
    return accounts.add_user(s, "小林").id


@pytest.fixture(autouse=True)
def evening():
    with clock.moved_to(datetime(2026, 12, 24, 20, tzinfo=CHINA)):
        yield


def tell(s, user, name, amount, day=None, today=TODAY, **more):
    cents = None if amount is None else amount * 100
    return balances.tell(s, user, None, today, name=name, cents=cents, day=day, **more)


def there(s, user):
    return {one.place.name: one.cents // 100 for one in balances.held(s, user)}


def undo(s, user, change):
    return changes.undo(s, user, change.id, UNDO)


async def test_told_and_told_again(s, user):
    place, first = tell(s, user, "招商卡", 32000)
    assert first.text == "招商卡有 32,000.00 元" and not first.news
    _, debt = tell(s, user, "花呗", 1800, owed=True)
    assert debt.text == "花呗欠 1,800.00 元"
    assert tell(s, user, "招商卡", 32000) == (place, None)
    same, next_ = tell(s, user, "招商卡", 30500, today=TODAY + DAY)
    assert same is place and next_.text == "招商卡有 32,000.00 → 30,500.00 元"
    # The same amount on another day is still something to know.
    _, again = tell(s, user, "招商卡", 30500, today=TODAY + 2 * DAY)
    assert again and balances.held(s, user)[0].day == TODAY + 2 * DAY
    for change in (again, next_):
        undo(s, user, change)
    assert there(s, user) == {"招商卡": 32000, "花呗": 1800}


async def test_a_slip_is_put_right_on_the_same_day(s, user):
    tell(s, user, "招商卡", 23000)
    place, change = tell(s, user, "招商卡", 32000)
    assert there(s, user) == {"招商卡": 32000}
    undo(s, user, change)
    assert there(s, user) == {"招商卡": 23000}


async def test_an_older_day_does_not_become_the_present(s, user):
    tell(s, user, "招商卡", 32000)
    _, change = tell(s, user, "招商卡", 30000, day=TODAY - 6 * DAY)
    assert change.text == "招商卡12月18日有 30,000.00 元"
    assert there(s, user) == {"招商卡": 32000}
    with pytest.raises(NotDone, match="还没到"):
        tell(s, user, "招商卡", 1, day=TODAY + DAY)


async def test_another_name(s, user):
    place, first = tell(s, user, "招行", 32000)
    tell(s, user, "余额宝", 5000)
    with pytest.raises(NotDone, match="已经有一处叫“余额宝”"):
        tell(s, user, "余额宝", None, place=place)
    _, renamed = tell(s, user, "招商卡", 31000, place=place)
    assert renamed.text == "“招行”改叫“招商卡”；招商卡有 32,000.00 → 31,000.00 元"
    with pytest.raises(NotDone, match="先撤销"):
        undo(s, user, first)
    undo(s, user, renamed)
    assert there(s, user) == {"招行": 32000, "余额宝": 5000}
    undo(s, user, first)
    assert there(s, user) == {"余额宝": 5000}


async def test_removed_and_brought_back(s, user):
    place, _ = tell(s, user, "花呗", 1800, owed=True)
    gone = balances.remove(s, None, place)
    assert gone.text == "不再记花呗（欠 1,800.00 元）" and there(s, user) == {}
    with pytest.raises(NotDone, match="没有编号"):
        balances.by_ref(s, user, f"p{place.id}")
    _, new = tell(s, user, "花呗", 900, owed=True)
    with pytest.raises(NotDone, match="后来又有一处"):
        undo(s, user, gone)
    undo(s, user, new)
    undo(s, user, gone)
    assert there(s, user) == {"花呗": 1800}


async def test_having_is_not_owing(s, user):
    card, _ = tell(s, user, "招商卡", 32000)
    with pytest.raises(NotDone, match="记的是有多少，不是欠多少"):
        tell(s, user, "招商卡", 500, owed=True)
    with pytest.raises(NotDone, match="另起一个名字"):
        balances.tell(s, user, None, TODAY, place=card, cents=50000, owed=True)
    # Where nobody says which it is, it stays what it was.
    balances.tell(s, user, None, TODAY, place=card, cents=50000)
    assert there(s, user) == {"招商卡": 500} and not card.owed


async def test_who_travels_west_is_a_day_behind(s, user):
    card, _ = tell(s, user, "招商卡", 100)
    _, change = tell(s, user, "招商卡", 5, today=TODAY - DAY)
    assert there(s, user) == {"招商卡": 5}
    undo(s, user, change)
    assert there(s, user) == {"招商卡": 100}


async def test_nobody_elses(s, user):
    place, _ = tell(s, user, "招商卡", 32000)
    other = accounts.add_user(s, "小周").id
    assert balances.held(s, other) == []
    with pytest.raises(NotDone):
        balances.by_ref(s, other, f"p{place.id}")
    tell(s, other, "招商卡", 5)
    assert there(s, user) == {"招商卡": 32000} and there(s, other) == {"招商卡": 5}


@pytest.mark.parametrize("seed", range(8))
async def test_all_of_it_undone_from_the_end(s, user, seed):
    """Whatever was done: taken back one by one, each step finds what was there before it."""
    pick, steps = random.Random(seed), []
    for n in range(25):
        was, today = there(s, user), TODAY + timedelta(days=n // 3)
        held = balances.held(s, user)
        try:
            with s.begin_nested():
                if held and pick.random() < 0.2:
                    change = balances.remove(s, None, pick.choice(held).place)
                else:
                    place = pick.choice(held).place if held and pick.random() < 0.3 else None
                    day = today - timedelta(days=pick.choice((0, 0, 0, 2)))
                    name, amount = pick.choice("甲乙丙丁"), pick.randrange(5) * 100
                    _, change = tell(s, user, name, amount, day, today, place=place)
        except NotDone:
            continue
        if change:
            steps.append((was, change))
    for was, change in reversed(steps):
        undo(s, user, change)
        s.flush()
        s.expire_all()
        assert there(s, user) == was


async def test_in_the_chat_and_on_the_page(serve):
    both = {
        "places": [
            {"name": "招商卡", "owed": False, "amount": 32000},
            {"name": "花呗", "owed": True, "amount": "1800.50"},
        ]
    }
    model = FakeModel(Says("", call("save_balances", both)), Says("记下了。"))
    async with serve(model, [domain()]) as device:
        message = (await device.ask("招商卡里有三万二，花呗欠1800块5"))[-1]["message"]
        assert [r["text"] for r in message["receipts"]] == [
            "招商卡有 32,000.00 元",
            "花呗欠 1,800.50 元",
        ]
        assert message["steps"][0]["about"] == "招商卡、花呗"
        places = (await device.http.get("/api/money/overview")).json()["places"]
        assert [(p["name"], p["owed"], p["cents"], p["day"]) for p in places] == [
            ("招商卡", False, 3200000, "2026-12-24"),
            ("花呗", True, 180050, "2026-12-24"),
        ]
        url = f"/api/money/places/{places[1]['id']}"
        paid = (await device.http.patch(url, json={"cents": 0})).json()
        assert paid["receipt"]["text"] == "花呗欠 1,800.50 → 0.00 元"
        assert (await device.http.patch(url, json={"cents": -5})).status_code == 422
        # The same once more is no change.
        assert (await device.http.patch(url, json={"cents": 0})).json() == {"receipt": None}
        gone = (await device.http.delete(url)).json()["receipt"]
        assert (await device.http.patch(url, json={"cents": 5})).status_code == 409
        assert (await device.http.post(f"/api/changes/{gone['id']}/undo")).status_code == 200
        assert len((await device.http.get("/api/money/overview")).json()["places"]) == 2


async def test_the_assistant_knows_them_without_any_payment(s, user):
    asking = Asking(user, "Asia/Shanghai", clock.now())
    assert brief(s, asking) == ""
    place, _ = tell(s, user, "招商卡", 32000)
    tell(s, user, "余额宝", 5000)
    debt, _ = tell(s, user, "花呗", 1800, owed=True)
    assert brief(s, asking).splitlines() == [
        "［余额］",
        f"有：p{place.id} 招商卡 32,000.00 元（12月24日说的）、p{place.id + 1} 余额宝 5,000.00 元"
        "（12月24日说的）；一共 37,000.00 元",
        f"欠：p{debt.id} 花呗 1,800.00 元（12月24日说的）；一共 1,800.00 元",
    ]
