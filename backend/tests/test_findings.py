"""What was noticed is kept as long as the payments bear it out, and shown to whom it should."""

import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import update

from app.accounts import service as accounts
from app.core import clock
from app.domains.money import (
    bill_files,
    bills,
    book,
    findings,
    imports,
    notices,
    patterns,
    tools,
)
from app.domains.money.domain import brief, domain
from app.domains.money.models import CHINA, Entry, Finding, Looking
from app.kernel import changes
from app.kernel.domain import Asking, Kit, by_hand, noticed
from app.llm.model import ModelError
from tests.bill_samples import wechat, wechat_csv
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio
FIRST, TODAY = date(2026, 9, 1), date(2026, 12, 20)
DAY, HOUR = timedelta(days=1), timedelta(hours=1)
NOW = datetime(2026, 12, 20, 12, tzinfo=CHINA)


@pytest.fixture
def user(db):
    with db.begin() as s:
        id = accounts.add_user(s, "小林").id
        findings.switch(s, id, True)
    return id


@pytest.fixture(autouse=True)
def today():
    with clock.moved_to(NOW):
        yield


def every(days, times, payee, amount="20.00", first=FIRST, **more):
    return [
        wechat(f"{first + n * days * DAY} 12:00:00", payee, amount, **more) for n in range(times)
    ]


BILL = [*every(3, 36, "巷口面馆"), *every(12, 9, "三味书屋")]


def take(db, user, rows, first=FIRST, last=TODAY, at=NOW):
    with clock.moved_to(at), db.begin() as s:
        return bills.take_in(
            s, user, bill_files.read(wechat_csv(rows, first=f"{first}", last=f"{last}"))
        )


class Nobody:
    def tell(self, user_id):
        pass


def kit(db, model):
    return Kit(db, Nobody(), model, lambda s, asking, skip: "［记忆］\n- 在学做面", lambda *_: [])


def says(*new, keep=()):
    return Says(json.dumps({"keep": keep, "new": new}, ensure_ascii=False))


BOOKS = {"text": "常去三味书屋", "kind": "habit", "evidence": "q1"}


def finding_books():
    return FakeModel(Says("", call("find", {"words": "三味书屋"})), says(BOOKS))


async def look(db, user, model, at=NOW + HOUR):
    chore, _ = findings.chores(kit(db, model))
    with clock.moved_to(at):
        with db.begin() as s:
            due = chore.find(s, at)
        for key in due:
            await chore.do(key)
    return bool(due)


async def check(db):
    _, chore = findings.chores(kit(db, None))
    with db.begin() as s:
        due = chore.find(s, NOW)
    for key in due:
        await chore.do(key)
    return len(due)


def texts(db, user, today=TODAY):
    with db.begin() as s:
        return [one.text for one in findings.current(s, user, today)]


def told(db, user):
    asking = Asking(user, "Asia/Shanghai", NOW)
    with db.begin() as s:
        return noticed([domain()], s, asking), brief(s, asking)


async def test_a_bill_is_looked_through_once(db, user):
    take(db, user, BILL)
    model = finding_books()
    assert not await look(db, user, model, NOW + timedelta(minutes=1))
    assert await look(db, user, model)
    assert texts(db, user) == ["常去三味书屋"]
    assert "在学做面" in model.asked[0][1]["content"]
    assert not await look(db, user, model, NOW + 2 * HOUR)


async def test_nothing_happens_until_it_is_turned_on(db, user):
    with db.begin() as s:
        findings.switch(s, user, False)
    take(db, user, BILL)
    assert not await look(db, user, finding_books())
    assert await check(db) == 0


async def test_single_payments_wait_for_a_week(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    with db.begin() as s:
        entry = s.query(bills.Entry).first()
        from app.domains.money import book

        with clock.moved_to(NOW + 2 * HOUR):
            book.change(s, user, None, entry, text="和同事吃面")
    assert not await look(db, user, finding_books(), NOW + DAY)
    assert await look(db, user, finding_books(), NOW + 8 * DAY)


async def test_only_the_chat_gets_it_and_not_as_a_fact(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    seen, facts = told(db, user)
    assert "常去三味书屋（账单，" in seen and "没有亲口说过" in seen
    assert "常去三味书屋" not in facts


async def test_without_its_bill_it_is_gone_at_once_and_back_with_it(db, user):
    change = take(db, user, BILL)
    await look(db, user, finding_books())
    with db.begin() as s:
        changes.undo(s, user, change.id, {"money.imported": imports.undo_imported})
    assert await check(db) == 1
    assert texts(db, user) == []
    take(db, user, BILL)
    await check(db)
    assert texts(db, user) == ["常去三味书屋"]
    assert await check(db) == 0


async def test_another_bill_leaves_it_and_brings_the_figures_up_to_date(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    take(db, user, [*BILL, wechat("2026-12-19 12:00:00", "三味书屋", "50.00")])
    await check(db)
    with db.begin() as s:
        assert "10 次" in s.query(Finding).one().figures


async def test_what_the_user_confirms_is_a_fact(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    with db.begin() as s:
        one = s.query(Finding).one()
        change = findings.confirm(s, one, "给孩子买绘本")
        assert not change.news
    seen, facts = told(db, user)
    assert seen == "" and "- 常去三味书屋：给孩子买绘本（" in facts
    # It does not go out of date, and the model has no say in it.
    assert texts(db, user, date(2027, 9, 1)) == ["常去三味书屋"]
    take(db, user, every(5, 3, "便利店"), at=NOW + HOUR)
    await look(db, user, FakeModel(says()), NOW + 2 * HOUR)
    assert texts(db, user) == ["常去三味书屋"]
    with db.begin() as s:
        changes.undo(s, user, change.id, domain().undo)
    assert "给孩子买绘本" not in told(db, user)[1]


async def test_what_is_dropped_does_not_come_back(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    with db.begin() as s:
        change = findings.drop(s, s.query(Finding).one())
    assert texts(db, user) == []
    take(db, user, every(5, 3, "便利店"), at=NOW + HOUR)
    model = finding_books()
    await look(db, user, model, NOW + 2 * HOUR)
    assert "# dropped\n常去三味书屋" in model.asked[0][1]["content"]
    assert texts(db, user) == []
    with db.begin() as s:
        changes.undo(s, user, change.id, domain().undo)
    assert texts(db, user) == ["常去三味书屋"]


async def test_what_it_no_longer_says_goes(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    with db.begin() as s:
        ref = f"f{s.query(Finding).one().id}"
    take(db, user, every(5, 3, "便利店"), at=NOW + HOUR)
    await look(db, user, FakeModel(says(keep=[ref])), NOW + 2 * HOUR)
    assert texts(db, user) == ["常去三味书屋"]
    take(db, user, every(5, 3, "超市"), at=NOW + 3 * HOUR)
    await look(db, user, FakeModel(says()), NOW + 4 * HOUR)
    assert texts(db, user) == []


async def test_what_somebody_gets_every_month_is_only_for_the_user(db, user):
    rent = [
        wechat(f"2026-{m:02}-01 09:00:00", "阿宁", "3200.00", type="转账", item="转账")
        for m in (9, 10, 11, 12)
    ]
    take(db, user, [*BILL, *rent])
    await check(db)
    assert texts(db, user) == ["每个月付给阿宁"]
    model = FakeModel(says())
    await look(db, user, model)
    assert "阿宁" not in str(model.asked)
    assert "阿宁" not in told(db, user)[0]
    assert texts(db, user) == ["每个月付给阿宁"]
    with db.begin() as s:
        findings.confirm(s, s.query(Finding).one(), "房租")
    assert "每个月付给阿宁：房租" in told(db, user)[1]


async def test_what_was_found_holds_in_the_book_as_it_is_now(db, user):
    take(db, user, BILL)

    class Slow(FakeModel):
        async def stream(self, *args, **more):
            if len(self.asked) == 1:
                with db.begin() as s:
                    s.execute(
                        update(Entry).where(Entry.payee == "三味书屋").values(category="医疗")
                    )
            return await super().stream(*args, **more)

    await look(db, user, Slow(Says("", call("find", {"words": "三味书屋"})), says(BOOKS)))
    assert texts(db, user) == []


async def test_it_gives_up_after_some_failures(db, user):
    take(db, user, BILL)
    broken = ModelError("no", again=False, its_own=True)
    for _ in range(2):
        with pytest.raises(ModelError):
            await look(db, user, FakeModel(broken))
    await look(db, user, FakeModel(broken))
    assert not await look(db, user, finding_books())
    # Away is nobody's fault, and does not count.
    take(db, user, every(5, 3, "便利店"), at=NOW + 2 * HOUR)
    for _ in range(4):
        with pytest.raises(ModelError):
            await look(db, user, FakeModel(ModelError("away", again=False)), NOW + 3 * HOUR)
    with db.begin() as s:
        assert s.get(Looking, user).failures == 0


def test_the_book_is_searched_by_what_was_bought(db, user):
    take(db, user, every(10, 3, "宠爱小铺", item="冻干猫粮 2kg"))
    asking = Asking(user, "Asia/Shanghai", NOW)
    span = {"first": f"{FIRST}", "last": f"{TODAY}"}
    with db.begin() as s:
        found = tools.read_entries(s, asking, tools.ReadEntries(words="猫粮", **span)).data
        assert found["支出"] == "60.00" and "猫粮" in found["明细"][0]
        other = tools.read_entries(s, asking, tools.ReadEntries(words="狗粮", **span)).data
        assert other["笔数"] == "共 0 笔"


def test_what_it_is_can_be_taken_away_again(db, user):
    with db.begin() as s:
        row = {"kind": "fixed", "tool": "find", "asked": {}, "figures": "", "entries": []}
        one = Finding(user_id=user, text="每月付给云间物业", until=TODAY, **row)
        s.add(one)
        s.flush()
        findings.confirm(s, one, "物业费")
        findings.confirm(s, one, None)
        assert one.said == "物业费"
        findings.confirm(s, one, " ")
        assert one.said is None and one.confirmed_at


# --- what a review found ---


class Meanwhile(FakeModel):
    """Something is done while the model is looking."""

    def __init__(self, do, *answers):
        super().__init__(*answers)
        self.do = do

    async def stream(self, *args, **more):
        if len(self.asked) == 1:
            self.do()
        return await super().stream(*args, **more)


RENT = [
    wechat(f"2026-{m:02}-01 09:00:00", "阿宁", "3200.00", type="转账", item="转账")
    for m in (9, 10, 11, 12)
]


async def test_an_edit_meanwhile_costs_no_second_look(db, user):
    take(db, user, BILL)

    def edit():
        with db.begin() as s:
            entry = s.query(Entry).order_by(Entry.id).first()
            book.change(s, user, None, entry, text="和同事")

    model = Meanwhile(edit, Says("", call("find", {"words": "三味书屋"})), says(BOOKS))
    await look(db, user, model)
    assert texts(db, user) == ["常去三味书屋"]
    assert not await look(db, user, finding_books(), NOW + 2 * HOUR)


async def test_what_was_dropped_meanwhile_does_not_come_back_in_other_words(db, user):
    take(db, user, BILL)
    await look(db, user, finding_books())
    take(db, user, every(5, 3, "便利店"), at=NOW + HOUR)

    def drop():
        with db.begin() as s:
            findings.drop(s, s.query(Finding).one())

    other = says(BOOKS | {"text": "常逛三味书屋"})
    model = Meanwhile(drop, Says("", call("find", {"words": "三味书屋"})), other)
    assert await look(db, user, model, NOW + 2 * HOUR)
    assert texts(db, user) == []


async def test_nothing_of_a_person_gets_out(db, user):
    """Not what they gave back, and not what only the phone told of."""
    back = wechat("2026-12-03 09:00:00", "阿宁", "88.00", way="收入", type="转账-退款", item="转账")
    take(db, user, [*BILL, *RENT, back], last=date(2026, 12, 10))
    with db.begin() as s:
        at = datetime(2026, 12, 15, 9, tzinfo=CHINA)
        notices.notice(s, user, notices.Told("k1", "wechat", 320000, True, at, "阿宁", "已支付"))
    model = FakeModel(says())
    await look(db, user, model)
    assert "三味书屋" in str(model.asked) and "阿宁" not in str(model.asked)


async def test_a_senseless_question_is_no_end(db, user):
    take(db, user, BILL)
    days = {"before_first": "2026-11-01", "before_last": "2026-10-31"}
    days |= {"after_first": "2026-11-01", "after_last": "2026-11-30"}
    model = FakeModel(Says("", call("compare", days)), says())
    assert await look(db, user, model)
    assert "开始的日子晚于" in str(model.asked[-1])
    assert not await look(db, user, finding_books())


async def test_whatever_goes_wrong_it_gives_up(db, user):
    take(db, user, BILL)

    class Odd(FakeModel):
        async def stream(self, *args, **more):
            raise OverflowError("date")

    for _ in range(2):
        with pytest.raises(OverflowError):
            await look(db, user, Odd())
    await look(db, user, Odd())
    assert not await look(db, user, finding_books())


async def test_taking_back_a_yes_is_no_news(db, user):
    take(db, user, [*BILL, *RENT])
    await look(db, user, FakeModel(says()))
    await check(db)
    with db.begin() as s:
        change = findings.confirm(s, s.query(Finding).one(), "房租")
    with db.begin() as s:
        changes.undo(s, user, change.id, domain().undo)
        assert "阿宁" not in by_hand([domain()], s, Asking(user, "Asia/Shanghai", NOW + HOUR))
    assert not await check(db)
    assert not await look(db, user, finding_books(), NOW + 9 * DAY)


def test_older_bills_than_are_read_make_no_change(db, user):
    first = date(2025, 9, 1)
    take(db, user, every(3, 158, "三味书屋", first=first), first=first)
    days = {"before_first": "2025-09-01", "before_last": "2025-12-19"}
    days |= {"after_first": "2026-09-01", "after_last": "2026-12-19"}
    asked = patterns.Compare(where={"words": "三味书屋"}, **days)
    with db.begin() as s:
        assert patterns.shown("change", asked, findings._book(s, user)[0]) is None
