"""Whole bills taken into the book. However a payment is told of, and however often and in what
order, it counts once."""

import random
import time
from contextlib import suppress
from dataclasses import replace
from datetime import date, datetime, timedelta
from urllib.parse import quote

import pytest
from sqlalchemy import func, select

from app.accounts import service as accounts
from app.accounts.models import User
from app.core import clock
from app.core.errors import NotDone
from app.domains.money import bill_files, bills, book, imports, notices
from app.domains.money.book import Said
from app.domains.money.domain import brief, domain
from app.domains.money.models import CHINA, Bill, Entry, PaymentNotice
from app.domains.money.notices import Told
from app.domains.money.same import waiting
from app.domains.money.totals import add_up, between
from app.kernel import changes
from app.kernel.domain import Asking
from tests.bill_samples import alipay, alipay_csv, wechat, wechat_csv, zipped
from tests.conftest import FakeModel

pytestmark = pytest.mark.anyio
UNDO = domain().undo
NOON = "2026-11-10 12:10:00"


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=CHINA)


@pytest.fixture
def s(db):
    with db.begin() as session:
        yield session


@pytest.fixture
def user(s):
    return accounts.add_user(s, "小林").id


@pytest.fixture(autouse=True)
def december():
    with clock.moved_to(at("2026-12-05 10:00:00")):
        yield


def take(s, user, *rows, app="wechat", **days):
    make = wechat_csv if app == "wechat" else alipay_csv
    return bills.take_in(s, user, bill_files.read(make(rows, **days)))


numbers = iter(range(10**9))


def pay(s, user, when, amount, out=True, payee=None, words="已支付", app="wechat"):
    told = Told(f"key-{next(numbers):06d}", app, round(amount * 100), out, at(when), payee, words)
    return notices.notice(s, user, told)[0]


def say(s, user, when, text, amount, kind="spent", category="餐饮", day=None):
    with clock.moved_to(at(when)):
        said = Said(round(amount * 100), kind, category, text, day or at(when).date())
        return book.save(s, user, None, said).entry


def undo(s, user, change):
    return changes.undo(s, user, change.id, UNDO)


def book_of(s, user):
    return between(s, user, date(2026, 1, 1), date(2027, 12, 31))


def totals(s, user):
    rows = book_of(s, user)
    return add_up(rows, waiting(s, rows))


def spent(s, user):
    return totals(s, user).net / 100


# --- into an empty book ---


async def test_a_new_account_begins_with_its_bills(s, user):
    done = take(
        s,
        user,
        wechat("2026-11-02 08:10:00", "老街便利店", "12.50"),
        wechat("2026-11-03 19:00:00", "巷口修鞋", "20.00"),
        wechat("2026-11-04 10:00:00", "小马", "66.00", type="微信红包"),
        wechat("2026-11-05 10:00:00", "小马", "88.00", "收入", type="转账"),
        wechat("2026-11-06 10:00:00", "某银行(9876)", "500.00", "/", type="零钱提现"),
        wechat("2026-11-07 10:00:00", "某商城", "30.00", status="支付失败"),
        wechat("2026-11-08 10:00:00", "/", "0.00"),
    )
    assert done.text == (
        "导入了微信账单（11月1日到11月30日）：新记 4 笔。"
        "没有记 3 笔：没付成或者全退了的 2 笔，自己账户之间转的 1 笔"
    ) or done.text == (
        "导入了微信账单（11月1日到11月30日）：新记 4 笔。"
        "没有记 3 笔：自己账户之间转的 1 笔，没付成或者全退了的 2 笔"
    )
    found = totals(s, user)
    assert (found.net, found.received, found.unexplained) == (9850, 8800, 2000)
    assert found.categories == {"餐饮": 1250, "未分类": 2000, "人情": 6600}
    first = book_of(s, user)[-1]
    assert (first.payee, first.text, first.at) == ("老街便利店", None, at("2026-11-02 08:10:00"))
    undo(s, user, done)
    assert book_of(s, user) == [] and s.scalar(select(func.count(PaymentNotice.id))) == 0


async def test_only_what_is_new_is_added(s, user):
    first = [wechat(f"2026-11-{day:02d} 12:00:00", "面馆", "18.00") for day in range(1, 11)]
    more = [wechat(f"2026-11-{day:02d} 12:00:00", "面馆", "18.00") for day in range(11, 16)]
    take(s, user, *first)
    assert take(s, user, *first) is None and spent(s, user) == 180
    second = take(s, user, *first[5:], *more)
    assert "新记 5 笔，5 笔账上已经有了" in second.text and spent(s, user) == 270


async def test_equal_lines_without_a_number_are_as_many_as_they_are(s, user):
    text = (
        "交易时间,交易对方,收/支,金额,交易状态\n"
        + "2026-11-09 07:00:00,地铁,支出,3.00,交易成功\n" * 2
    )
    sheet = bill_files.read(text.encode())
    bills.take_in(s, user, sheet)
    assert spent(s, user) == 6 and bills.take_in(s, user, sheet) is None


async def test_both_apps_have_their_own(s, user):
    take(s, user, wechat(NOON, "面馆", "18.00", order="1234567890"))
    take(s, user, alipay(NOON, "面馆", "18.00", order="1234567890"), app="alipay")
    assert spent(s, user) == 36


# --- with what the phone told ---


@pytest.mark.parametrize("bill_first", [True, False])
async def test_the_phone_and_the_bill_tell_of_the_same(s, user, bill_first):
    def phone():
        pay(s, user, "2026-11-10 12:10:02", 18)
        # Once more in other words, and with a name that the bill writes otherwise.
        pay(s, user, "2026-11-10 12:10:40", 18, payee="老街面馆", words="付款成功")

    def bill():
        take(s, user, wechat(NOON, "某某餐饮有限公司", "18.00"))

    for tell in (bill, phone) if bill_first else (phone, bill):
        tell()
    [entry] = book_of(s, user)
    assert spent(s, user) == 18 and entry.category == "餐饮"
    assert s.scalar(select(func.count(PaymentNotice.line_key))) == 2


async def test_a_payment_the_phone_missed_is_not_lost_in_another(s, user):
    """The phone told of the first one twice, and not of the second."""
    pay(s, user, "2026-11-10 12:10:02", 18)
    pay(s, user, "2026-11-10 12:10:40", 18, words="付款成功")
    take(s, user, wechat(NOON, "面馆", "18.00"), wechat("2026-11-10 12:13:00", "面馆", "18.00"))
    assert spent(s, user) == 36


async def test_the_next_payment_is_not_taken_for_one_the_phone_missed(s, user):
    """The bill ends at noon. What the phone tells of in the evening came after it."""
    take(s, user, wechat("2026-11-30 08:05:00", "地铁", "3.00"))
    pay(s, user, "2026-11-30 18:00:00", 3)
    assert spent(s, user) == 6
    # And the other way round: the one of the evening before was told by the phone.
    pay(s, user, "2026-10-31 20:00:00", 5)
    take(s, user, wechat("2026-11-01 08:05:00", "地铁", "5.00"))
    assert spent(s, user) == 16


async def test_what_the_user_removed_does_not_come_back(s, user):
    book.remove(s, None, pay(s, user, NOON, 18))
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    assert spent(s, user) == 0
    undo(s, user, done)
    assert spent(s, user) == 0 and book_of(s, user) == []


async def test_the_bill_knows_what_the_notice_left_open(s, user):
    entry = pay(s, user, NOON, 500)
    came = pay(s, user, "2026-11-11 09:00:00", 900, out=False, words="到账", app="alipay")
    done = take(s, user, wechat(NOON, "某银行(9876)", "500.00", "/", type="转入零钱通-来自某银行"))
    take(s, user, alipay("2026-11-11 09:00:00", "某公司", "900", "收入", type="收入"), app="alipay")
    assert (entry.kind, came.kind, spent(s, user)) == ("moved_out", "earned", 0)
    undo(s, user, done)
    assert entry.kind == "spent" and entry.payee is None and spent(s, user) == 500


async def test_the_bill_says_what_of_the_phone_it_does_not_have(s, user):
    pay(s, user, NOON, 18)
    pay(s, user, "2026-11-12 12:10:00", 21)
    pay(s, user, "2026-11-29 12:10:00", 22)  # After the last one in the bill.
    done = take(s, user, wechat(NOON, "面馆", "18.00"), wechat("2026-11-20 12:00:00", "店", "9"))
    assert "手机记过的 1 笔账单里没有" in done.text and spent(s, user) == 70


# --- with what the user said ---


async def test_what_was_said_gets_its_payment(s, user):
    told = say(s, user, "2026-11-10 18:35:00", "晚饭", 25)
    done = take(
        s,
        user,
        wechat("2026-11-10 12:10:00", "面馆", "25.00"),
        wechat("2026-11-10 18:30:00", "川菜馆", "25.00"),
    )
    assert "新记 1 笔，1 笔账上已经有了" in done.text and spent(s, user) == 50
    assert (told.text, told.payee) == ("晚饭", "川菜馆")
    undo(s, user, done)
    assert (told.text, told.payee, told.at) == ("晚饭", None, None) and spent(s, user) == 25


async def test_what_may_be_the_same_is_asked_about(s, user):
    round_one = say(s, user, "2026-11-10 12:20:00", "午饭", 30)
    night = say(s, user, "2026-11-12 08:00:00", "昨晚夜宵", 36, day=date(2026, 11, 11))
    done = take(
        s,
        user,
        wechat("2026-11-10 12:10:00", "面馆", "28.50"),
        wechat("2026-11-12 00:10:00", "烧烤摊", "36.00"),
    )
    assert "2 笔可能和你说过的是同一笔，先没算进合计" in done.text
    assert spent(s, user) == 66 and totals(s, user).waiting == 6450
    paid = next(e for e in book_of(s, user) if e.payee == "面馆")
    kept, merged = book.merge(s, user, None, [round_one, paid])
    assert kept is round_one and spent(s, user) == 64.5
    undo(s, user, done)
    # Put together by the user, so it stays as it is.
    assert spent(s, user) == 64.5 and book_of(s, user) == [night, round_one]
    with pytest.raises(NotDone, match="已经撤销"):
        undo(s, user, merged)


async def test_said_in_one_country_and_imported_in_another(s, user):
    say(s, user, "2026-11-10 10:05:00", "早饭", 12)
    s.get_one(User, user).timezone = "America/New_York"
    take(s, user, wechat("2026-11-10 10:00:00", "早点铺", "12.00"))
    [entry] = book_of(s, user)
    assert spent(s, user) == 12 and entry.day == date(2026, 11, 10)


async def test_told_of_after_the_bill(s, user):
    take(s, user, wechat("2026-12-05 09:30:00", "巷口修鞋", "20.00"), last="2026-12-06")
    entry = say(s, user, "2026-12-05 10:00:00", "修鞋", 20, category="其他")
    assert spent(s, user) == 20 and entry.payee == "巷口修鞋"


# --- refunds ---


BOUGHT = alipay("2026-11-08 10:00:00", "鞋店", "399.00", type="服饰装扮", order="2026110822001")
CLOSED = alipay(
    "2026-11-08 10:00:00", "鞋店", "399.00", "不计收支", order="2026110822001", status="交易关闭"
)
BACK = alipay(
    "2026-12-02 10:00:00",
    "鞋店",
    "399.00",
    "不计收支",
    type="退款",
    order="2026110822001_R1",
    status="退款成功",
)
DECEMBER = {"first": "2026-12-01", "last": "2026-12-04"}


async def test_all_paid_back_is_nothing_spent_in_whatever_bills_it_comes(s, user):
    """By the time of the first bill it may have been paid back or not."""
    for number, (one, other) in enumerate(
        [
            ([BOUGHT, BACK], []),
            ([CLOSED, BACK], []),
            ([BOUGHT], [BACK]),
            ([CLOSED], [BACK]),
            ([BACK], [BOUGHT]),
            ([BACK], [CLOSED]),
            ([BOUGHT], [CLOSED, BACK]),
        ]
    ):
        who = accounts.add_user(s, f"第{number}位").id
        for rows in filter(None, (one, other)):
            days = DECEMBER if rows == [BACK] else {}
            take(s, who, *rows, app="alipay", **days)
        assert spent(s, who) == 0, number
        assert all(cents == 0 for cents in totals(s, who).categories.values()), number


async def test_paid_back_after_the_phone_told_of_it(s, user):
    pay(s, user, "2026-11-08 10:00:05", 399, app="alipay")
    pay(s, user, "2026-12-04 15:00:00", 399, out=False, words="退款到账", app="alipay")
    take(s, user, CLOSED, BACK, app="alipay")
    assert spent(s, user) == 0 and len(book_of(s, user)) == 2


async def test_a_part_paid_back_goes_to_the_category_of_the_purchase(s, user):
    part = [*BACK]
    part[6] = "100.00"
    take(s, user, BOUGHT, part, app="alipay")
    assert totals(s, user).categories == {"购物": 29900}


async def test_not_paid_yet_and_then_paid(s, user):
    waits = [*BOUGHT]
    waits[8] = "等待付款"
    take(s, user, waits, alipay(NOON, "面馆", "18"), app="alipay")
    assert spent(s, user) == 18
    done = take(s, user, BOUGHT, app="alipay")
    assert spent(s, user) == 417
    undo(s, user, done)
    assert spent(s, user) == 18


async def test_a_line_that_was_left_out_comes_in_with_its_refund_and_goes_with_it(s, user):
    back = take(s, user, BACK, app="alipay", **DECEMBER)
    closed = take(s, user, CLOSED, app="alipay")
    assert spent(s, user) == 0 and len(book_of(s, user)) == 2
    undo(s, user, back)
    assert book_of(s, user) == []  # Nobody knows any longer that it was paid.
    again = take(s, user, BACK, app="alipay", **DECEMBER)
    assert "以前的账单里有 1 笔当时没有记" in again.text and spent(s, user) == 0
    take(s, user, BOUGHT, app="alipay", first="2026-11-02")
    undo(s, user, closed)
    undo(s, user, again)
    assert spent(s, user) == 399


async def test_what_was_said_is_what_was_paid_back(s, user):
    shoes = say(s, user, "2026-11-08 10:02:00", "鞋", 399, category="购物")
    take(s, user, CLOSED, app="alipay")
    done = take(s, user, BACK, app="alipay", **DECEMBER)
    assert spent(s, user) == 0 and len(book_of(s, user)) == 2 and shoes.payee == "鞋店"
    undo(s, user, done)
    assert book_of(s, user) == [shoes] and not shoes.paid


async def test_the_phone_tells_that_it_was_paid_after_all(s, user):
    waits = [*BOUGHT]
    waits[8] = "等待付款"
    done = take(s, user, waits, app="alipay")
    assert spent(s, user) == 0
    entry = pay(s, user, "2026-11-08 10:03:00", 399, app="alipay")
    assert spent(s, user) == 399 and (entry.payee, entry.category) == ("鞋店", "购物")
    # A later bill has it as paid, goes and comes again.
    for _ in range(2):
        paid = take(s, user, BOUGHT, app="alipay", first="2026-11-02")
        assert spent(s, user) == 399 and len(book_of(s, user)) == 1
        undo(s, user, paid)
        assert spent(s, user) == 399
    undo(s, user, done)
    assert spent(s, user) == 399


async def test_paid_a_while_after_the_order_and_then_paid_back(s, user):
    """The bill has the time of the order and calls it closed, the phone tells when it was paid."""
    pay(s, user, "2026-11-08 10:20:00", 399, app="alipay")
    take(s, user, CLOSED, alipay("2026-11-09 09:00:00", "面馆", "18"), app="alipay")
    assert spent(s, user) == 417
    back = take(s, user, BACK, app="alipay", **DECEMBER)
    assert spent(s, user) == 18 and len(book_of(s, user)) == 3
    undo(s, user, back)
    assert spent(s, user) == 417


async def test_a_refund_finds_the_purchase_that_is_in_two_bills(s, user):
    bought = wechat(NOON, "鞋店", "99.00", shop="S1")
    back = wechat("2026-11-20 10:00:00", "鞋店", "99.00", "收入", type="鞋店-退款", shop="S1")
    take(s, user, bought, last="2026-11-11")
    take(s, user, bought, last="2026-11-12")
    take(s, user, back, first="2026-11-13")
    [refund] = [entry for entry in book_of(s, user) if entry.kind == "refund"]
    lines = s.scalars(select(PaymentNotice).order_by(PaymentNotice.id)).all()
    assert refund.category == "购物" or lines[-1].refund_of == lines[0].key


# --- categories ---


async def test_a_whole_shop_at_once(s, user):
    rows = [wechat(f"2026-11-{day:02d} 12:00:00", "阿强的店", "10.00") for day in range(1, 6)]
    take(s, user, *rows[:4], wechat(NOON, "小马", "50.00", type="转账"))
    one, explained = [e for e in book_of(s, user) if e.payee == "阿强的店"][:2]
    book.change(s, user, None, explained, text="借给阿强", category="人情")
    done = book.sort_payee(s, one, "餐饮")
    assert done.text == "付给阿强的店的 3 笔都算餐饮，以后的也是"
    assert totals(s, user).categories == {"餐饮": 3000, "人情": 1000, "未分类": 5000}
    # So are those that come later, from a bill or from the phone.
    take(s, user, rows[4])
    pay(s, user, "2026-12-05 09:00:00", 10, payee="阿强的店")
    assert totals(s, user).categories["餐饮"] == 5000
    undo(s, user, done)
    assert totals(s, user).categories == {"未分类": 8000, "人情": 1000, "餐饮": 2000}
    person = next(e for e in book_of(s, user) if e.payee == "小马")
    book.change(s, user, None, person, text="还饭钱", category="餐饮")
    take(s, user, wechat("2026-11-20 12:00:00", "小马", "7.00", type="转账"))
    assert totals(s, user).unexplained == 3700  # What a person gets is each time for another thing.
    book.sort_payee(s, person, "餐饮")  # Unless the user says that it is not.
    take(s, user, wechat("2026-11-21 12:00:00", "小马", "8.00", type="转账"))
    assert totals(s, user).categories == {"未分类": 3000, "人情": 1000, "餐饮": 8500}


# --- taking back ---


async def test_what_the_user_changed_stays_unless_they_say_otherwise(s, user):
    rows = [wechat(f"2026-11-{day} 12:00:00", f"店{day}", "10.00") for day in range(10, 15)]
    done = take(s, user, *rows)
    entries = {entry.payee: entry for entry in book_of(s, user)}
    words = book.change(s, user, None, entries["店10"], text="和小马吃面")
    kind = book.change(s, user, None, entries["店11"], category="购物")
    book.change(s, user, None, entries["店12"], category="购物")
    book.sort_payee(s, entries["店13"], "餐饮")  # A rule for the shop is no change of this one.
    bill, change = imports.by_id(s, user, s.scalar(select(Bill.id)))
    found = imports.effects(s, bill, change)
    assert change is done and len(found.go) == 2 and found.said == found.others == []
    assert found.changed == [entries["店12"], entries["店11"], entries["店10"]]
    imports.let_go(s, found.changed, {book.ref(entries["店12"])})
    undo(s, user, done)
    left = {entry.payee: entry for entry in book_of(s, user)}
    assert left.keys() == {"店10", "店11"} and spent(s, user) == 20
    assert not any(entry.paid for entry in left.values()) and left["店10"].text == "和小马吃面"
    for change in (words, kind):
        with pytest.raises(NotDone, match="已经撤销"):
            undo(s, user, change)
    # The same bill again finds them, and brings back the rest, with what is known of the shop.
    take(s, user, *rows)
    again = {entry.payee: entry for entry in book_of(s, user)}
    assert spent(s, user) == 50 and len(again) == 5 and all(e.paid for e in again.values())
    assert (again["店11"].category, again["店13"].category) == ("购物", "餐饮")


@pytest.mark.parametrize("first_first", [True, False])
async def test_bills_that_overlap_are_taken_back_in_any_order(s, user, first_first):
    told = say(s, user, "2026-11-11 12:05:00", "午饭", 9)
    both = [wechat(NOON, "面馆", "18.00"), wechat("2026-11-11 12:00:00", "店", "9")]
    first = take(s, user, wechat("2026-11-09 12:00:00", "店", "5"), *both)
    second = take(s, user, *both, wechat("2026-11-12 12:00:00", "店", "7"), last="2026-12-02")
    assert "新记 1 笔，2 笔账上已经有了" in second.text and spent(s, user) == 39
    entry = next(e for e in book_of(s, user) if e.cents == 1800)
    assert len(imports.sources(s, [entry])[entry.id]["from"]) == 2
    one, other = (first, second) if first_first else (second, first)
    undo(s, user, one)
    assert spent(s, user) == (34 if first_first else 32)
    assert told.paid and told.payee == "店"  # The other one tells of it too.
    undo(s, user, other)
    assert book_of(s, user) == [told] and not told.paid and told.payee is None


async def test_a_smaller_piece_of_a_bill_is_nothing_new(s, user):
    take(s, user, wechat(NOON, "面馆", "18.00"))
    assert take(s, user, wechat(NOON, "面馆", "18.00"), first="2026-11-05") is None
    assert (
        "没有新的要记，1 笔账上已经有了"
        in take(s, user, wechat(NOON, "面馆", "18.00"), first="2026-10-05").text
    )
    assert [one["lines"] for one in imports.kept(s, user)] == [1, 1]


async def test_what_the_phone_told_is_free_again_when_its_bill_goes(s, user):
    pay(s, user, NOON, 18)
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    undo(s, user, done)
    take(s, user, wechat(NOON, "面馆", "18.00"))
    assert spent(s, user) == 18


async def test_the_memory_does_not_hear_of_bills(s, user):
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    entry = book_of(s, user)[0]
    book.sort_payee(s, entry, "餐饮")
    undo(s, user, done)
    assert changes.since(s, user, 0, skip="memory") == []


async def test_what_the_phone_told_after_the_bill_stays(s, user):
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    pay(s, user, "2026-11-10 12:10:03", 18)
    undo(s, user, done)
    assert spent(s, user) == 18


async def test_undoing_an_older_merge_puts_each_line_where_its_payment_is(s, user):
    cups = [pay(s, user, f"2026-11-10 12:{minute}:00", 25) for minute in (10, 30)]
    kept, merged = book.merge(s, user, None, cups)
    take(s, user, *(wechat(f"2026-11-10 12:{m}:01", "咖啡店", "25.00") for m in (10, 30)))
    assert spent(s, user) == 50 and len(book_of(s, user)) == 1
    undo(s, user, merged)
    lines = s.scalars(select(PaymentNotice).where(PaymentNotice.bill_id.is_not(None))).all()
    assert {line.entry_id for line in lines} == {cup.id for cup in cups}


@pytest.mark.parametrize("phone", [False, True])
async def test_what_was_put_together_is_known_when_its_bill_comes_back(s, user, phone):
    if phone:
        pay(s, user, NOON, 25)
    cups = wechat(NOON, "咖啡店", "25.00"), wechat("2026-11-10 12:30:00", "咖啡店", "25.00")
    done = take(s, user, *cups)
    kept, _ = book.merge(s, user, None, book_of(s, user))
    for _ in range(2):
        undo(s, user, done)
        assert spent(s, user) == 50 and book_of(s, user) == [kept]
        done = take(s, user, *cups)
        assert spent(s, user) == 50 and book_of(s, user) == [kept] and kept.payee == "咖啡店"


async def test_what_stayed_is_not_taken_for_the_next_payment(s, user):
    done = take(s, user, wechat(NOON, "咖啡店", "25.00"))
    [entry] = book_of(s, user)
    book.change(s, user, None, entry, text="咖啡")
    undo(s, user, done)
    # Nobody can tell whether this is the same one, so it is asked about.
    pay(s, user, "2026-11-10 12:30:00", 25)
    assert spent(s, user) == 25 and totals(s, user).waiting == 2500
    take(s, user, alipay("2026-11-10 12:10:00", "咖啡店", "25.00"), app="alipay")
    assert spent(s, user) == 50 and totals(s, user).waiting == 2500
    # The bill comes back, and there is no doubt any more.
    more = wechat(NOON, "咖啡店", "25.00"), wechat("2026-11-10 12:29:00", "咖啡店", "25.00")
    take(s, user, *more)
    assert spent(s, user) == 75 and totals(s, user).waiting == 0 and entry.paid


@pytest.mark.parametrize("words", [None, "咖啡"])
async def test_what_came_back_with_its_bill_is_not_brought_back_once_more(s, user, words):
    cups = wechat(NOON, "咖啡店", "25.00"), wechat("2026-11-10 12:30:00", "咖啡店", "25.00")
    done = take(s, user, *cups)
    kept, _ = book.merge(s, user, None, book_of(s, user))
    if words:
        book.change(s, user, None, kept, text=words)
    undo(s, user, done)
    removed = book.remove(s, None, kept)
    take(s, user, *cups)
    assert spent(s, user) == 50 and len(book_of(s, user)) == 2
    with pytest.raises(NotDone, match="又导入了"):
        undo(s, user, removed)


async def test_a_line_goes_back_to_the_entry_it_was(s, user):
    done = take(s, user, wechat(NOON, "咖啡店", "25.00"))
    [mine] = book_of(s, user)
    book.change(s, user, None, mine, text="咖啡")
    undo(s, user, done)
    other = pay(s, user, "2026-11-12 09:00:00", 25)
    _, merged = book.merge(s, user, None, [mine, other])
    take(s, user, wechat(NOON, "咖啡店", "25.00"))
    undo(s, user, merged)
    lines = select(PaymentNotice.entry_id).where(PaymentNotice.bill_id.is_not(None))
    assert s.scalar(lines) == mine.id and mine.payee == "咖啡店" and mine.paid
    assert spent(s, user) == 50 and mine.lines is None


async def test_a_hand_change_is_not_forgotten_because_of_a_later_bill(s, user):
    rows = [wechat(NOON, "店", "10.00")]
    first = take(s, user, *rows)
    [entry] = book_of(s, user)
    book.change(s, user, None, entry, category="购物")
    second = take(s, user, *rows, last="2026-12-02")
    undo(s, user, first)
    found = imports.effects(s, *imports.by_id(s, user, second.before["bill"]))
    assert found.changed == [entry] and found.go == []


async def test_what_was_removed_and_lost_its_bill_comes_back_as_it_was_said(s, user):
    told = say(s, user, "2026-11-10 12:12:00", "午饭", 18)
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    removed = book.remove(s, None, told)
    undo(s, user, done)
    undo(s, user, removed)
    assert book_of(s, user) == [told] and (told.text, told.at, told.payee) == ("午饭", None, None)


async def test_an_amount_changed_meanwhile_is_known_again_from_the_bill(s, user):
    told = say(s, user, "2026-11-10 12:12:00", "午饭", 18)
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    undo(s, user, done)
    book.change(s, user, None, told, cents=2000)
    done = take(s, user, wechat(NOON, "面馆", "18.00"))
    assert book_of(s, user) == [told] and spent(s, user) == 18
    undo(s, user, done)
    assert spent(s, user) == 20


async def test_said_abroad_after_the_bill(s, user):
    s.get_one(User, user).timezone = "America/New_York"
    take(s, user, wechat("2026-11-11 08:00:00", "川菜馆", "18.00"))
    entry = say(s, user, "2026-11-11 08:20:00", "晚饭", 18, day=date(2026, 11, 10))
    assert spent(s, user) == 18 and entry.payee == "川菜馆"


# --- any order ---


@pytest.mark.parametrize("seed", range(12))
async def test_in_any_order_each_payment_counts_once(s, user, seed):
    """Two weeks of payments with few different amounts. The phone tells of some, the user of
    some, bills with overlapping days come in between and are taken back; in the end all of it
    is in two bills, and the book has each payment once."""
    pick = random.Random(seed)
    truth = []
    for day in range(1, 15):
        minutes = sorted(pick.sample(range(8 * 60, 22 * 60, 25), pick.randrange(1, 6)))
        for minute in minutes:
            when = at(f"2026-11-{day:02d} 00:00:00") + timedelta(minutes=minute)
            truth.append((when, pick.choice(("3.00", "18.00", "25.00")), f"店{pick.randrange(4)}"))
    rows = [wechat(f"{when:%Y-%m-%d %H:%M:%S}", name, amount) for when, amount, name in truth]
    things = []
    for when, amount, _ in truth:
        cents = round(float(amount) * 100)
        if pick.random() < 0.5:
            late = when + timedelta(seconds=pick.randrange(1, 40))
            words = pick.sample(("已支付", "付款成功"), pick.randrange(1, 3))
            things += [
                ("phone", late + timedelta(seconds=n), cents, w) for n, w in enumerate(words)
            ]
        if pick.random() < 0.3:
            things.append(("say", when + timedelta(minutes=2), cents, "吃的"))
    for _ in range(4):
        start = pick.randrange(1, 12)
        things.append(("bill", at("2026-12-01 09:00:00"), start, start + pick.randrange(1, 5)))
    # What the user says is said then. The phone may have been away for weeks.
    late = {id(thing): pick.choice((0, 0, 0, 40)) for thing in things if thing[0] == "phone"}
    things.sort(key=lambda thing: thing[1] + timedelta(days=late.get(id(thing), 0)))
    taken = []
    for what, when, first, second in things:
        if what == "phone":
            told = Told(f"key-{next(numbers):06d}", "wechat", first, True, when, None, second)
            notices.notice(s, user, told)
        elif what == "say":
            with clock.moved_to(when):
                waits_for = book.save(
                    s, user, None, Said(first, "spent", "餐饮", second, when.date())
                )
                if waits_for.entry is None:  # It is another one.
                    ids = frozenset(entry.id for entry in book_of(s, user))
                    said = Said(first, "spent", "餐饮", second, when.date(), ids)
                    book.save(s, user, None, said)
        else:
            some = [
                row
                for row in rows
                if f"2026-11-{first:02d}" <= row[0][:10] <= f"2026-11-{second:02d}"
            ]
            days = {"first": f"2026-11-{first:02d}", "last": f"2026-11-{second + 1:02d}"}
            if some and (change := take(s, user, *some, **days)):
                taken.append(change)
        if taken and pick.random() < 0.1:
            undo(s, user, taken.pop(pick.randrange(len(taken))))
    half = [row for row in rows if row[0] < "2026-11-08"]
    take(s, user, *half, first="2026-11-01", last="2026-11-08")
    take(s, user, *rows, first="2026-11-01", last="2026-11-15")
    found = book_of(s, user)
    waits = waiting(s, found)
    paid = [entry for entry in found if entry.paid]
    assert sorted(entry.cents for entry in paid) == sorted(
        round(float(a) * 100) for _, a, _ in truth
    )
    # What was said and has found no payment is never more than what is asked about.
    unpaid = [entry for entry in found if not entry.paid]
    assert {entry.id for entry in unpaid} <= {other.id for other in waits.values()}


@pytest.mark.parametrize("seed", range(12))
async def test_the_book_is_right_at_every_step(s, user, seed):
    """Payments with few different amounts, some of them paid back in full. Bills of any days,
    made before or after that, come and go; the phone and the user tell of some; entries are
    changed by hand and put together. At each step the book has each payment that a bill or the
    phone tells of, once, and besides these at most what the user had a part in."""
    pick = random.Random(seed)
    start = at("2026-11-01 00:00:00")
    whens = [
        start + timedelta(days=day, minutes=minute)
        for day in range(12)
        for minute in sorted(pick.sample(range(8 * 60, 21 * 60, 25), pick.randrange(1, 4)))
    ]
    # Those paid back have an amount of their own: a refund tells of nothing else.
    back = {n: whens[n] + timedelta(days=2) for n in range(len(whens)) if pick.random() < 0.2}
    cents = [10000 + n if n in back else pick.choice((300, 1800, 2500)) for n in range(len(whens))]
    orders = [f"2026{n:010d}" for n in range(len(whens))]
    # Some are paid a while after they were ordered, and the bill has the time of the order.
    # Not the last one of a day: a bill does not say how late in the day it was made.
    days = [when.day for when in whens]
    slow = {n for n in range(len(whens) - 1) if days[n] == days[n + 1] and pick.random() < 0.3}
    paid = [when + timedelta(minutes=14 if n in slow else 0) for n, when in enumerate(whens)]
    phone_told, said, removed = set(), set(), set()
    names, live, merges, removals = {}, {}, [], []

    def line(n, status="交易成功", refund=False):
        when, order = (back[n], f"{orders[n]}_R") if refund else (whens[n], orders[n])
        way = "不计收支" if refund or status != "交易成功" else "支出"
        kind = "退款" if refund else "餐饮美食"
        text, amount = f"{when:%Y-%m-%d %H:%M:%S}", f"{cents[n] / 100:.2f}"
        return alipay(text, f"店{n % 4}", amount, way, order, type=kind, status=status)

    def bill():
        first = pick.randrange(1, 13)
        last = min(first + pick.randrange(1, 6), 15)
        days, later = range(first, last + 1), pick.random() < 0.6
        rows, facts = [], set()
        for n, when in enumerate(whens):
            if when.day in days:
                closed = (n in back and later) or pick.random() < 0.05
                rows.append(line(n, "交易关闭" if closed else "交易成功"))
                facts.add((n, "closed" if closed else "paid"))
            if n in back and later and back[n].day in days:
                rows.append(line(n, "退款成功", refund=True))
                facts.add((n, "back"))
        dates = {"first": f"2026-11-{first:02d}", "last": f"2026-11-{last:02d}"}
        if rows and (change := take(s, user, *rows, app="alipay", **dates)):
            live[change.before["bill"]] = change, facts

    def phone():
        n = pick.randrange(len(whens))
        told = Told(f"phone-{seed}-{n}", "alipay", cents[n], True, paid[n], None, "已支付")
        notices.notice(s, user, told)
        names[told.key] = n
        phone_told.add(n)

    def user_says():
        n = pick.randrange(len(whens))
        if n in said or any(n in payments(entry) for entry in book_of(s, user)):
            return
        said.add(n)
        with clock.moved_to(paid[n] + timedelta(minutes=2)):
            new = Said(cents[n], "spent", "餐饮", "吃的", whens[n].date())
            if book.save(s, user, None, new).entry is None:
                ids = frozenset(entry.id for entry in book_of(s, user))
                book.save(s, user, None, replace(new, not_same_as=ids))

    def payments(entry):
        """Which ones it is or was: 3, or -3 for the refund of it."""
        own = s.scalars(select(PaymentNotice).where(PaymentNotice.entry_id == entry.id))
        return {names[one.key] for one in own} | {names[key] for key in entry.lines or ()}

    def hand():
        if entries := book_of(s, user):
            book.change(s, user, None, pick.choice(entries), text=f"第{next(numbers)}件")

    def together():
        some = [
            one
            for one in book_of(s, user)
            if one.kind == "spent" and one.paid and not payments(one) & slow
        ]
        if len(some) > 1:
            merges.append(book.merge(s, user, None, pick.sample(some, 2))[1])

    def remove():
        if entries := book_of(s, user):
            entry = pick.choice(entries)
            removed.update(payments(entry))
            removals.append(book.remove(s, None, entry))

    def back_again():
        for some in (merges, removals):
            if some and pick.random() < 0.5:
                with suppress(NotDone), s.begin_nested():
                    undo(s, user, some.pop(pick.randrange(len(some))))

    def out():
        if live:
            undo(s, user, live.pop(pick.choice(list(live)))[0])

    for _ in range(40):
        steps = (bill, bill, bill, phone, phone, user_says, hand, together, remove, back_again)
        step = pick.choice((*steps, out, out))
        step()
        s.flush()
        s.expire_all()
        entries = {}
        for one in s.scalars(select(PaymentNotice).where(PaymentNotice.user_id == user)):
            if one.bill_id:
                n = orders.index(one.order_no[:14])
                names[one.key] = -n - 1 if one.kind == "refund" else n
            entries.setdefault(one.line_key or one.key, set()).add(one.entry_id)
        # Whatever tells of one payment points to one entry.
        assert all(len(ids) == 1 for ids in entries.values()), step.__name__

        facts = set().union(*(facts for _, facts in live.values()))
        kept = {names[key] for entry in book_of(s, user) for key in entry.lines or ()}
        refunds = {n for n, fact in facts if fact == "back"}
        sure = {n for n, fact in facts if fact == "paid"} | phone_told
        sure |= {n for n, fact in facts if fact == "closed" and n in refunds}
        sure |= {n for n in kept if n >= 0}
        refunds |= {-n - 1 for n in kept if n < 0}
        found = totals(s, user)
        at_least = sum(cents[n] for n in sure - removed)
        assert at_least <= found.spent + found.waiting, step.__name__
        # What the user changed or put together stays, also when another bill has it closed.
        mine = [payments(entry) for entry in book_of(s, user) if entry.text]
        mine += [some for entry in book_of(s, user) if len(some := payments(entry)) > 1]
        most = (sure | said | removed).union(*mine)
        assert found.spent <= sum(cents[n] for n in most if n >= 0), step.__name__
        at_least = sum(cents[n] for n in refunds if -n - 1 not in removed)
        assert at_least <= found.refunded <= sum(cents[n] for n in refunds), step.__name__


async def test_a_long_bill_takes_seconds(s, user):
    pick = random.Random(1)
    start = at("2026-01-01 08:00:00")
    rows = [
        wechat(
            f"{start + timedelta(minutes=80 * n):%Y-%m-%d %H:%M:%S}",
            f"店{pick.randrange(300)}",
            pick.choice(("3.00", "18.00", f"{pick.randrange(1, 900)}.50")),
            order=f"42{n:020d}",
        )
        for n in range(6000)
    ]
    for n in range(0, 1200, 4):
        pay(s, user, rows[n][0], float(rows[n][5][1:]))
    content = wechat_csv(rows, first="2026-01-01", last="2026-12-01")
    began = time.monotonic()
    sheet = bill_files.read(content)
    read = time.monotonic()
    bills.take_in(s, user, sheet)
    assert read - began < 3 and time.monotonic() - read < 15
    assert s.scalar(select(func.count(Entry.id))) == 6000


# --- for the assistant and the page ---


async def test_the_assistant_is_not_told_of_hundreds_of_lines(s, user):
    rows = [
        wechat(f"2026-12-{day:02d} {hour:02d}:00:00", "老街面馆", "18.00")
        for day in range(1, 5)
        for hour in range(8, 20)
    ]
    take(s, user, *rows, first="2026-12-01", last="2026-12-05")
    text = brief(s, Asking(user, "Asia/Shanghai", clock.now()))
    assert "没说明" not in text and "没弄清" not in text and len(text) < 400


async def test_over_the_wire(serve):
    async with serve(FakeModel(), [domain()]) as device:

        async def send(content, password="", name="微信账单.zip"):
            headers = {"X-Password": quote(password), "X-Name": quote(name)}
            return await device.http.post("/api/money/bills", content=content, headers=headers)

        lines = [
            wechat(f"2026-11-{day} 12:00:00", f"店{day}", "10.00", item="套餐")
            for day in range(10, 14)
        ]
        content = zipped(wechat_csv(lines), password="密码 1")
        for password, says in (("", "要密码"), ("1", "不对")):
            refused = await send(content, password)
            assert refused.status_code == 422 and says in refused.json()["detail"]
        assert (await send(b"x" * 10_000_001)).status_code == 413
        done = (await send(content, "密码 1")).json()
        assert done["month"] == "2026-11" and "新记 4 笔" in done["receipt"]["text"]
        again = (await send(content, "密码 1")).json()
        assert again["receipt"] is None and "没有新的" in again["said"]

        book = (await device.http.get("/api/money?month=2026-11")).json()
        [bill] = book["bills"]
        assert (bill["name"], bill["called"]) == ("微信账单.zip", "微信账单（11月1日到11月30日）")
        assert (bill["lines"], bill["in_the_book"]) == (4, 4)
        first, second, *_ = book["entries"]
        assert first["from"] == ["微信账单（11月1日到11月30日）"] and first["item"] == "套餐"
        for entry in (first, second):
            new = {"category": "购物"}
            await device.http.patch(f"/api/money/entries/{entry['id']}", json=new)
        all_of_it = {"id": first["id"], "category": "餐饮"}
        sorted_ = (await device.http.post("/api/money/sort", json=all_of_it)).json()
        assert sorted_["receipt"]["text"] == "付给店13的 1 笔都算餐饮，以后的也是"

        what = (await device.http.get(f"/api/money/bills/{bill['id']}")).json()
        assert (what["go"], what["said"], what["others"]) == (2, 0, 0)
        assert [entry["id"] for entry in what["changed"]] == [first["id"], second["id"]]
        gone = await device.http.post(
            f"/api/money/bills/{bill['id']}/undo", json={"also": [second["id"]]}
        )
        assert gone.json()["receipt"]["undone"]
        book = (await device.http.get("/api/money?month=2026-11")).json()
        assert [entry["id"] for entry in book["entries"]] == [first["id"]] and book["bills"] == []
        assert (await device.http.get(f"/api/money/bills/{bill['id']}")).status_code == 409
        assert (await send(content, "密码 1")).json()["receipt"]
    # Nor can anybody else see it or take it out.
    async with serve(FakeModel(), [domain()], name="小马") as device:
        url = f"/api/money/bills/{bill['id'] + 1}"
        assert (await device.http.get(url)).status_code == 409
        assert (await device.http.post(f"{url}/undo", json={})).status_code == 409


async def test_a_bill_is_kept_by_what_it_says(s, user):
    take(s, user, wechat(NOON, "面馆", "18.00"))
    bill = s.scalars(select(Bill)).one()
    assert (bill.first, bill.last) == (date(2026, 11, 1), date(2026, 11, 30))
    assert bill.until == at(NOON)
