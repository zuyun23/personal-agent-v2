"""Plans: how they stand, in words that mislead nobody, and that all of it can be taken back."""

import random
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.accounts import service as accounts
from app.core import clock
from app.core.errors import NotDone
from app.domains.money import balances
from app.domains.money import domain as money
from app.domains.plans import domain as plans
from app.domains.plans import service, tools
from app.domains.plans.models import Mark, Plan, Step
from app.domains.plans.progress import stand, together
from app.domains.plans.tools import MarkPlan, SavePlan
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.domain import Asking
from app.kernel.gauges import Gauge
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio
TODAY = date(2026, 12, 24)  # A Thursday
DAY = timedelta(days=1)
SOURCES = {"money": money.gauges}
UNDO = money.domain().undo | plans.domain(SOURCES).undo


def at(day, hour=9):
    return datetime(day.year, day.month, day.day, hour, tzinfo=balances.now().tzinfo)


@pytest.fixture(autouse=True)
def morning():
    with clock.moved_to(datetime.fromisoformat("2026-12-24T09:00+08:00")):
        yield


# --- how it stands ---


def says(marks=(), steps=(), gauge=None, today=TODAY, **plan):
    if "target" in plan:
        plan = {"unit": "元", "down": False if "unit" not in plan else None} | plan
    made = [
        Mark(id=n, day=today - ago * DAY, value=Decimal(str(value)), sets=sets)
        for n, (ago, value, sets) in enumerate(marks)
    ]
    walked = [
        Step(id=n, text=text, place=n, done_on=today if done else None)
        for n, (text, done) in enumerate(steps)
    ]
    one = stand(Plan(name="计划", **plan), walked, made, gauge, today)
    return one.figure, one.says, one.share if one.share is None else round(one.share, 2)


def test_saving_up():
    may = date(2027, 5, 31)
    plan = {"target": Decimal(30000), "until": may}
    assert says(**plan) == ("目标 30,000 元", "还没说现在是多少", None)
    first = says([(0, 0, True)], **plan)
    assert first == ("0 / 30,000 元", "每月约 5,800 元，到2027年5月31日", 0)
    # 8,000 and 2,000 more.
    more = says([(20, 8000, True), (3, 2000, False)], **plan)
    assert more == ("10,000 / 30,000 元", "每月约 3,900 元，到2027年5月31日", 0.33)
    # What was said two months ago is not what there is now, and is not worked with.
    old = says([(60, 8000, True)], **plan)
    assert old == ("8,000 / 30,000 元", "10月25日说的", 0.27)
    # Nearly there, and with little time, a month means nothing.
    assert says([(0, 27500, True)], **plan)[1] == "还差 2,500 元，到2027年5月31日"
    assert says([(0, 20000, True)], **plan, today=may - 20 * DAY)[1] == "还差 10,000 元，还有 20 天"
    assert says([(0, 20000, True)], **plan, today=may)[1] == "还差 10,000 元，今天到期"
    late = says([(0, 26000, True)], **plan, today=may + DAY)
    assert late == ("26,000 / 30,000 元", "5月31日到期，还差 4,000 元", 0.87)
    assert says([(0, 30000, True)], **plan)[1:] == ("到了", 1)
    assert says([(0, 31200, True)], **plan)[1:] == ("到了，多 1,200 元", 1)
    # Without a day there is nothing to work out.
    assert says([(0, 8000, True)], target=Decimal(30000))[1] == "还差 22,000 元"


def test_going_down():
    weight = {"target": Decimal(65), "unit": "公斤"}
    assert says([(0, 72, True)], **weight) == ("72 → 65 公斤", "还差 7 公斤", 0)
    assert says([(30, 72, True), (0, 69.5, True)], **weight)[::2] == ("69.5 → 65 公斤", 0.36)
    # More than at the beginning is no reason for a number below nothing.
    assert says([(30, 72, True), (0, 73, True)], **weight)[::2] == ("73 → 65 公斤", 0)
    # So much a month is said of money only: nobody loses weight by the month.
    assert "每月" not in says([(0, 72, True)], **weight, until=date(2027, 12, 31))[1]
    assert says([(30, 72, True), (0, 64.8, True)], **weight) == ("64.8 → 65 公斤", "到了", 1)


def test_what_is_owed():
    def owed(now, start=1800, ago=0, until=None):
        gauge = Gauge("p4", "花呗", "元", Decimal(now), TODAY - ago * DAY)
        plan = {"target": Decimal(0), "follows": "money:p4", "start": Decimal(start), "down": True}
        return says(gauge=gauge, until=until, **plan)

    assert owed(1800) == ("还欠 1,800 元", "", 0)
    assert owed(600, until=date(2027, 12, 31)) == (
        "还欠 600 元",
        "每月约 50 元，到2027年12月31日",
        0.67,
    )
    assert owed(2600) == ("还欠 2,600 元", "", 0)
    assert owed(0) == ("还欠 0 元", "还清了", 1)
    assert owed(600, ago=40)[1] == "11月14日说的"
    plan = {"target": Decimal(0), "follows": "money:p4", "start": Decimal(1800), "down": True}
    assert says(**plan) == ("目标 0 元", "跟着的那处不再记了", None)


def test_so_often_a_week():
    three = {"weekly": 3}
    assert says(**three) == ("这周 0 / 3 次", "", 0)
    # Thursday: Monday, yesterday, and twice last week.
    some = says([(3, 1, False), (1, 1, False), (8, 1, False), (10, 1, False)], **three)
    assert some == ("这周 2 / 3 次", "上周 2 次", 0.67)
    enough = [(ago, 1, False) for ago in range(4)]
    assert says(enough, **three) == ("这周 4 / 3 次", "这周够了", 1)
    assert says([(40, 1, False)], **three)[1] == "上次是11月14日"
    monday = stand(Plan(name="跑步", weekly=3), [], [], None, date(2026, 12, 28))
    assert monday.week == (False,) * 7


def test_step_by_step():
    steps = [("科目一", True), ("科目二", True), ("科目三", False), ("科目四", False)]
    assert says(steps=steps) == ("2 / 4 步", "下一步：科目三", 0.5)
    march = date(2027, 3, 1)
    assert says(steps=steps, until=march)[1] == "下一步：科目三，到2027年3月1日"
    late = says(steps=steps, until=march, today=march + DAY)[1]
    assert late == "3月1日到期，下一步：科目三"
    assert says(steps=[("科目一", True)]) == ("1 / 1 步", "每一步都做完了", 1)
    assert says() == ("", "", None)
    assert says(until=march) == ("", "到2027年3月1日", None)


def test_books_are_not_counted_in_tenths():
    twelve = {"target": Decimal(12), "unit": "本"}
    assert says([(9, 2, True), (0, 1, False)], **twelve)[::2] == ("3 / 12 本", 0.25)
    assert says([(0, 0, True)], **twelve, until=date(2027, 12, 31))[1].startswith("还差 12 本")
    soon = says([(0, 0, True)], **twelve, until=date(2027, 4, 30))[1]
    assert soon == "每月约 2.9 本，到2027年4月30日"


def test_marks_count_by_their_day():
    """Whatever the order in which they were told, and whichever is taken out."""
    marks = [(5, 100, True), (3, 50, False), (4, 200, True), (3, 25, False)]
    assert says(marks, target=Decimal(1000))[0] == "275 / 1,000 元"
    assert says(marks[:2] + marks[3:], target=Decimal(1000))[0] == "175 / 1,000 元"


def test_all_of_them_together():
    def one(target, now, until, unit="元"):
        plan = Plan(name="x", target=Decimal(target), unit=unit, until=until)
        mark = Mark(id=1, day=TODAY, value=Decimal(now), sets=True)
        return plan, stand(plan, [], [mark], None, TODAY)

    may, soon = date(2027, 5, 31), date(2027, 1, 20)
    two = [one(30000, 0, may), one(6000, 0, may), one(500, 0, soon), one(12, 0, may, "本")]
    # What is due so soon has no month left, and that is said.
    said = "有期限的 2 个，合起来每月约要存 7,000 元"
    assert together(two) == f"{said}，另有 1 个没算在内"
    assert together([*two[:2], two[3], one(500, 500, soon)]) == said
    assert together(two[1:]) == ""


# --- in the chat ---


@pytest.fixture
def s(db):
    with db.begin() as session:
        yield session


@pytest.fixture
def user(s):
    return accounts.add_user(s, "小林").id


@pytest.fixture
def asking(user):
    return Asking(user, "Asia/Shanghai", clock.now())


@pytest.fixture
def save(s, asking):
    def save(**wanted):
        return tools.save_plan(SOURCES, s, asking, SavePlan(**wanted)).data["plan"]

    return save


@pytest.fixture
def mark(s, asking):
    def mark(id, **wanted):
        return tools.mark_plan(SOURCES, s, asking, MarkPlan(id=id, **wanted)).data

    return mark


def ref(line):
    return line.split()[0]


def last(s):
    return s.scalars(select(Change).order_by(Change.id.desc())).first()


def undo(s, user, change=None):
    return changes.undo(s, user, (change or last(s)).id, UNDO)


def brief(s, asking):
    return tools.brief(SOURCES, s, asking)


async def test_told_marked_and_done(s, user, asking, save, mark):
    trip = ref(save(name="存三万去日本", topic="财务", until="2027-05-31", target=30000, unit="元"))
    assert last(s).text == "定了计划：存三万去日本（目标 30,000 元，到2027年5月31日）"
    mark(trip, now=8000, unit="元")
    assert last(s).text == "存三万去日本：8,000 元" and not last(s).news
    mark(trip, add=2000, unit="元")
    assert last(s).text == "存三万去日本：加 2,000，现在 10,000 元"
    assert brief(s, asking) == (
        f"［计划］\n- {trip} 存三万去日本（财务，到2027年5月31日）："
        "10,000 / 30,000 元；每月约 3,900 元，到2027年5月31日"
    )
    save(id=trip, target=35000)
    assert last(s).text == "计划“存三万去日本”：目标 30,000 → 35,000" and last(s).news
    assert mark(trip, now=35000, unit="元", end="done") == {
        "ended": "存三万去日本 35,000 / 35,000 元"
    }
    assert last(s).text == "计划“存三万去日本”做到了（35,000 / 35,000 元）"
    assert brief(s, asking) == ""
    with pytest.raises(NotDone, match="已经结束了"):
        mark(trip, add=1, unit="元")
    undo(s, user)
    assert "到了" in brief(s, asking)


async def test_what_does_not_fit_is_refused(s, save, mark):
    for wanted, why in (
        ({"topic": "健康", "target": 65, "unit": "公斤"}, "起个名字"),
        ({"name": "减肥", "target": 65, "unit": "公斤"}, "topic"),
        ({"name": "减肥", "topic": "健康", "target": 65}, "unit"),
        ({"name": "跑步", "topic": "健康", "now": 3}, "target"),
        ({"name": "跑步", "topic": "健康", "weekly": 3, "target": 5, "unit": "次"}, "另起"),
        ({"name": "跑步", "topic": "健康", "weekly": 3, "steps": ["买鞋"]}, "没有步骤"),
        ({"name": "旧事", "topic": "无", "until": "2026-12-23"}, "过了"),
        ({"name": "存钱", "topic": "财务", "target": 5, "follows": "p99"}, "p99"),
    ):
        with pytest.raises(NotDone, match=why):
            save(**wanted)
    with pytest.raises(ValidationError):
        SavePlan(name="跑步", topic="健康", weekly=8)
    run = ref(save(name="每周跑三次", topic="健康", weekly=3))
    lose = ref(save(name="减到65", topic="健康", target=65, unit="公斤", now=72))
    licence = ref(save(name="考驾照", topic="无", steps=["科目一", "科目二"]))
    with pytest.raises(NotDone, match=f"是 {run}"):
        save(name="每周跑三次", topic="健康", weekly=4)
    for id, wanted, why in (
        (run, {"now": 5, "unit": "公里"}, "只记哪天"),
        (lose, {"did": True}, "不是每周几次"),
        (lose, {"now": 137, "unit": "斤"}, "公斤"),
        (lose, {"now": 70, "add": 1, "unit": "公斤"}, "写一个"),
        (lose, {"now": 70, "unit": "公斤", "day": "2026-12-25"}, "还没到"),
        (licence, {"add": 1, "unit": "步"}, "没有要到的数"),
        (licence, {"steps_done": ["s999"]}, "s999"),
        (licence, {}, "没有写进展"),
        ("g999", {"did": True}, "g999"),
    ):
        with pytest.raises(NotDone, match=why):
            mark(id, **wanted)
    mark(run, did=True)
    with pytest.raises(NotDone, match="已经记过了"):
        mark(run, did=True)
    # What is empty is not said.
    assert "减到65（健康）" in save(id=lose, name="", unit="", follows=" ", steps=[""])
    with pytest.raises(NotDone, match="起个名字"):
        tools.service.save(
            s,
            s.get(Plan, int(lose[1:])).user_id,
            None,
            TODAY,
            {},
            service.Wanted({"name": " "}),
            s.get(Plan, int(lose[1:])),
        )
    with pytest.raises(NotDone, match="减得比原来还多"):
        mark(lose, add=-73, unit="公斤")
    with pytest.raises(NotDone, match="不能换一种算法"):
        save(id=lose, clear=["number"])
    with pytest.raises(NotDone, match="换一种算法"):
        save(id=run, clear=["number"], target=100, unit="公里")
    with pytest.raises(NotDone, match="是分步骤做的"):
        save(id=licence, weekly=2)
    with pytest.raises(NotDone, match="换单位"):
        save(id=lose, unit="斤")


async def test_begun_before_it_was_told(s, user, asking, save, mark):
    line = save(name="考驾照", topic="无", done=["科目一"], steps=["科目二", "科目三"])
    assert "1 / 3 步；下一步：科目二" in line
    assert last(s).text == "定了计划：考驾照（3 步，做完了 1 步）"
    with pytest.raises(NotDone, match="mark_plan"):
        save(id=ref(line), done=["科目二"])
    with pytest.raises(NotDone, match="没有步骤"):
        save(name="跑步", topic="健康", weekly=3, done=["买鞋"])


async def test_forgiven(s, asking, save):
    """What some calls get slightly wrong, and what is meant all the same."""
    fund, _ = balances.tell(s, asking.user_id, None, TODAY, name="旅行基金", cents=800000)
    trip = {"name": "去冰岛", "topic": "财务", "target": 45000, "follows": balances.ref(fund)}
    with pytest.raises(NotDone, match="记着的是 8,000"):
        save(**trip, now=9000)
    assert "8,000 / 45,000 元" in save(**trip, now=8000)
    assert not s.scalars(select(Mark)).all()
    licence = ref(save(name="考驾照", topic="无", steps=["科目一", "科目二"]))
    ids = [f"s{step.id}" for step in s.scalars(select(Step).order_by(Step.place))]
    line = save(id=licence, steps=[f"{ids[0]} 科目一", "学时", f"{ids[1]} 科目二"])
    assert [f"{ids[0]} 科目一", f"{ids[1]} 科目二"] == line.split("还没做：")[1].split("、")[::2]


async def test_steps_are_rewritten_around_what_is_done(s, user, asking, save, mark):
    licence = ref(save(name="考驾照", topic="无", steps=["科目一", "科目二", "科目三"]))
    first = brief(s, asking).split("还没做：")[1].split()[0]
    mark(licence, steps_done=[first])
    assert last(s).text == "考驾照：科目一做完了"
    line = save(id=licence, steps=["体检", "科目三", "科目四"])
    assert last(s).text == "计划“考驾照”：加了体检、科目四，去掉了科目二"
    assert "1 / 4 步" in line and [w.split()[1] for w in line.split("：")[-1].split("、")] == [
        "体检",
        "科目三",
        "科目四",
    ]
    undo(s, user)
    assert "1 / 3 步；下一步：科目二" in brief(s, asking)
    # An empty list, written in passing, takes away nothing.
    assert "1 / 3 步" in save(id=licence, steps=[], until="2027-06-30")
    assert "每一步都做完了" in save(id=licence, clear=["steps"])


async def test_the_money_put_aside_for_it(s, user, asking, save, mark):
    def told(name, amount, **more):
        return balances.tell(s, user, None, TODAY, name=name, cents=amount * 100, **more)[0]

    fund, debt = told("旅行基金", 8000), told("花呗", 1800, owed=True)
    trip = ref(
        save(
            name="去日本",
            topic="财务",
            target=30000,
            follows=balances.ref(fund),
            until="2027-05-31",
        )
    )
    assert "跟着 " in brief(s, asking) and "8,000 / 30,000 元" in brief(s, asking)
    # One amount cannot be saved for two things.
    with pytest.raises(NotDone, match="已经算在“去日本”里了"):
        save(name="买相机", topic="财务", target=8000, follows=balances.ref(fund))
    with pytest.raises(NotDone, match="用 save_balances"):
        mark(trip, add=2000, unit="元")
    with pytest.raises(NotDone, match="又说过一次"):
        balances.tell(s, user, None, TODAY, place=fund, added=200000, day=TODAY - DAY)
    # It moves by itself, and back again.
    _, change = balances.tell(s, user, None, TODAY, place=fund, added=200000)
    assert change.text == "旅行基金有 8,000.00 → 10,000.00 元"
    assert "10,000 / 30,000 元" in brief(s, asking)
    undo(s, user, change)
    assert "8,000 / 30,000 元" in brief(s, asking)
    save(name="还清花呗", topic="财务", target=0, follows=balances.ref(debt))
    balances.tell(s, user, None, TODAY, place=debt, cents=0)
    assert "还欠 0 元；还清了" in brief(s, asking)
    # Nobody tells of the fund any more: then nobody knows, which is not the same as nothing.
    gone = balances.remove(s, None, fund)
    assert "跟着的那处不再记了" in brief(s, asking)
    undo(s, user, gone)
    # Ended, it leaves the place free; and cannot go on while another has it.
    mark(trip, end="dropped")
    ended = last(s)
    save(name="买相机", topic="财务", target=8000, follows=balances.ref(fund))
    with pytest.raises(NotDone, match="已经算在“买相机”里了"):
        undo(s, user, ended)


async def test_which_way_it_goes(s, user, asking, save, mark):
    """More than was to be saved is enough, more than one wants to weigh is not."""
    trip = ref(save(name="去日本", topic="财务", target=30000, unit="元"))
    assert "31,200 / 30,000 元；到了，多 1,200 元" in mark(trip, now=31200, unit="元")["plan"]
    lose = ref(save(name="减到65", topic="健康", target=65, unit="公斤"))
    assert "72 → 65 公斤；还差 7 公斤" in mark(lose, now=72, unit="公斤")["plan"]
    card = save(name="欠款降到一万", topic="财务", target=10000, unit="元", now=30000)
    assert "30,000 → 10,000 元；还差 20,000 元" in card
    debt = ref(save(name="欠款降到两万", topic="财务", target=20000, unit="元", less=True))
    assert "30,000 → 20,000 元；还差 10,000 元" in mark(debt, now=30000, unit="元")["plan"]
    # Less is enough after all. And a slip of the finger does not turn it round.
    save(id=trip, target=40000)
    save(id=trip, target=0)
    assert "31,200 / 5,000 元；到了" in save(id=trip, target=5000)
    house, _ = balances.tell(s, user, None, TODAY, name="房贷", owed=True, cents=90000000)
    line = save(name="房贷还到80万", topic="财务", target=800000, follows=balances.ref(house))
    assert "900,000 → 800,000 元；还差 100,000 元" in line


async def test_what_was_noted_stays_what_it_was(s, user, save, mark):
    """Taking back how it is counted, 20 kilometres would be one time this week."""
    run = ref(save(name="跑步", topic="健康", weekly=3))
    save(id=run, clear=["number"], target=100, unit="公里")
    counted = last(s)
    mark(run, now=20, unit="公里")
    noted = last(s)
    with pytest.raises(NotDone, match="先撤销那些"):
        undo(s, user, counted)
    undo(s, user, noted)
    undo(s, user, counted)
    mark(run, did=True)
    done = s.scalars(select(Mark).order_by(Mark.id.desc())).first()
    plan = s.get(Plan, done.plan_id)
    gone = service.unmark(s, plan, done, TODAY)
    save(id=run, clear=["number"], target=100, unit="公里")
    with pytest.raises(NotDone, match="放不回去"):
        undo(s, user, gone)


async def test_begun_again_and_taken_back(s, user, save, mark):
    licence = ref(save(name="考驾照", topic="无"))
    mark(licence, end="dropped")
    plan = s.scalars(select(Plan)).one()
    ended = plan.ended_at
    with clock.moved_to(ended + 3 * DAY):
        undo(s, user, service.reopen(s, None, plan))
    assert (plan.ended_at, plan.ended_as) == (ended, "dropped")


@pytest.mark.parametrize("seed", range(8))
async def test_undone_in_any_order(s, user, asking, save, mark, seed):
    """Whatever is taken back when: it works or says why not, and what is left can be shown."""
    pick = random.Random(seed)
    fund, _ = balances.tell(s, user, None, TODAY, name="旅行基金", cents=5000)
    for _ in range(60):
        plans_ = s.scalars(select(Plan)).all()
        id = f"g{pick.choice(plans_).id}" if plans_ else "g0"
        try:
            with s.begin_nested():
                match pick.randrange(7):
                    case 0:
                        save(name=f"计划{pick.randrange(99)}", topic="无", weekly=3)
                    case 1:
                        way = pick.choice(
                            [{"target": 9, "unit": pick.choice("本次")}, {"weekly": 2}]
                        )
                        save(id=id, clear=["number"], **way)
                    case 2:
                        save(id=id, clear=["number"], target=100, follows=balances.ref(fund))
                    case 3:
                        save(id=id, clear=["number"], steps=pick.sample(["一", "二", "三"], 2))
                    case 4:
                        mark(id, **pick.choice([{"did": True}, {"now": 2, "unit": "本"}]))
                    case 5:
                        mark(id, end="done")
                    case 6:
                        changed = select(Change).where(Change.undone_at.is_(None))
                        undo(s, user, pick.choice(s.scalars(changed).all()))
        except (NotDone, IndexError):
            continue
        s.expire_all()
        for one in service.look(s, user, TODAY, SOURCES):
            tools.line(one, TODAY)
            # Days are counted for a week, and numbers in their own unit.
            assert all(
                mark.sets != bool(one.plan.weekly)
                for mark in one.marks
                if one.plan.target or one.plan.weekly
            )


async def test_who_travels_west_is_a_day_behind(s, user, save, mark):
    lose = ref(save(name="减到65", topic="健康", target=65, unit="公斤", now=72))
    s.scalars(select(Mark)).one().day = TODAY + DAY
    s.flush()
    assert "70 → 65" in mark(lose, now=70, unit="公斤")["plan"]


@pytest.mark.parametrize("seed", range(12))
async def test_all_of_it_undone_from_the_end(s, user, asking, save, mark, seed):
    pick = random.Random(seed)
    fund, _ = balances.tell(s, user, None, TODAY, name="旅行基金", cents=5000)
    seen = [(None, brief(s, asking))]
    ids = []
    for _ in range(25):
        id = pick.choice(ids) if ids else "g0"
        try:
            with s.begin_nested():
                match pick.randrange(8):
                    case 0 | 1:
                        kinds = [
                            {"target": pick.randrange(9), "unit": "本", "now": pick.randrange(5)},
                            {"weekly": pick.randrange(1, 8)},
                            {"steps": ["一", "二", "三"]},
                            {"target": 100, "follows": balances.ref(fund)},
                        ]
                        name = f"计划{pick.randrange(9)}"
                        ids.append(ref(save(name=name, topic="无", **pick.choice(kinds))))
                    case 2:
                        save(id=id, steps=pick.sample(["一", "二", "三", "四"], 3))
                    case 3:
                        save(id=id, target=pick.randrange(20), name=f"计划{pick.randrange(9)}")
                    case 4:
                        ago = str(TODAY - pick.randrange(4) * DAY)
                        mark(id, **pick.choice([{"did": True}, {"add": 2, "unit": "本"}]), day=ago)
                    case 5:
                        steps = s.scalars(select(Step).where(Step.ended_at.is_(None))).all()
                        step = pick.choice(steps)
                        mark(f"g{step.plan_id}", steps_done=[f"s{step.id}"])
                    case 6:
                        mark(id, end=pick.choice(["done", "dropped"]))
                    case 7:
                        plan = service.by_ref(s, user, id, ended=True)
                        service.reopen(s, None, plan)
        except (NotDone, IndexError, AttributeError):
            continue
        if last(s).id != seen[-1][0]:
            seen.append((last(s).id, brief(s, asking)))
    assert len(seen) > 6
    for (id, _), (_, before) in zip(reversed(seen[1:]), reversed(seen[:-1]), strict=True):
        change = s.get(Change, id)
        undo(s, user, change)
        assert brief(s, asking) == before, change.text


# --- on the page ---


async def test_with_a_hand_on_it(serve):
    plan = {"name": "减到65", "topic": "健康", "target": "65", "unit": "公斤", "now": "72"}
    run = {"name": "每周跑三次", "topic": "健康", "weekly": 3}
    licence = {"name": "考驾照", "topic": "无", "steps": ["科目一", "科目二"]}
    model = FakeModel(
        Says("", *(call("save_plan", one) for one in (plan, run, licence))), Says("定好了。")
    )
    domains = [money.domain(), plans.domain(SOURCES)]
    async with serve(model, domains) as device:
        http = device.http
        await device.events(await device.say("我要减到65，每周跑三次，还要考驾照"))

        async def there():
            found = (await http.get("/api/plans")).json()
            return {one["name"]: one for one in found["plans"]}, found

        all_, _ = await there()
        weight, runs, car = all_["减到65"], all_["每周跑三次"], all_["考驾照"]
        assert (weight["topic"], weight["figure"], weight["share"]) == ("health", "72 → 65 公斤", 0)
        assert [mark["what"] for mark in weight["marks"]] == ["72 公斤"]
        assert car["topic"] is None and runs["week"] == [False] * 7

        async def ok(verb, path, body=None):
            answer = await http.request(verb, f"/api/plans/{path}", json=body)
            assert answer.status_code == 200, answer.text
            return answer.json()["receipt"]

        assert (await ok("POST", f"{weight['id']}/marks", {"now": "70.5"}))["text"] == (
            "减到65：72 → 70.5 公斤"
        )
        assert await ok("POST", f"{weight['id']}/marks", {"now": "70.5"}) is None
        await ok("POST", f"{runs['id']}/marks", {})
        assert (await http.post(f"/api/plans/{runs['id']}/marks", json={})).status_code == 409
        step = car["steps"][0]["id"]
        done = await ok("PATCH", f"steps/{step}", {"done": True})
        assert await ok("PATCH", f"steps/{step}", {"done": True}) is None
        await ok("PATCH", weight["id"], {"until": "2027-06-30", "topic": None, "name": "减到 65"})
        assert (
            await http.patch(f"/api/plans/{weight['id']}", json={"topic": "x"})
        ).status_code == 409
        all_, _ = await there()
        assert all_["减到 65"]["until"] == "2027-06-30" and all_["减到 65"]["topic"] is None
        assert all_["每周跑三次"]["figure"] == "这周 1 / 3 次"
        assert all_["考驾照"]["figure"] == "1 / 2 步"
        assert (await http.post(f"/api/changes/{done['id']}/undo")).is_success
        await ok("DELETE", f"marks/{all_['减到 65']['marks'][0]['id']}")
        await ok("POST", f"{car['id']}/end", {"how": "dropped"})
        all_, found = await there()
        assert all_["减到 65"]["figure"] == "72 → 65 公斤" and "考驾照" not in all_
        assert [(one["name"], one["how"]) for one in found["ended"]] == [("考驾照", "dropped")]
        await ok("POST", f"{car['id']}/reopen")
        assert (await there())[0]["考驾照"]["figure"] == "0 / 2 步"


async def test_nobody_elses(serve, db):
    async with serve(FakeModel(), [money.domain(), plans.domain(SOURCES)]) as device:
        with db.begin() as session:
            other = accounts.add_user(session, "别人").id
            asking = Asking(other, "Asia/Shanghai", clock.now())
            wanted = SavePlan(name="秘密", topic="无", steps=["一"], until=TODAY)
            tools.save_plan(SOURCES, session, asking, wanted)
            step = session.scalars(select(Step)).one().id
            id = session.scalars(select(Plan)).one().id
        assert (await device.http.get("/api/plans")).json()["plans"] == []
        for verb, path, body in (
            ("PATCH", f"g{id}", {"name": "我的"}),
            ("POST", f"g{id}/end", {"how": "done"}),
            ("PATCH", f"steps/s{step}", {"done": True}),
            ("POST", f"g{id}/reopen", None),
        ):
            answer = await device.http.request(verb, f"/api/plans/{path}", json=body)
            assert answer.status_code == 409
