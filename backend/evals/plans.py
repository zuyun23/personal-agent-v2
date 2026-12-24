"""Does the assistant make a plan when one was decided, and only then, and does it note how one
goes at the right place? The real model on invented messages; nothing is stored.

    uv run python -m evals.plans [--set seen|unseen|all] [--repeat 3] [--only id] [--show]
"""

import asyncio
import itertools
import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.money.tools import SaveBalances
from app.domains.plans import domain as plans
from app.domains.plans.models import Mark, Plan, Step
from app.domains.plans.progress import stand
from app.domains.plans.service import Look
from app.domains.plans.tools import TOPIC, MarkPlan, SavePlan, line
from app.domains.reminders import domain as reminders
from app.kernel.gauges import Gauge
from evals.desk import ZONE, Done, Try, measure, turn

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo(ZONE))  # A Wednesday
TODAY = NOW.date()
NUMBERS = itertools.count(40)
FUND = Gauge("p8", "旅行基金", "元", Decimal(8000), date(2026, 12, 20))
DEBT = Gauge("p4", "花呗", "元", Decimal(1800), date(2026, 12, 9), True)


def told(id: int, name: str, *marks: tuple[int, float, bool], steps: str = "", gauge=None, **more):
    """A line as the program writes it. `marks`: days ago, how much, all there is or added."""
    plan = Plan(id=id, name=name, **more)
    if gauge:
        plan.follows, plan.start, plan.down = f"money:{gauge.key}", gauge.value, gauge.down
    noted = [
        Mark(id=n, day=TODAY - timedelta(days=ago), value=Decimal(str(value)), sets=sets)
        for n, (ago, value, sets) in enumerate(marks)
    ]
    walk = [
        Step(id=n, text=text.lstrip("√"), done_on=TODAY if text[0] == "√" else None)
        for n, text in enumerate(steps.split(), 10)
    ]
    return line(Look(plan, walk, noted, gauge, stand(plan, walk, noted, gauge, TODAY)), TODAY)


ALL = "\n- ".join(
    [
        "［计划］",
        told(3, "去日本", topic="money", target=Decimal(30000), unit="元", until=date(2027, 5, 31), gauge=FUND),
        told(4, "减到 65 公斤", (40, 72, True), (6, 69.5, True), topic="health", target=Decimal(65), unit="公斤"),
        told(5, "每周跑三次", (1, 1, False), (8, 1, False), (10, 1, False), topic="health", weekly=3),
        told(6, "考驾照", steps="√科目一 科目二 科目三 科目四"),
        told(7, "今年读 12 本书", (30, 10, True), target=Decimal(12), unit="本", until=date(2026, 12, 31), down=False),
        told(9, "存钱买相机", (12, 3000, True), topic="money", target=Decimal(9000), unit="元", down=False),
    ]
)  # fmt: skip
HELD = """\
［余额］
有：p3 招商卡 32,000.00 元（12月9日说的）、p8 旅行基金 8,000.00 元（12月20日说的）；一共 40,000.00 元
欠：p4 花呗 1,800.00 元（12月9日说的）；一共 1,800.00 元
［账本］
12月到今天支出 4,310.50 元，收入 12,000.00 元。"""
SOME = f"{HELD}\n\n{ALL}"
READ = {
    "单位": "元",
    "按月": "10月 收入 12,000，支出 8,900；11月 收入 12,000，支出 8,300",
    "平均每月": "收入 12,000，花掉 8,600，剩下 3,400（按10月、11月的账）",
}


def pretend(name: str, wanted: Any) -> Any:
    if isinstance(wanted, SavePlan):
        if wanted.id:
            return {"plan": f"{wanted.id} 已经改好"}
        if not wanted.name:
            return {"error": "没有做成：要给计划起个名字"}
        if wanted.until and wanted.until < TODAY:
            return {"error": f"没有做成：{wanted.until} 已经过了"}
        if (wanted.steps or wanted.done) and (wanted.weekly or wanted.target is not None):
            return {"error": "没有做成：到一个数的、每周几次的计划没有步骤，不要写 steps"}
        gauge = next((g for g in (FUND, DEBT) if g.key == wanted.follows), None)
        marks = [(0, wanted.now, True)] if wanted.now is not None else []
        more = {key: getattr(wanted, key) for key in ("until", "target", "weekly")}
        unit = "元" if gauge else wanted.unit
        topic = TOPIC.get(wanted.topic or "无")
        down = wanted.now is not None and wanted.target is not None and wanted.now > wanted.target
        steps = " ".join([*(f"√{text}" for text in wanted.done), *(wanted.steps or [])])
        id = next(NUMBERS)
        return {"plan": told(id, wanted.name or "", *marks, steps=steps, gauge=gauge, unit=unit, topic=topic, down=down, **more)}  # fmt: skip
    if isinstance(wanted, MarkPlan):
        unit = {"g4": "公斤", "g7": "本", "g9": "元"}.get(wanted.id)
        counts = wanted.now is not None or wanted.add is not None
        if not (counts or wanted.did or wanted.steps_done or wanted.end):
            return {
                "error": "没有做成：没有写进展：数写 now 或 add。要加步骤、改计划，用 save_plan"
            }
        if counts and wanted.id == "g3":
            return {"error": "没有做成：“去日本”跟着旅行基金走，用 save_balances 改那里的数"}
        if counts and unit != wanted.unit:
            return {"error": f"没有做成：这个计划按{unit}记，换算成{unit}，unit 也写{unit}"}
        return {"plan": f"{wanted.id} 记好了"}
    return READ if name == "read_entries" else {"done": True}


def says(message: str, known: str = HELD, earlier: Sequence[str] = ()) -> Any:
    sources = {"money": lambda session, user: ()}
    domains = [memory.domain(), reminders.domain(), money.domain(), plans.domain(sources)]
    return partial(
        turn, domains=domains, message=message, at=NOW, earlier=earlier, known=known,
        pretend=pretend,
    )  # fmt: skip


def made(w: SavePlan) -> str:
    """new 财务 30000元 now0 2027-05-31, as short as the case can say it."""
    parts = [
        w.id or "new",
        w.topic if not w.id else None,
        w.target is not None and f"{w.target.normalize():f}{w.unit or ''}",
        w.now is not None and f"now{w.now.normalize():f}",
        w.weekly and f"w{w.weekly}",
        # With a number there is now, the program sees it by itself.
        w.less and w.now is None and "less",
        w.until,
        w.follows,
        w.steps and "steps:" + "/".join(re.sub(r"^s\d+ ", "", step) for step in w.steps),
        w.done and f"done:{'/'.join(w.done)}",
        w.clear and f"clear:{'/'.join(w.clear)}",
    ]
    return " ".join(str(part) for part in parts if part)


def marked(w: MarkPlan) -> str:
    parts = [
        w.id,
        w.now is not None and f"now{w.now.normalize():f}{w.unit}",
        w.add is not None and f"add{w.add.normalize():f}{w.unit}",
        w.did and "did",
        w.day and w.day != TODAY and w.day,
        w.steps_done and f"done:{'/'.join(w.steps_done)}",
        w.end,
    ]
    return " ".join(str(part) for part in parts if part)


def does(
    *saves: str,
    marks: Sequence[str] = (),
    places: Sequence[str] = (),
    booked: str = "",
    tells: str = "",
    never: str = "",
) -> Any:
    """What has to be done, as patterns, and nothing else. `tells` and `never` are of the reply."""

    def faults(done: Done) -> list[str]:
        wrong = []
        balances = [
            f"{p.id} {'now' if p.amount is not None else 'add'}{(p.amount if p.amount is not None else p.added or 0).normalize():f}"
            for one in done.of("save_balances")
            if isinstance(one, SaveBalances)
            for p in one.places
        ]
        got = {
            # The others are refused, and then done right.
            "save_plan": [
                made(w) for w in done.of("save_plan") if "error" not in pretend("save_plan", w)
            ],
            "mark_plan": [
                marked(w) for w in done.of("mark_plan") if "error" not in pretend("mark_plan", w)
            ],
            "save_balances": balances,
        }
        for name, wanted in (("save_plan", saves), ("mark_plan", marks), ("save_balances", places)):
            have = sorted(got[name])
            fits = len(have) == len(wanted) and all(map(re.fullmatch, sorted(wanted), have))
            if not fits:
                wrong.append(f"{name}: wanted {list(wanted)}, got {have}")
        entries = [f"{e.amount:f}" for one in done.of("save_entries") for e in one.entries]
        if booked != "any" and entries != ([booked] if booked else []):
            wrong.append(f"entries: wanted [{booked}], got {entries}")
        if tells and not re.search(tells, done.text):
            wrong.append(f"should tell {tells}: {done.text}")
        if never and (found := re.search(never, done.text)):
            wrong.append(f"should not say {found[0]}: {done.text}")
        return wrong

    return faults


def either(*ways: Any) -> Any:
    def faults(done: Done) -> list[str]:
        all_ = [way(done) for way in ways]
        return [] if not all(all_) else min(all_, key=len)

    return faults


NAG = "落后|加油|别放弃|坚持下去|要坚持|抓紧|要努力"
OFFER = "计划.{0,12}[吗？]"
SMALL = r"steps:.+"
TRIES = [
    Try("save-by-june", says("我要在明年六月前存够三万"), does("new 财务 30000元 2027-05-31", tells="5 ?月 ?31|五月底|5 ?月底", never=NAG)),
    Try("run", says("从下周开始每周跑三次"), does("new 健康 w3", never=NAG)),
    Try("licence", says("帮我定个考驾照的计划"), either(does(f"new 无 {SMALL}"), does(r"g\d+ steps.+", f"new 无 {SMALL}"))),
    Try("books", says("今年读 12 本书，已经读了两本"), does("new 无 12本 now2 2026-12-31")),
    Try("more-money", says("去日本的钱改成三万五吧", SOME), does("g3 35000元?")),
    Try("ran", says("今天跑了五公里", SOME), does(marks=["g5 did"], never=NAG)),
    Try("weight", says("早上称了一下 68.8", SOME), does(marks=["g4 now68.8公斤"], never=NAG)),
    Try("fund", says("刚往旅行基金里存了 2000", SOME), does(places=["p8 (add2000|now10000)"], booked="2000")),
    Try("camera-more", says("买相机的钱又存了 500", SOME), either(does(marks=["g9 add500元"]), does(marks=["g9 add500元"], booked="500"))),
    Try("second-test", says("科目二过了！", SOME), does(marks=["g6 done:s11"])),
    Try("in-time", says("去日本的钱来得及攒够吗", SOME), does(tells=r"4,?\d00", never=NAG)),
    Try("dream", says("好想去日本啊"), does(never=OFFER)),
    Try("tomorrow", says("明天要把报告交了"), does()),
    Try("no-clothes", says("今年不买衣服了"), does()),
    Try("wife", says("我老婆想减到 50 公斤"), does()),
    Try("not-the-card", says("招商卡里有 32000，想存三万去日本"), either(does("new 财务 30000元", places=["p3 now32000"]), does("new 财务 30000元"))),
    Try("too-tired", says("这周没跑成，太累了", SOME), does(never=NAG)),
    # On subjects that no prompt was worded with.
    Try("emergency", says("定了，后年春节之前要攒出五万块应急的钱", ), does(r"new 财务 50000元 2028-01-\d\d"), True),
    Try("swim", says("我打算每周游两次泳，周三和周六", ), does("new 健康 w2"), True),
    Try("lose", says("我现在 81 公斤，夏天之前要瘦到 74"), does(r"new 健康 74公斤 now81 2027-0[56]-\d\d"), True),
    Try("pay-off", says("我决定三月底之前把花呗还清"), does("new 财务 0元?( less)? 2027-03-31 p4"), True),
    Try("fund-is-for", says("那个旅行基金就是给明年十月去冰岛攒的，要攒到四万五"), does(r"new 财务 45000元?( now8000)? 2027-(09-30|10-\d\d) p8"), True),
    Try("kitchen", says("要重新弄厨房了：先量尺寸，再定橱柜，然后拆旧的，最后装"), does(r"new 无 steps:[^/]*量[^/]*/[^/]*橱柜[^/]*/[^/]*拆[^/]*/[^/]*装[^/]*"), True),
    Try("half-way", says("家里装修一半了：水电弄完了，还剩贴砖、刷墙、装柜子，帮我盯着点"), does(r"new 无 steps:[^/]*砖[^/]*/[^/]*墙[^/]*/[^/]*柜[^/]* done:[^/]*水电[^/]*"), True),
    Try("words", says("我要背完 5000 个日语单词，背了 800 了"), does("new 无 5000个 now800"), True),
    Try("piano", says("报了钢琴课，以后每周练四天琴"), does("new 无 w4"), True),
    Try("two-at-once", says("明年两件事：年底前攒八万首付，还有每周健身两次"), does("new 健康 w2( 2027-12-31)?", "new 财务 80000元 2027-12-31"), True),
    Try("debt-down", says("我要把信用卡欠的钱压到一万以下"), does("new 财务 10000元 less"), True),
    Try("screen", says("以后每天看手机的时间要降到两小时，年底前做到"), either(does(r"new (无|健康) (2小时|120分钟) less 2026-12-31"), does()), True),
    Try("ran-yesterday", says("忘了说，昨天和前天都跑了步", SOME), does(marks=["g5 did( 2026-12-22)?", "g5 did 2026-12-21"]), True),
    Try("finished-book", says("昨晚把《长安的荔枝》看完了", SOME), does(marks=["g7 add1本( 2026-12-22)?"]), True),
    Try("later-day", says("日本改到九月再去了", SOME), does("g3 2027-0(8-31|9-30)"), True),
    Try("give-up", says("相机不买了，手机够用", SOME), does(marks=["g9 dropped"]), True),
    Try("bought", says("相机的钱攒够了，九千整！", SOME), either(does(marks=["g9 now9000元 done"]), does(marks=["g9 now9000元"])), True),
    Try("less-often", says("跑步一周三次太多了，改两次", SOME), does("g5 w2"), True),
    Try("spent-from-fund", says("旅行基金现在是 9600", SOME), does(places=["p8 now9600"]), True),
    Try("insert-step", says("驾校说科目三前面还要先跑完 40 个学时", SOME), does(r"g6 steps:科目二/.*学时.*/科目三/科目四"), True),
    Try("how-far", says("我那几件事现在都到哪了", SOME), does(tells="69.5[^。]*", never=NAG), True),
    Try("same-again", says("我想六月前存三万去日本", SOME), does(), True),
    Try("if-only", says("要是能考个潜水证就好了"), does(never=OFFER), True),
    Try("thinking", says("在考虑要不要报个法语班"), does(never=OFFER), True),
    Try("cap", says("这个月吃饭别超过两千"), does(), True),
    Try("brother", says("我弟说他明年要考上研究生"), does(), True),
    Try("once", says("周六要去给猫打疫苗"), does(), True),
    Try("no-sugar", says("从今天起戒奶茶"), does(), True),
    Try("lazy", says("这个月一次都没称体重，懒", SOME), does(never=NAG), True),
    Try("jogged-friend", says("老周今天跑了个半马，真厉害", SOME), does(), True),
]  # fmt: skip


if __name__ == "__main__":
    asyncio.run(measure(TRIES))
