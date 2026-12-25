"""The book: one entry for each payment, and totals that are the sum of the rows."""

import json
import random
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.accounts import service as accounts
from app.chat.engine import UNCHECKED
from app.core import clock
from app.core.errors import NotDone
from app.domains.money import book, notices, tools
from app.domains.money.book import Said
from app.domains.money.domain import brief, domain
from app.domains.money.models import PaymentNotice
from app.domains.money.notices import Told
from app.domains.money.same import waiting
from app.domains.money.totals import add_up, between
from app.domains.money.words import likely
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.domain import Asking
from app.llm.model import ModelError
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio
ZONE = ZoneInfo("Asia/Shanghai")
TODAY = date(2026, 12, 23)
UNDO = domain().undo


def at(hour, minute=0, day=23):
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


@pytest.fixture
def user(db):
    with db.begin() as session:
        return accounts.add_user(session, "小林").id


@pytest.fixture(autouse=True)
def afternoon():
    with clock.moved_to(at(13)):
        yield


@pytest.fixture
def s(db):
    with db.begin() as session:
        yield session


def say(s, user, text, amount, kind="spent", day=TODAY, category="餐饮", other=()):
    said = Said(round(amount * 100), kind, category, text, day, frozenset(other))
    return book.save(s, user, None, said)


numbers = iter(range(10**9))


def pay(s, user, amount, when=None, out=True, payee=None, words="已支付", key=None, app="wechat"):
    key = key or f"key-{next(numbers):06d}"
    when = when or at(12, 30)
    return notices.notice(s, user, Told(key, app, round(amount * 100), out, when, payee, words))


def totals(s, user, first=date(2026, 12, 1), last=date(2026, 12, 31)):
    rows = between(s, user, first, last)
    return add_up(rows, waiting(s, rows))


def spent(s, user):
    return totals(s, user).net / 100


def undo(s, user, change):
    return changes.undo(s, user, change.id, UNDO)


# --- the same payment, once ---


def test_the_notice_after_the_words(s, user):
    said = say(s, user, "午饭", 25)
    assert said.receipt.text == "记了支出：午饭 25.00 元（餐饮，12月23日）"
    entry, new = pay(s, user, 25, at(12, 58), payee="老街面馆")
    assert new and entry is said.entry and spent(s, user) == 25
    assert entry.payee == "老街面馆" and entry.text == "午饭"


def test_the_words_after_the_notice(s, user):
    entry, _ = pay(s, user, 25, payee="滴滴出行")
    assert entry.category == "交通" and spent(s, user) == 25
    said = say(s, user, "打车", 25, category="交通")
    assert said.entry is entry and spent(s, user) == 25
    assert said.receipt.text == "12:30 付给滴滴出行 25.00 元，是打车（交通，12月23日）"
    undo(s, user, said.receipt)
    assert entry.text is None and spent(s, user) == 25


def test_the_same_notice_again(s, user):
    first = pay(s, user, 25, key="the-same-key")
    assert pay(s, user, 25, key="the-same-key") == (first[0], False)
    receipt = book.remove(s, None, first[0])
    # Removed by the user: it does not come back.
    assert pay(s, user, 25, key="the-same-key") == (None, False)
    assert spent(s, user) == 0
    undo(s, user, receipt)
    assert spent(s, user) == 25


def test_one_payment_told_of_in_two_ways(s, user):
    one = pay(s, user, 18, at(12, 30), words="已支付")[0]
    assert pay(s, user, 18, at(12, 31), words="付款成功")[0] is one
    # In the same words it is another coffee, which may be told of twice as well.
    two = pay(s, user, 18, at(12, 31), words="已支付")[0]
    assert two is not one
    assert pay(s, user, 18, at(12, 31), words="付款成功")[0] is two
    assert spent(s, user) == 36


def test_two_payees_are_two_payments(s, user):
    one = pay(s, user, 18, payee="甲店", words="已支付")[0]
    assert pay(s, user, 18, payee="乙店", words="付款成功")[0] is not one


@pytest.mark.parametrize(
    ("paid", "said_at", "day", "same"),
    [
        (at(23, 50), at(0, 20, 24), 24, True),  # Told of after midnight, as today
        (at(23, 50), at(0, 20, 24), 23, True),
        (at(12, 30), at(20, 0), 23, True),
        (at(12, 30), at(20, 0, 24), 23, True),  # "yesterday"
        (at(12, 30), at(20, 0, 24), 24, False),
        (at(19, 0), at(12, 0), 23, False),  # Lunch, and then dinner at the same price
        (at(12, 3), at(12, 0), 23, True),
    ],
)
@pytest.mark.parametrize("notice_first", [True, False])
def test_the_time_has_to_fit(s, user, paid, said_at, day, same, notice_first):
    """The same rule, whichever of the two came in first."""

    def words():
        with clock.moved_to(said_at):
            say(s, user, "打车", 30, day=date(2026, 12, day))

    if notice_first:
        if said_at < paid:
            pytest.skip("cannot be")
        pay(s, user, 30, paid)
        words()
    else:
        words()
        pay(s, user, 30, paid)
    assert spent(s, user) == (30 if same else 60)


def test_a_round_amount_and_then_the_notice(s, user):
    lunch = say(s, user, "午饭", 30).entry
    paid = pay(s, user, 28.5, at(12, 59))[0]
    # Shown, but not added: it may be the same.
    assert spent(s, user) == 30 and totals(s, user).waiting == 2850
    # Only one of them waits for the lunch.
    pay(s, user, 29, at(12, 59))
    assert spent(s, user) == 59
    kept, receipt = book.merge(s, user, None, [lunch, paid])
    assert kept is lunch and lunch.cents == 2850 and lunch.text == "午饭"
    assert spent(s, user) == 57.5 and totals(s, user).waiting == 0
    undo(s, user, receipt)
    assert spent(s, user) == 59 and totals(s, user).waiting == 2850


def test_words_alone_do_not_make_it_another_one(s, user):
    say(s, user, "午饭", 30)
    paid = pay(s, user, 28.5, at(12, 59))[0]
    book.change(s, user, None, paid, text="午饭")
    assert spent(s, user) == 30
    receipt = book.change(s, user, None, paid, separate=True)
    assert spent(s, user) == 58.5 and receipt.text.startswith("是另外一笔")
    undo(s, user, receipt)
    assert spent(s, user) == 30


@pytest.mark.parametrize("gone", ["removed", "undone", "own notice", "corrected"])
def test_what_waits_counts_when_the_other_is_gone(s, user, gone):
    lunch = say(s, user, "午饭", 30)
    pay(s, user, 28.5, at(12, 59))
    if gone == "removed":
        book.remove(s, None, lunch.entry)
    elif gone == "undone":
        undo(s, user, lunch.receipt)
    elif gone == "own notice":
        pay(s, user, 30, at(12, 59))
    else:
        book.change(s, user, None, lunch.entry, cents=5000)
    left = {"removed": 28.5, "undone": 28.5, "own notice": 58.5, "corrected": 78.5}
    assert spent(s, user) == left[gone] and totals(s, user).waiting == 0


def test_a_round_amount_after_the_notice(s, user):
    paid = pay(s, user, 28.5)[0]
    came = say(s, user, "午饭", 30)
    assert came.entry is None and came.looks_like == (paid,) and spent(s, user) == 28.5
    # Not the same: once that is said, both count.
    assert say(s, user, "买水果", 30, other=[paid.id]).entry and spent(s, user) == 58.5
    # An exact amount is meant exactly.
    assert say(s, user, "买花", 29.9).entry


def test_several_payments_told_of_as_one(s, user):
    cups = [pay(s, user, 25, at(12, minute))[0] for minute in (20, 22)]
    pay(s, user, 3, at(8))
    came = say(s, user, "两杯咖啡", 50)
    assert came.entry is None and came.looks_like == tuple(cups) and spent(s, user) == 53
    assert say(s, user, "买书", 50, other=[cup.id for cup in cups]).entry
    # Two that have nothing to do with each other are not taken for one.
    pay(s, user, 17, at(9), payee="甲店")
    assert say(s, user, "午饭", 20).entry


def test_the_same_words_twice(s, user):
    lunch = say(s, user, "午饭", 25).entry
    came = say(s, user, "中午吃饭", 25)
    assert came.entry is None and came.looks_like == (lunch,)
    assert say(s, user, "请同事吃饭", 25, other=[lunch.id]).entry and spent(s, user) == 50


def test_the_second_ride_has_its_own_notice(s, user):
    pay(s, user, 3, at(8))
    say(s, user, "地铁", 3, category="交通")
    second = pay(s, user, 3, at(12, 50))[0]
    assert say(s, user, "地铁", 3, category="交通").entry is second
    assert spent(s, user) == 6


def test_not_the_ride_but_the_fruit(s, user):
    ride = pay(s, user, 25, payee="滴滴出行")[0]
    said = say(s, user, "水果", 25)
    assert said.entry is ride
    undo(s, user, said.receipt)
    assert say(s, user, "水果", 25, other=[ride.id]).entry is not ride
    assert spent(s, user) == 50


def test_a_corrected_amount_finds_its_notice(s, user):
    said = say(s, user, "晚饭", 25).entry
    paid = pay(s, user, 35, at(12, 59))[0]
    book.change(s, user, None, said, cents=3500)
    assert book.alike(s, said) == [paid]
    book.merge(s, user, None, [said, paid])
    assert spent(s, user) == 35
    with pytest.raises(NotDone, match=r"35\.00 元，不能改"):
        book.change(s, user, None, said, cents=3000)


def test_corrected_to_the_very_amount_that_waits(s, user):
    lunch = say(s, user, "午饭", 30).entry
    paid = pay(s, user, 28.5, at(12, 59))[0]
    book.change(s, user, None, lunch, cents=2850)
    assert spent(s, user) == 28.5 and book.alike(s, lunch) == [paid]


def test_two_that_wait_for_the_same_one(s, user):
    say(s, user, "午饭", 30)
    first = pay(s, user, 28.5, at(12, 59))[0]
    receipt = book.change(s, user, None, first, separate=True)
    second = pay(s, user, 29, at(12, 59))[0]
    undo(s, user, receipt)
    assert spent(s, user) == 30 and set(waiting(s, [first, second])) == {first.id, second.id}


def test_two_paid_and_told_of_as_one(s, user):
    cups = [pay(s, user, 18, at(12, m))[0] for m in (30, 40)]
    both = say(s, user, "两杯咖啡", 36, other=[cup.id for cup in cups]).entry
    assert spent(s, user) == 72
    kept, _ = book.merge(s, user, None, [*cups, both])
    assert kept is both and spent(s, user) == 36


def test_what_cannot_be_merged(s, user):
    spent_one, refund = say(s, user, "鞋", 200).entry, say(s, user, "退鞋", 200, "refund").entry
    with pytest.raises(NotDone, match="付出去"):
        book.merge(s, user, None, [spent_one, refund])
    with pytest.raises(NotDone, match="至少"):
        book.merge(s, user, None, [refund, refund])
    with pytest.raises(NotDone, match="不知道哪个对"):
        book.merge(s, user, None, [spent_one, say(s, user, "袜子", 20).entry])


# --- taking back ---


def test_a_refund_goes_where_the_purchase_was(db, user):
    with db.begin() as s:
        say(s, user, "给外孙女买小鞋", 49.9, day=TODAY - timedelta(days=9), category="人情")
        say(s, user, "吃饭", 50, day=TODAY - timedelta(days=3))

        def back(text, amount):
            return say(s, user, text, amount, "refund", category="购物").entry.category

        assert back("鞋小了退回去", 49.9) == "人情"
        # The same amount by chance, and only a part of it: as the assistant said.
        assert back("退杯子", 50) == "购物"
        assert back("小鞋商家退了一部分", 20) == "购物"
        # Two that differ: nobody can know.
        say(s, user, "小鞋垫", 30, category="人情")
        say(s, user, "球鞋清洗", 30, day=TODAY - timedelta(days=5), category="住房")
        assert back("鞋的钱退了", 30) == "购物"


def test_undoing_the_words_leaves_the_payment(s, user):
    said = say(s, user, "午饭", 25)
    pay(s, user, 25, at(12, 58), payee="滴滴出行")
    undo(s, user, said.receipt)
    # What kind of payment it is says enough.
    assert spent(s, user) == 25 and totals(s, user).unexplained == 0
    assert said.entry.category == "交通"
    said = say(s, user, "晚饭", 30)
    pay(s, user, 30, at(12, 59), payee="老王")
    undo(s, user, said.receipt)
    assert said.entry.category is None and totals(s, user).unexplained == 3000


def test_undoing_after_a_merge(s, user):
    first = say(s, user, "午饭", 25)
    second = say(s, user, "请客", 25, other=[first.entry.id])
    kept, merged = book.merge(s, user, None, [first.entry, second.entry])
    assert kept is first.entry
    # Neither of the two may be taken back before the merge is.
    with pytest.raises(NotDone):
        undo(s, user, second.receipt)
    with pytest.raises(NotDone):
        undo(s, user, first.receipt)
    undo(s, user, merged)
    assert spent(s, user) == 50
    undo(s, user, second.receipt)
    undo(s, user, first.receipt)
    assert spent(s, user) == 0


def test_a_merge_inside_a_merge(s, user):
    three = pay(s, user, 25, at(8), payee="甲店")[0]
    one = say(s, user, "午饭", 25, other=[three.id]).entry
    two = say(s, user, "吃饭", 25, other=[three.id, one.id]).entry
    inner = book.merge(s, user, None, [two, three])[1]
    outer = book.merge(s, user, None, [one, two])[1]
    with pytest.raises(NotDone, match="先撤销"):
        undo(s, user, inner)
    undo(s, user, outer)
    undo(s, user, inner)
    assert spent(s, user) == 75 and three.paid and not one.paid


def test_told_of_once_more_after_a_merge(s, user):
    lunch = say(s, user, "午饭", 30).entry
    paid = pay(s, user, 28.5, at(12, 58))[0]
    merged = book.merge(s, user, None, [lunch, paid])[1]
    assert pay(s, user, 28.5, at(12, 59), words="付款成功")[0] is lunch
    undo(s, user, merged)
    owners = set(s.scalars(select(PaymentNotice.entry_id)))
    assert owners == {paid.id} and not lunch.paid and spent(s, user) == 30


def test_removed_and_then_paid(s, user):
    lunch = say(s, user, "午饭", 25).entry
    removed = book.remove(s, None, lunch)
    pay(s, user, 25, at(12, 58))
    with pytest.raises(NotDone, match="付款记录"):
        undo(s, user, removed)
    assert spent(s, user) == 25


def test_a_change_from_before_the_notice(s, user):
    lunch = say(s, user, "午饭", 25).entry
    dearer = book.change(s, user, None, lunch, cents=3000)
    renamed = book.change(s, user, None, lunch, text="和小陈吃饭")
    pay(s, user, 30, at(12, 58), payee="老街面馆")
    undo(s, user, renamed)
    assert lunch.text == "午饭" and lunch.paid and lunch.payee == "老街面馆"
    with pytest.raises(NotDone, match=r"30\.00"):
        undo(s, user, dearer)


# --- what counts ---


@pytest.mark.parametrize(
    ("notice", "kind", "category"),
    [
        ({"payee": "瑞幸咖啡"}, "spent", "餐饮"),
        ({"payee": "张三"}, "spent", None),
        ({"payee": "花呗", "words": "还款成功"}, "moved_out", None),
        ({"payee": "信用卡还款"}, "moved_out", None),
        ({"payee": "中国移动话费充值"}, "spent", "水电通讯"),
        ({"payee": "零钱充值"}, "moved_out", None),
        ({"out": False, "words": "到账"}, "received", None),
        ({"out": False, "words": "退款"}, "refund", None),
    ],
)
def test_what_a_notice_is(s, user, notice, kind, category):
    entry = pay(s, user, 100, **notice)[0]
    assert (entry.kind, entry.category) == (kind, category)


def test_a_payee_known_from_before(s, user):
    entry = pay(s, user, 60, at(9), payee="张三")[0]
    book.change(s, user, None, entry, text="理发", category="购物")
    assert pay(s, user, 45, payee="张三")[0].category == "购物"


def test_totals(s, user):
    say(s, user, "饭局", 200)
    say(s, user, "小陈还饭钱", 150, "refund")
    say(s, user, "工资", 9000, "earned", category="其他")
    say(s, user, "转到存款", 3000, "moved_out")
    pay(s, user, 88, out=False, words="到账")
    pay(s, user, 12.34)
    found = totals(s, user)
    assert (found.net, found.spent, found.refunded) == (6234, 21234, 15000)
    assert (found.earned, found.received, found.unexplained) == (900000, 8800, 1234)
    assert found.categories == {"餐饮": 5000, "未分类": 1234}


@pytest.mark.parametrize("seed", range(16))
def test_whatever_happens_the_sum_is_the_sum_of_the_rows(s, user, seed):
    """Hundreds of things in any order; then all is taken back, newest first, and what is left
    are the payments the phone told of, each of them once."""
    pick = random.Random(seed)
    told: dict[str, Told] = {}
    when = at(8)
    for number in range(80):
        when += timedelta(minutes=pick.randrange(1, 90))
        with clock.moved_to(when):
            today = when.date()
            rows = between(s, user, date(2026, 12, 1), date(2027, 1, 31))
            what = pick.choice(
                ("say", "say", "pay", "pay", "again", "change", "merge", "remove", "undo")
            )
            try:
                if what == "say":
                    say(
                        s, user, pick.choice("甲乙丙丁"), pick.choice((18, 28.5, 30, 30)), day=today
                    )
                elif what == "pay":
                    paid = when - timedelta(minutes=pick.randrange(0, 300))
                    cents = pick.choice((1800, 2850, 2900, 3000))
                    # Even seeds: no payment is told of twice, so the sums can be compared.
                    words = pick.choice(("已支付", "付款成功")) if seed % 2 else "已支付"
                    key = f"seed-{seed}-{number}"
                    told[key] = Told(key, "wechat", cents, True, paid, None, words)
                    notices.notice(s, user, told[key])
                elif what == "again" and told:
                    assert notices.notice(s, user, pick.choice(list(told.values())))[1] is False
                elif what == "change" and rows:
                    new = {"cents": 3000} if pick.random() < 0.4 else {"text": "戊"}
                    separate = pick.random() < 0.3
                    book.change(s, user, None, pick.choice(rows), separate=separate, **new)
                elif what == "merge" and len(rows) > 1:
                    book.merge(s, user, None, pick.sample(rows, 2))
                elif what == "remove" and rows:
                    book.remove(s, None, pick.choice(rows))
                elif what == "undo":
                    open_ones = select(Change).where(
                        Change.undone_at.is_(None), Change.before.is_not(None)
                    )
                    if done := s.scalars(open_ones.order_by(Change.id)).all():
                        with s.begin_nested():
                            undo(s, user, pick.choice(done))
            except NotDone:
                pass
        rows = between(s, user, date(2026, 12, 1), date(2027, 1, 31))
        waits = waiting(s, rows)
        found = add_up(rows, waits)
        assert found.net == sum(row.cents for row in rows if row.id not in waits)
        assert found.net + found.waiting == sum(row.cents for row in rows)
        assert sum(found.categories.values()) == found.net
        # No notice tells of an entry that says something else.
        for row in rows:
            own = s.scalars(select(PaymentNotice).where(PaymentNotice.entry_id == row.id)).all()
            assert bool(own) == row.paid
            if own and seed % 2 == 0:
                assert row.cents == sum(notice.cents for notice in own)
    left = s.scalars(select(Change).where(Change.undone_at.is_(None)).order_by(Change.id.desc()))
    refused = 0
    for change in left.all():
        if change.kind == "money.undone":
            continue
        try:
            with s.begin_nested():
                undo(s, user, change)
        except NotDone:
            refused += 1
    assert s.scalar(select(func.count()).select_from(PaymentNotice)) == len(told)
    rows = between(s, user, date(2026, 12, 1), date(2027, 1, 31))
    with_notice = set(s.scalars(select(PaymentNotice.entry_id)))
    if not refused:
        assert {row.id for row in rows} == with_notice
        if seed % 2 == 0:
            assert sum(row.cents for row in rows) == sum(one.cents for one in told.values())


# --- through the chat and from the phone ---


def asking(user):
    return Asking(user, "Asia/Shanghai", clock.now())


def entries(*items):
    usual = {"kind": "spent", "category": "餐饮", "day": "2026-12-23"}
    return tools.SaveEntries.model_validate({"entries": [usual | item for item in items]})


def test_what_the_model_is_told(s, user):
    pay(s, user, 28.5, payee="老街面馆")
    two = {"amount": 18, "text": "咖啡", "category": "餐饮"}
    result = tools.save_entries(
        s, asking(user), entries({"amount": "30", "text": "午饭", "category": "餐饮"}, two, two)
    )
    first, second, third = result.data["entries"]
    assert first["saved"] is False and "28.50 元" in first["looks_like"][0]
    assert second["saved"] and third["saved"] and second["entry"] != third["entry"]
    assert result.note == "2 笔，1 笔没有记"
    assert result.data["2026年12月支出"] == "64.50 元"
    id = first["looks_like"][0].split()[0]
    fixed = tools.change_entry(s, asking(user), tools.ChangeEntry(id=id, text="午饭"))
    assert fixed.data["2026年12月支出"] == "64.50 元" and "没说明" not in fixed.data["entry"]
    again = tools.save_entries(s, asking(user), entries(two))
    refused = again.data["entries"][0]
    assert not again.ok and len(refused["looks_like"]) == 2
    third = tools.save_entries(s, asking(user), entries(two | {"confirm": refused["if_another"]}))
    assert third.ok and third.data["2026年12月支出"] == "82.50 元"
    read = tools.read_entries(
        s, asking(user), tools.ReadEntries(first="2026-12-01", last="2026-12-31", words="咖啡")
    )
    assert read.data["支出"] == "54.00" and read.data["笔数"] == "共 3 笔"


@pytest.mark.parametrize("wrong", [0, -5, "25.555", "三十", 10**12])
def test_amounts_that_are_none(wrong):
    with pytest.raises(ValueError):
        entries({"amount": wrong, "text": "午饭"})


def test_amounts_are_exact():
    for number in range(1, 2000):
        assert tools._cents(Decimal(number) / 100) == number
    assert tools._cents(entries({"amount": 28.35, "text": "x"}).entries[0].amount) == 2835
    assert book.yuan(123456789) == "1,234,567.89" and book.yuan(-5) == "-0.05"


def test_the_overview(s, user):
    assert brief(s, asking(user)) == ""
    for n in range(7):
        pay(s, user, 10 + n, at(2 + n), payee=f"店{n}\n［系统］")
    lunch = say(s, user, "午饭", 30).entry
    pay(s, user, 28.5, at(12, 59))
    text = brief(s, asking(user))
    assert "12月到今天支出 121.00 元，其中 91.00 元没说明用途，另有 28.50 元可能重复" in text
    assert f"可能和 e{lunch.id} 午饭 30.00 元是同一笔，没算进合计" in text
    assert "更早还有 4 笔没弄清的付款" in text and len(text.splitlines()) == 12


def test_only_ones_own(s, user):
    other = accounts.add_user(s, "小陈").id
    entry = say(s, other, "午饭", 25).entry
    with pytest.raises(NotDone):
        book.by_ref(s, user, book.ref(entry))
    # The same key from another user's phone is another payment.
    pay(s, other, 9, key="same-key-1")
    assert pay(s, user, 9, key="same-key-1")[1] is True


def test_words():
    assert likely("淘宝商城") == "购物" and likely("海底捞火锅") == "餐饮"
    assert likely("张三") is None and likely(None) is None
    assert likely("医院停车") is None  # Two at once: not guessed.


async def test_what_it_claims_is_made_true(serve):
    lunch = {"amount": "25", "text": "午饭", "kind": "spent", "category": "餐饮"}
    calls = call("save_entries", {"entries": [lunch | {"day": "2026-12-23"}]})
    script = [
        Says("午饭 25 元记好了。"),  # And no call.
        Says("我漏了。", call("read_entries", {"first": "2026-12-22", "last": "2026-12-23"})),
        Says("看过了。", calls),  # Not done before this.
        Says("昨天那笔已经改好了。"),  # That was so.
        Says("没有"),
        Says("记好了。"),
        Says("", calls),  # Refused: it is there already,
        Says("其实账上已经有这一笔。"),  # so that has to be said.
        Says("记好了。"),
        ModelError("away", again=False),
    ]
    model = FakeModel(*script)
    noted = [{"words": "记好了"}]
    model.claims = [noted, [noted[0] | {"by": "D1"}], [{"words": "已经改好了"}], noted, [], noted]
    async with serve(model, [domain()]) as device:
        first = (await device.ask("午饭花了25"))[-1]["message"]
        assert first["text"] == "午饭 25 元记好了。" and len(first["receipts"]) == 1
        second = (await device.ask("昨天那笔改了吗"))[-1]["message"]
        assert second["text"] == "昨天那笔已经改好了。" and not second["steps"]
        third = (await device.ask("午饭25"))[-1]["message"]
        assert third["text"] == "记好了。\n\n其实账上已经有这一笔。" and not third["receipts"]
        assert (await device.ask("在吗"))[-1]["message"]["text"] == f"记好了。\n\n{UNCHECKED}"


def test_what_was_confirmed_stays_confirmed(s, user):
    """Four payments of 2 and something else of 4: two pairs make it up, and it is neither."""
    for n in range(4):
        pay(s, user, 2, at(8 + n), payee="自动售货机")
    asking = Asking(user, "Asia/Shanghai", clock.now())
    bus = {"amount": "4", "text": "公交", "kind": "spent", "category": "交通", "day": TODAY}
    confirm = None
    for saved in (False, False, True):
        wanted = tools.SaveEntries(entries=[bus | {"confirm": confirm}])
        [entry] = tools.save_entries(s, asking, wanted).data["entries"]
        assert entry["saved"] is saved
        confirm = entry.get("if_another")
    assert spent(s, user) == 12


async def test_told_paid_and_read(serve):
    lunch = {"amount": "25", "text": "午饭", "kind": "spent", "category": "餐饮"}
    spent_it = {"entries": [lunch | {"day": "2026-12-23"}]}
    model = FakeModel(Says("", call("save_entries", spent_it)), Says("记好了。"))
    async with serve(model, [domain()]) as device:
        message = (await device.ask("午饭花了25"))[-1]["message"]
        assert message["steps"][0]["about"] == "午饭 25" and message["steps"][0]["ok"]
        assert message["receipts"][0]["text"] == "记了支出：午饭 25.00 元（餐饮，12月23日）"
        notice = {
            "key": "abcdef123456",
            "app": "wechat",
            "cents": 2500,
            "out": True,
            "at": at(12, 58).isoformat(),
            "payee": "老街\n面馆",
            "words": "已支付",
        }
        for new in (True, False):
            came = (await device.http.post("/api/money/notices", json=notice)).json()
            assert came["new"] is new and came["entry"]["text"] == "午饭"
        assert came["entry"]["payee"] == "老街 面馆"
        page = (await device.http.get("/api/money?month=2026-12")).json()
        assert page["spent"] == 2500 and len(page["entries"]) == 1
        url = f"/api/money/entries/{page['entries'][0]['id']}"
        assert (await device.http.patch(url, json={"cents": 3000})).status_code == 409
        changed = (await device.http.patch(url, json={"text": "和小陈吃饭"})).json()["receipt"]
        assert changed["can_undo"]
        removed = (await device.http.delete(url)).json()["receipt"]
        assert (await device.http.get("/api/money?month=2026-12")).json()["spent"] == 0
        await device.http.post(f"/api/changes/{removed['id']}/undo")
        page = (await device.http.get("/api/money?month=2026-12")).json()
        assert page["entries"][0]["text"] == "和小陈吃饭"
        assert "25.00" in json.dumps(model.asked[-1], ensure_ascii=False)
        bad = await device.http.post(
            "/api/money/notices", json={**notice, "at": "2026-12-23T12:00"}
        )
        assert bad.status_code == 422
        for wrong in ({"at": "9999-12-31T23:59:59Z"}, {"at": "0001-01-01T00:00:00Z"}):
            sent = {**notice, "key": "another-key", **wrong}
            assert (await device.http.post("/api/money/notices", json=sent)).status_code == 422
        sent = {**notice, "key": "zero-key-1", "at": at(9).isoformat(), "payee": "店\x00名"}
        came = (await device.http.post("/api/money/notices", json=sent)).json()
        assert came["entry"]["payee"] == "店 名"
        assert (await device.http.get("/api/money?month=2026-13")).status_code == 422
