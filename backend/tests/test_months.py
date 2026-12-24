"""Months side by side: which can be compared, what is usual, and how the present one goes."""

from datetime import date, datetime, timedelta
from uuid import UUID

import pytest

from app.accounts import service as accounts
from app.core import clock
from app.domains.money import bill_files, bills, book, months, notices
from app.domains.money.book import Said
from app.domains.money.domain import domain
from app.domains.money.models import CHINA
from app.domains.money.months import gap, reason
from app.domains.money.notices import Told
from app.kernel import changes
from tests.bill_samples import alipay, alipay_csv, wechat, wechat_csv
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio
TODAY = date(2026, 12, 24)
DAY = timedelta(days=1)


def at(day, hour=12):
    return datetime(day.year, day.month, day.day, hour, tzinfo=CHINA)


@pytest.fixture
def s(db):
    with db.begin() as session:
        yield session


@pytest.fixture
def user(s) -> UUID:
    return accounts.add_user(s, "小林").id


def say(s, user, day, amount, kind="spent", category="餐饮"):
    """Told on that day."""
    with clock.moved_to(at(day, 13)):
        said = Said(amount * 100, kind, category, f"第{next(numbers)}件", day)
        return book.save(s, user, None, said).entry


numbers = iter(range(10**9))


def pay(s, user, day, amount, app="wechat"):
    told = Told(f"key-{next(numbers):06d}", app, amount * 100, True, at(day), "面馆", "已支付")
    with clock.moved_to(at(day)):
        return notices.notice(s, user, told)[0]


def take(s, user, first, last, amount=100, app="wechat", every=5, on=TODAY):
    """A bill of these days, with a payment on the first one and on each fifth from there."""
    line, whole = (wechat, wechat_csv) if app == "wechat" else (alipay, alipay_csv)
    count = (last - first).days // every + 1
    rows = [
        line(f"{first + n * every * DAY} 12:10:00", f"{app}店{n}", f"{amount}.00")
        for n in range(count)
    ]
    # WeChat writes the midnight after it.
    end = last + DAY if app == "wechat" else last
    with clock.moved_to(at(on)):
        sheet = bill_files.read(whole(rows, first=f"{first}", last=f"{end}"))
        return bills.take_in(s, user, sheet)


def look(s, user, today=TODAY):
    return months.look(s, user, today)


def shown(found):
    """What the page says of each month: its number, whether it is compared, what it lacks."""
    mean = months.usual(found)
    return [(m.first.month, m.fair, reason(m, mean, TODAY)) for m in found.all]


def test_the_days_nobody_told_of():
    def days(*pairs):
        return [(date(2026, 6, a), date(2026, 6, b)) for a, b in pairs]

    [(first, last)] = days((1, 30))
    assert gap([], first, last) == (first, last)
    assert gap(days((1, 30)), first, last) is None
    assert gap(days((1, 10), (8, 20), (21, 30)), first, last) is None
    assert [gap(days((24, 30)), first, last)] == days((1, 23))
    assert [gap(days((1, 5), (9, 12)), first, last)] == days((6, 8))
    assert [gap(days((1, 12), (3, 4)), first, last)] == days((13, 30))
    assert gap(days((3, 9), (12, 28)), first, last) is None
    assert [gap(days((3, 9), (12, 27)), first, last)] == days((28, 30))


async def test_an_empty_book(s, user):
    found = look(s, user)
    assert found.all == [] and found.looked_at is None and months.usual(found) is None


async def test_who_only_tells_in_the_chat(s, user):
    say(s, user, date(2026, 9, 20), 50)
    for month in (10, 11):
        say(s, user, date(2026, month, 5), 1000 * (month - 8))
        say(s, user, date(2026, month, 25), 500)
        say(s, user, date(2026, month, 15), 9000, "earned", "无")
    say(s, user, date(2026, 12, 3), 2000)
    say(s, user, TODAY, 30)
    found = look(s, user)
    # In September there is only what came after the 20th.
    assert shown(found) == [
        (9, False, "9月20日才开始记"),
        (10, True, None),
        (11, True, None),
        (12, False, None),
    ]
    usual = months.usual(found)
    assert [day.month for day in usual.months] == [10, 11]
    assert (usual.spent, usual.earned, usual.left) == (300000, 900000, 600000)
    # Today is not over.
    assert found.through == date(2026, 12, 23) and found.before.first.month == 11
    assert found.ends == []


async def test_the_salary_is_in_no_bill(s, user):
    take(s, user, date(2026, 7, 1), TODAY)
    usual = months.usual(look(s, user))
    assert usual.spent == 62000 and usual.earned is None and usual.left is None
    # From the first month on that has it, all three numbers are of the months that have it.
    say(s, user, date(2026, 11, 15), 9000, "earned", "无")
    usual = months.usual(look(s, user))
    assert [day.month for day in usual.months] == [11]
    assert (usual.spent, usual.earned, usual.left) == (60000, 900000, 840000)


async def test_a_bill_begins_in_the_middle_of_a_month(s, user):
    take(s, user, date(2026, 6, 24), date(2026, 11, 30))
    found = look(s, user)
    assert shown(found)[0] == (6, False, "缺 6月1日到23日的微信账单")
    assert [m.fair for m in found.all] == [False, True, True, True, True, True, False]
    # There is nothing in December yet: November is looked at, all of it.
    assert found.looked_at.first.month == 11 and found.before.first.month == 10
    assert found.ends == [("wechat", date(2026, 11, 30))]
    assert found.through == date(2026, 11, 30)


async def test_months_without_the_other_app(s, user):
    take(s, user, date(2026, 6, 1), date(2026, 11, 30))
    take(s, user, date(2026, 9, 10), date(2026, 11, 30), 200, "alipay")
    found = look(s, user)
    lacks = [(month, why) for month, _, why in shown(found)]
    assert lacks == [
        (6, "缺 6月的支付宝账单"),
        (7, "缺 7月的支付宝账单"),
        (8, "缺 8月的支付宝账单"),
        (9, "缺 9月1日到9日的支付宝账单"),
        (10, None),
        (11, None),
        (12, None),
    ]
    assert [day.month for day in months.usual(found).months] == [10, 11]
    # With what was missing they all count.
    take(s, user, date(2026, 6, 1), date(2026, 9, 9), 200, "alipay")
    assert len(months.usual(look(s, user)).months) == 6


async def test_an_app_that_was_used_once(s, user):
    take(s, user, date(2026, 6, 1), date(2026, 11, 30))
    take(s, user, date(2026, 7, 1), date(2026, 7, 31), 200, "alipay")
    found = look(s, user)
    assert all(m.lacks is None for m in found.all) and len(months.usual(found).months) == 6
    # In the very last month it is one that is in use.
    take(s, user, date(2026, 11, 1), date(2026, 11, 30), 200, "alipay")
    assert [day.month for day in months.usual(look(s, user)).months] == [7, 11]


async def test_the_bill_ends_and_the_phone_goes_on(s, user):
    take(s, user, date(2026, 9, 1), date(2026, 11, 10), on=date(2026, 11, 10))
    # The bill was imported on its last day, which was not over, and so was the day on which the
    # phone began.
    for day in range(14, 31):
        pay(s, user, date(2026, 11, day), 7)
    for day in range(1, 23):
        pay(s, user, date(2026, 12, day), 9)
    found = look(s, user)
    assert shown(found)[2][2] == "缺 11月10日到14日的微信账单"
    take(s, user, date(2026, 11, 1), date(2026, 11, 20), on=date(2026, 12, 1))
    found = look(s, user)
    assert shown(found) == [(9, True, None), (10, True, None), (11, True, None), (12, False, None)]
    # A quiet day is no reason to say that nothing is known of it any more.
    assert found.through == date(2026, 12, 22) and found.ends == []
    assert look(s, user, TODAY + 3 * DAY).ends == [("wechat", date(2026, 12, 22))]


async def test_what_was_noted_this_month_beside_an_old_bill(s, user):
    take(s, user, date(2026, 10, 1), date(2026, 11, 30))
    say(s, user, date(2026, 12, 20), 25)
    found = look(s, user)
    assert found.looked_at.first.month == 12 and found.ends == [("wechat", date(2026, 11, 30))]
    # 25 against all of the bill would be no comparison.
    assert found.through is None


async def test_taking_a_bill_out_takes_its_days_along(s, user):
    done = take(s, user, date(2026, 6, 1), date(2026, 11, 30))
    say(s, user, date(2026, 11, 20), 40)
    changes.undo(s, user, done.id, domain().undo)
    assert shown(look(s, user)) == [(11, False, "11月20日才开始记"), (12, False, None)]


async def test_half_a_month_is_not_a_month(s, user):
    """The first bill of somebody new begins somewhere: that app is not one that is in use yet."""
    say(s, user, date(2026, 10, 20), 30)
    take(s, user, date(2026, 11, 15), date(2026, 12, 20), every=1)
    found = look(s, user)
    assert shown(found) == [
        (10, False, "10月20日才开始记"),
        (11, False, "缺 11月1日到14日的微信账单"),
        (12, False, None),
    ]
    assert found.before is None and months.usual(found) is None


async def test_the_second_app_begins_in_the_middle(s, user):
    take(s, user, date(2026, 6, 1), date(2026, 12, 20))
    take(s, user, date(2026, 11, 16), date(2026, 12, 20), 200, "alipay")
    found = look(s, user)
    assert shown(found)[5] == (11, False, "缺 11月1日到15日的支付宝账单")
    assert found.before is None
    assert [day.month for day in months.usual(found).months] == [6, 7, 8, 9, 10]


async def test_the_phone_begins_in_the_middle(s, user):
    say(s, user, date(2026, 10, 20), 30)
    for day in range(16, 31):
        pay(s, user, date(2026, 11, day), 20)
    for day in range(1, 24):
        pay(s, user, date(2026, 12, day), 20)
    found = look(s, user)
    assert shown(found)[1] == (11, False, "缺 11月1日到16日的微信账单")
    assert found.before is None and found.through == date(2026, 12, 23)


async def test_the_phone_reads_an_app_that_is_seldom_used(s, user):
    for month in (9, 10, 11, 12):
        for day in range(1, 24 if month == 12 else 31, 2):
            pay(s, user, date(2026, month, day), 20)
    for day in (date(2026, 10, 30), date(2026, 11, 29)):
        pay(s, user, day, 50, "alipay")
    found = look(s, user)
    # It would have told of others.
    assert found.through == date(2026, 12, 23) and found.ends == []
    assert [m.fair for m in found.all] == [True, True, True, False]


async def test_the_phone_was_silent_for_months(s, user):
    for first, last in ((date(2026, 5, 31), 31), (date(2026, 11, 20), 34)):
        for day in range(0, last, 3):
            pay(s, user, first + day * DAY, 100)
    for month in (8, 9, 10):
        say(s, user, date(2026, month, 8), 50)
    found = look(s, user)
    fair = [(month, why) for month, fair, why in shown(found) if month in range(6, 12)]
    assert fair == [
        (6, None),
        (7, None),  # There is nothing in it at all.
        *((month, f"缺 {month}月的微信账单") for month in (8, 9, 10)),
        (11, "缺 11月1日到20日的微信账单"),
    ]
    assert [day.month for day in months.usual(found).months] == [6]


async def test_a_few_cents_of_interest_are_no_income(s, user):
    take(s, user, date(2026, 9, 1), date(2026, 11, 30), 500)
    say(s, user, date(2026, 11, 21), 1, "earned", "无")
    usual = months.usual(look(s, user))
    assert [day.month for day in usual.months] == [9, 10, 11] and usual.earned is None
    say(s, user, date(2026, 11, 10), 6000, "earned", "无")
    found = look(s, user)
    assert [day.month for day in months.usual(found).months] == [11]
    assert shown(found)[1] == (10, True, "收入还没说全")


async def test_only_a_year_is_shown(s, user):
    take(s, user, date(2025, 3, 1), date(2025, 9, 1), on=date(2025, 9, 2))
    take(s, user, date(2025, 9, 1), date(2026, 8, 31))
    found = look(s, user)
    assert len(found.all) == 12 and found.all[0].first == date(2026, 1, 1)
    assert found.looked_at.first.month == 8
    # Older than half a year is not usual any more.
    assert [day.month for day in months.usual(found).months] == [6, 7, 8]


@pytest.fixture
def morning():
    with clock.moved_to(at(TODAY, 9)):
        yield


async def test_the_overview(serve, db, morning):
    async with serve(FakeModel(), [domain()]) as device:
        empty = (await device.http.get("/api/money/overview")).json()
        assert empty == {"places": [], "month": None, "usual": None, "months": []}
        with db.begin() as session:
            me = accounts.find(session, "小林").id
            take(session, me, date(2026, 10, 1), date(2026, 11, 30))
            take(session, me, date(2026, 12, 1), date(2026, 12, 20), 150)
            book.save(session, me, None, Said(5000, "refund", "餐饮", "退了", date(2026, 12, 3)))
            say(session, me, date(2026, 11, 15), 9000, "earned", "无")
        got = (await device.http.get("/api/money/overview")).json()
    month = got["month"]
    assert (month["month"], month["days"], month["spent"]) == ("2026-12", 31, 55000)
    # Paid on the 1st, 6th, 11th and 16th, paid back on the 3rd, and known up to the 20th.
    assert month["line"][:6] == [15000, 15000, 10000, 10000, 10000, 25000]
    assert len(month["line"]) == 20 and len(month["before"]) == 30
    assert month["compared"] == {"day": "2026-12-20", "now": 55000, "before": 40000}
    assert month["ends"] == [{"app": "微信", "day": "2026-12-20"}]
    assert got["usual"] == {
        "months": ["2026-11"],
        "spent": 60000,
        "earned": 900000,
        "left": 840000,
    }
    assert [(one["month"], one["fair"], one["reason"]) for one in got["months"]] == [
        ("2026-10", True, "收入还没说全"),
        ("2026-11", True, None),
        ("2026-12", False, None),
    ]


async def test_the_31st_beside_a_shorter_month(serve, db, morning):
    async with serve(FakeModel(), [domain()]) as device:
        with db.begin() as session:
            me = accounts.find(session, "小林").id
            take(session, me, date(2026, 6, 1), date(2026, 7, 31), 100, every=1)
        month = (await device.http.get("/api/money/overview")).json()["month"]
    # All of July beside all of June.
    assert month["compared"] == {"day": "2026-07-31", "now": 310000, "before": 300000}


async def test_the_assistant_reads_what_is_usual(serve, db, morning):
    asked = call("read_entries", {"first": "2026-09-01", "last": "2026-11-30"})
    model = FakeModel(Says("", asked), Says("大概六百。"))
    async with serve(model, [domain()]) as device:
        with db.begin() as session:
            me = accounts.find(session, "小林").id
            take(session, me, date(2026, 9, 1), date(2026, 11, 30))
            say(session, me, date(2026, 11, 15), 9000, "earned", "无")
        await device.ask("我平时一个月花多少？")
    told = model.asked[1][-1]["content"]
    assert "平均每月（按11月的账）" in told and "剩 8,400.00" in told
