"""What is noticed in the payments: what may be looked at, and what they bear out."""

import json
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from app.accounts import service as accounts
from app.core import clock
from app.domains.money import bill_files, bills, book, queries
from app.domains.money.models import CHINA
from app.domains.money.noticing import notice
from app.domains.money.patterns import Book, Compare, Count, Find, shown
from app.domains.money.queries import Payment, Where
from app.llm.model import ModelError, ToolCall
from tests.bill_samples import alipay, alipay_csv, wechat, wechat_csv
from tests.conftest import FakeModel, Says

pytestmark = pytest.mark.anyio
FIRST, TODAY = date(2026, 9, 1), date(2026, 12, 20)
DAY = timedelta(days=1)


def paid(day, payee="面馆", yuan=20, hour=12, item=None, category=None):
    return Payment(0, day, hour, round(yuan * 100), payee, item, None, category)


def a_book(*payments, covered=lambda first, last: True):
    rows = sorted(payments, key=lambda p: p.day)
    rows = [replace(p, id=n) for n, p in enumerate(rows, 1)]
    return Book(rows, FIRST, TODAY, covered)


def every(days, times, first=FIRST, **more):
    return [paid(first + n * days * DAY, **more) for n in range(times)]


def test_conditions():
    late, noon = paid(FIRST, hour=0), paid(FIRST, hour=12)
    unknown, dear = paid(FIRST, hour=None), paid(FIRST + DAY, "超市", 300, item="猫粮")
    all_ = [late, noon, unknown, dear]
    assert queries.matching(all_, Where(from_hour=23, to_hour=5)) == [late]
    assert queries.matching(all_, Where(from_hour=11, to_hour=13)) == [noon, dear]
    assert queries.matching(all_, Where(words="猫粮 狗粮")) == [dear]
    assert queries.matching(all_, Where(least=200)) == [dear]
    assert queries.matching(all_, Where(weekdays=[FIRST.isoweekday()])) == [late, noon, unknown]
    assert queries.matching(all_, Where(category="未分类")) == all_


def test_money_that_came_back_is_no_visit():
    sums = queries.add([paid(FIRST, yuan=100), paid(FIRST + DAY, yuan=-40)])
    assert (sums.times, sums.days, sums.cents) == (1, 1, 6000)


def test_a_part_is_told_with_the_whole():
    found = queries.count(
        [paid(FIRST, hour=23), paid(FIRST, hour=9), paid(FIRST, hour=None)], Where(from_hour=22)
    )
    assert found["found"]["times"] == 1
    assert found["of_all"]["times"] == 3
    assert "1 笔不知道几点" in found["no_time"]


def test_a_habit_needs_days_weeks_and_both_halves():
    assert shown("habit", Find(words="面馆"), a_book(*every(12, 9)))
    assert not shown("habit", Find(words="面馆"), a_book(*every(12, 3)))
    # Four days of one trip.
    assert not shown("habit", Find(words="面馆"), a_book(*every(1, 7, first=date(2026, 12, 1))))
    # All of it lately.
    assert not shown("habit", Find(words="面馆"), a_book(*every(7, 5, first=date(2026, 11, 14))))
    # That they buy things at all.
    assert not shown("habit", Find(), a_book(*every(12, 9)))


def test_often_is_not_now_and_then_and_an_evening_has_an_end():
    assert not shown("habit", Find(words="面馆"), a_book(*every(27, 5)))
    late = a_book(*every(12, 9, payee="滴滴", hour=23))
    assert not shown("habit", Find(words="滴滴", from_hour=17, to_hour=10), late)


def test_a_condition_has_to_be_most_of_it():
    late = every(12, 9, payee="滴滴", hour=23)
    asked = Find(words="滴滴", from_hour=22)
    assert "9 次里有 9 次在22 点到 24 点" in shown("habit", asked, a_book(*late)).figures
    by_day = [replace(p, hour=9, day=p.day + DAY) for p in late]
    assert not shown("habit", asked, a_book(*late, *by_day))


def test_a_condition_has_to_say_more_than_all_the_rest_does():
    """Most of what anybody pays for is on weekdays."""
    weekdays = [FIRST + n * DAY for n in range(100) if (FIRST + n * DAY).weekday() < 5]
    rest = [paid(day, "超市") for day in weekdays]
    asked = Find(words="地铁", weekdays=[1, 2, 3, 4, 5])
    trips = [paid(day, "地铁") for day in weekdays[::3]]
    assert not shown("habit", asked, a_book(*rest, *trips))
    weekend = [paid(FIRST + n * DAY, "超市") for n in range(100)]
    assert shown("habit", asked, a_book(*weekend, *weekend, *trips))


def test_something_fixed_comes_every_month_alike():
    monthly = [paid(date(2026, m, 5), "会员", 25) for m in (9, 10, 11, 12)]
    found = shown("fixed", Find(words="会员"), a_book(*monthly))
    assert found.figures == "连着 4 个月都有，每次约 25.00 元"
    assert not shown("fixed", Find(words="会员"), a_book(monthly[0], *monthly[2:]))
    assert not shown(
        "fixed", Find(words="会员"), a_book(*monthly[:3], replace(monthly[3], cents=9900))
    )


def test_a_change_needs_both_bills():
    more = every(2, 12, first=date(2026, 11, 20))
    asked = Compare(
        where=Where(words="面馆"),
        before_first=date(2026, 10, 1),
        before_last=date(2026, 10, 31),
        after_first=date(2026, 11, 15),
        after_last=date(2026, 12, 15),
    )
    assert "0 次" in shown("change", asked, a_book(*more)).figures
    without = a_book(*more, covered=lambda first, last: first > date(2026, 11, 1))
    assert not shown("change", asked, without)
    assert "不能比" in without.answer("compare", asked)["not_comparable"]
    assert not shown("change", asked, a_book(*every(3, 36)))


def test_new_is_what_never_was_before():
    lately = every(14, 3, first=date(2026, 11, 8), payee="京东", item="猫粮")
    assert "11月8日以来 3 次" in shown("new", Count(words="猫粮"), a_book(*lately)).figures
    once = paid(date(2026, 9, 3), "超市", item="猫粮")
    assert not shown("new", Count(words="猫粮"), a_book(once, *lately))
    # Asked only about the time since, it still is not new.
    asked = Count(words="猫粮", first=date(2026, 11, 1))
    assert not shown("new", asked, a_book(once, *lately))


def test_what_is_over_is_not_told_any_longer():
    asked = Find(words="面馆", first=FIRST, last=date(2026, 11, 1))
    here = a_book(*every(7, 8))
    assert shown("habit", asked, here)
    assert not shown("habit", asked, replace(here, today=date(2027, 3, 1)))


def test_a_later_bill_does_not_spoil_a_finding():
    first = shown("habit", Find(words="面馆"), a_book(*every(12, 9)))
    again = shown(
        "habit", Find(words="面馆"), a_book(*every(12, 9), *every(30, 3, first=FIRST + DAY))
    )
    assert first.figures != again.figures


# --- what may be looked at ---


@pytest.fixture
def s(db):
    with db.begin() as session:
        yield session


def take(s, user, rows, app="wechat"):
    whole = wechat_csv if app == "wechat" else alipay_csv
    with clock.moved_to(datetime(2026, 12, 20, 12, tzinfo=CHINA)):
        bills.take_in(s, user, bill_files.read(whole(rows)))


def read(s, user):
    found = queries.read(s, user, FIRST, TODAY)
    return [p.payee for p in found.payments], found.private


def test_nobody_draws_conclusions_from_these(s):
    user = accounts.add_user(s, "小林").id
    when = "2026-11-0{} 12:00:00"
    rows = [
        wechat(when.format(1), "巷口面馆", "18.00", item="牛肉面"),
        wechat(when.format(2), "康宁大药房", "35.00"),
        wechat(when.format(3), "某某商城", "49.00", item="验孕棒"),
        wechat(when.format(4), "阿宁", "500.00", type="转账", item="转账备注:生日"),
        wechat(when.format(5), "李某", "9.00", type="二维码收款", item="收款方备注:二维码收款"),
        wechat(when.format(6), "李记面馆", "9.00", type="二维码收款", item="收款方备注:二维码收款"),
    ]
    take(s, user, rows)
    assert read(s, user) == (["巷口面馆", "李记面馆"], 4)


def test_who_was_paid_is_known_of_older_lines_too(s):
    user = accounts.add_user(s, "小林").id
    take(s, user, [wechat("2026-11-04 12:00:00", "阿宁", "500.00", type="转账", item="转账")])
    for line in s.query(bills.PaymentNotice):
        assert line.person is True
        line.person = None
    s.flush()
    assert read(s, user) == ([], 1)


def test_what_was_bought_and_when_come_from_the_bill(s):
    user = accounts.add_user(s, "小林", timezone="Australia/Sydney").id
    row = alipay("2026-11-02 23:30:00", "某某旗舰店", "80.00", type="宠物", item="成猫粮 2kg")
    take(s, user, [row], "alipay")
    [found] = queries.read(s, user, FIRST, TODAY).payments
    # Not the next morning: the day is the one in China, so the hour is, too.
    assert (found.day, found.hour, found.item) == (date(2026, 11, 2), 23, "成猫粮 2kg")


def test_what_may_be_there_twice_is_not_counted(s):
    user = accounts.add_user(s, "小林").id
    with clock.moved_to(datetime(2026, 11, 2, 20, tzinfo=CHINA)):
        book.save(s, user, None, book.Said(1900, "spent", "餐饮", "吃面", date(2026, 11, 2)))
    take(s, user, [wechat("2026-11-02 12:00:00", "巷口面馆", "18.50", item="牛肉面")])
    found = queries.read(s, user, FIRST, TODAY)
    assert (len(found.payments), found.private) == (1, 0)


# --- what the model says ---


def finds(*new, keep=()):
    return Says(json.dumps({"keep": list(keep), "new": list(new)}, ensure_ascii=False))


def asks(number, name, **arguments):
    return ToolCall(f"c{number}", name, json.dumps(arguments, ensure_ascii=False))


def new(text, evidence="q1", kind="habit"):
    return {"text": text, "kind": kind, "evidence": evidence}


async def test_what_it_says_has_to_be_borne_out():
    model = FakeModel(
        Says("", asks(1, "find", words="面馆"), asks(2, "find", words="书店")),
        *2
        * [
            finds(
                new("常去面馆"),
                new("常去书店", "q2"),
                new("常去面馆，一共 9 次"),
                new("喜欢吃面"),
                new("常去面馆附近", "q7"),
            )
        ],
    )
    found = await notice(model, a_book(*every(12, 9)))
    assert [one.text for one in found.new] == ["常去面馆"]
    assert found.new[0].asked.first == FIRST  # So it stays about the same time.
    assert len(found.refused) == 4
    result = json.loads(model.asked[1][-2]["content"])
    assert result["id"] == "q1" and result["found"]["times"] == 9


async def test_it_does_not_name_people():
    book_ = a_book(*every(12, 9, payee="王小明"))
    model = FakeModel(
        Says("", asks(1, "find", words="王小明")), *[finds(new("常付钱给王小明"))] * 2
    )
    found = await notice(model, book_)
    assert not found.new


async def test_a_wrong_question_is_answered_and_not_numbered():
    model = FakeModel(
        Says("", asks(1, "find", from_hour=77), asks(2, "nonsense"), asks(3, "find", words="面馆")),
        finds(new("常去面馆")),
    )
    assert (await notice(model, a_book(*every(12, 9)))).new


async def test_it_may_only_keep_what_there_was():
    model = FakeModel(finds(keep=["f1", "f9"]))
    found = await notice(model, a_book(*every(12, 9)), known=[("f1", "常去面馆")])
    assert found.keep == {"f1"}


async def test_it_has_to_come_to_an_end():
    asking = [Says("", asks(1, "find", words="面馆")) for _ in range(20)]
    model = FakeModel(*asking)
    with pytest.raises(ModelError):
        await notice(model, a_book(*every(12, 9)))
    assert model.may_call == [True] * 8 + [False] * 2


async def test_it_may_put_right_what_was_not_borne_out():
    late = a_book(*every(12, 9, payee="滴滴", hour=23))
    model = FakeModel(
        Says("", asks(1, "find", words="滴滴")),
        finds(new("打车多半在深夜")),
        Says("", asks(2, "find", words="滴滴", from_hour=22, to_hour=5)),
        finds(new("打车多半在深夜", "q2")),
    )
    [found] = (await notice(model, late)).new
    assert "9 次里有 9 次" in found.shown.figures
    assert "查询里却没有这个条件" in model.asked[2][-1]["content"]


async def test_it_is_told_only_once():
    model = FakeModel(Says("", asks(1, "find", words="书店")), *[finds(new("常去书店"))] * 5)
    assert not (await notice(model, a_book(*every(12, 9)))).new
    assert len(model.asked) == 3


def test_a_quiet_month_is_no_change():
    asked = Compare(
        where=Where(words="面馆"),
        before_first=date(2026, 9, 20),
        before_last=date(2026, 11, 19),
        after_first=date(2026, 11, 20),
        after_last=date(2026, 12, 19),
    )
    few = [*every(20, 3, first=date(2026, 9, 21)), *every(4, 7, first=date(2026, 11, 21))]
    assert not shown("change", asked, a_book(*few))
    many = [*every(12, 5, first=date(2026, 9, 21)), *every(1, 20, first=date(2026, 11, 21))]
    assert shown("change", asked, a_book(*many))


async def test_a_missing_bracket_is_asked_for_once_more():
    model = FakeModel(Says("没有什么值得说的"), finds())
    assert not (await notice(model, a_book(*every(12, 9)))).new


def test_a_week_has_seven_days():
    for wrong in ([0, 6], [6, 8]):
        with pytest.raises(ValueError):
            Find(words="面馆", weekdays=wrong)
