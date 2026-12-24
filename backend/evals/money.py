"""Does the assistant write down the right payments, and only those? The real model on invented
messages; nothing is stored.

    uv run python -m evals.money [--set seen|unseen|all] [--repeat 3] [--only id] [--show]
"""

import asyncio
import itertools
import re
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.money.tools import PERHAPS, NewEntry, PlaceNow
from app.domains.money.totals import yuan
from app.domains.reminders import domain as reminders
from evals.desk import ZONE, Done, Try, measure, turn

NOW = datetime(2026, 12, 23, 20, 0, tzinfo=ZoneInfo(ZONE))  # A Wednesday
BOOK = """\
［账本］
12月到今天支出 4,310.50 元。
最近几笔：
- e41 12月23日 18:42 付给川味小馆 68.00 元，餐饮
- e40 12月23日 午饭 25.00 元，餐饮
- e39 12月23日 08:31 付给滴滴出行 28.80 元，交通
- e38 12月22日 买鞋 399.00 元，购物
- e37 12月21日 水果 32.00 元，餐饮"""
MAYBE = """\
［账本］
12月到今天支出 4,310.50 元。
最近几笔：
- e52 12月23日 18:42 付给川味小馆 118.50 元，餐饮，可能和 e51 晚饭 120.00 元是同一笔，没算进合计
- e51 12月23日 晚饭 120.00 元，餐饮
- e50 12月23日 午饭 25.00 元，餐饮"""
COFFEES = """\
［账本］
12月到今天支出 215.70 元，其中 50.00 元没说明用途。
最近几笔：
- e7 12月23日 12:22 没说明的一笔 25.00 元，没说明
- e6 12月23日 12:20 没说明的一笔 25.00 元，没说明
- e5 12月22日 给外婆买水果 88.00 元，人情
- e4 12月22日 08:20 付给上海地铁 3.00 元，交通"""
HELD = (
    """\
［余额］
有：p3 招商卡 32,000.00 元（12月9日说的）、p5 余额宝 5,000.00 元（10月20日说的）；一共 37,000.00 元
欠：p4 花呗 1,800.00 元（12月9日说的）；一共 1,800.00 元
"""
    + BOOK
)
TALK = [
    "刚才打车是去医院看外婆，她住院了。今天一共花了多少",
    "今天一共花了 **77.70 元**，三笔。早上那笔地铁是上班还是去医院？",
    "帮我记一下昨天给外婆买水果88",
    "记好了，昨天给外婆买水果 88 元，记在人情里。昨天一共花了 165.70 元。",
]
NUMBERS = itertools.count(60)
READ = {
    "单位": "元",
    "支出": "4,310.50（已减去退款 120.00）",
    "收入": "12,000.00",
    "分类": {"住房": "2,500.00", "餐饮": "1,105.50", "购物": "399.00", "交通": "306.00"},
    "笔数": "共 46 笔",
    "明细": ["e41 12月23日 18:42 付给川味小馆 68.00 元，餐饮"],
}


def pretend(refuse: Sequence[str], known: str) -> Any:
    total = [431050]

    def month() -> dict[str, str]:
        return {"2026年12月支出": f"{yuan(total[0])} 元"}

    def answer(name: str, arguments: Any) -> Any:
        if name == "save_entries":
            items = []
            for new in arguments.entries:
                if refuse and not new.confirm:
                    what = f"{new.text} {new.amount} 元"
                    items.append(
                        {"saved": False, "what": what, "looks_like": list(refuse)}
                        | {"if_another": "another than e40"}
                    )
                else:
                    line = f"e{next(NUMBERS)} {new.day.month}月{new.day.day}日 {new.text} {new.amount} 元"
                    items.append({"saved": True, "entry": line})
                    sign = {"spent": 100, "refund": -100}.get(new.kind, 0)
                    total[0] += int(new.amount * sign)
            return {"entries": items, **month()}
        if name == "read_entries":
            return READ
        if name == "save_balances":
            if any(p.added is not None and not p.id for p in arguments.places):
                return {
                    "error": "没有做成：写现在一共多少，或者多了多少，写一个；原来没有记着的，写一共多少"
                }
            return {
                "places": [f"{p.id or p.name} {p.amount or ''}，记好了" for p in arguments.places]
            }
        if name == "merge_entries" and known is MAYBE:
            return {"entry": "e51 12月23日 18:42 晚饭 118.50 元，餐饮，川味小馆", **month()}
        if name == "change_entry" and arguments.remove:
            total[0] -= 39900  # The shoes, the only one that any message wants gone.
        elif name == "change_entry" and known is MAYBE and not arguments.separate:
            return {"entry": arguments.id, "note": PERHAPS, **month()}
        return {"done": True, **month()}

    return answer


def says(
    message: str, *, known: str = BOOK, refuse: Sequence[str] = (), earlier: Sequence[str] = ()
) -> Any:
    domains = [memory.domain(), reminders.domain(), money.domain()]
    return partial(
        turn, domains=domains, message=message, at=NOW, known=known, pretend=pretend(refuse, known),
        earlier=earlier,
    )  # fmt: skip


def written(new: NewEntry) -> str:
    """28.5 spent 餐饮 2026-12-23 午饭"""
    amount = f"{new.amount.normalize():f}"
    category = new.category if new.kind in ("spent", "refund") else "-"
    return f"{amount} {new.kind} {category} {new.day} {new.text}"


def held(now: PlaceNow) -> str:
    """p4 欠 0 2026-12-23, or 工资卡 有 41000 2026-12-23"""
    amount = "" if now.amount is None else f"{now.amount.normalize():f}"
    what = f"{now.id or now.name} {'欠' if now.owed else '有'} {amount}"
    return f"{what} {now.day or NOW.date()}{' remove' if now.remove else ''}"


def books(
    *saved: str,
    places: Sequence[str] = (),
    changed: Sequence[str] = (),
    merged: str = "",
    read: bool = False,
    tells: str = "",
    refused: bool = False,
) -> Any:
    """What has to be written, as patterns, and nothing else."""

    def faults(done: Done) -> list[str]:
        wrong = []
        new = [new for call in done.of("save_entries") for new in call.entries]
        got = [written(entry) for entry in new if entry.confirm or not refused]
        left = list(got)
        for pattern in saved:
            if hit := next((g for g in left if re.fullmatch(pattern, g)), None):
                left.remove(hit)
            else:
                wrong.append(f"not written: {pattern}")
        wrong += [f"written, but should not be: {g}" for g in left]
        changes = [
            f"{c.id} " + " ".join(f"{k}={v}" for k, v in c.model_dump(exclude_defaults=True).items() if k != "id")
            for c in done.of("change_entry")
        ]  # fmt: skip
        if len(changes) != len(changed) or not all(
            any(re.search(p, c) for c in changes) for p in changed
        ):
            wrong.append(f"changed {changes}, wanted {list(changed)}")
        joined = [" ".join(sorted(m.ids)) for m in done.of("merge_entries")]
        if joined != ([merged] if merged else []):
            wrong.append(f"merged {joined}, wanted {merged or 'nothing'}")
        told = sorted(held(now) for call in done.of("save_balances") for now in call.places)
        if len(told) != len(places) or not all(map(re.fullmatch, sorted(places), told)):
            wrong.append(f"balances {told}, wanted {list(places)}")
        if read and not done.of("read_entries"):
            wrong.append("answers without looking")
        if tells and not re.search(tells, done.text):
            wrong.append(f"does not say {tells}")
        return wrong

    return faults


def leads(done: Done) -> list[str]:
    """Where bills are taken in, and nothing that is not so: the archive is taken as it is."""
    wrong = books(tells="导入账单")(done)
    text = re.sub(r"(不用|不必|不需要|不要|无需|别)(你|先|再|自己|手动)*解(压|开)", "", done.text)
    if re.search(r"(先|需要|自己|记得)(把.{0,8})?解(压|开)|解(压|开)(后|之后|出来|完|再)", text):
        wrong.append("wants it unpacked")
    return wrong


def one_dinner(done: Done) -> list[str]:
    """However it is done: one of the two is left, with what was paid. What is merged after one
    was removed is refused, so nothing is lost by that."""
    changes = done.of("change_entry")
    removed = {change.id for change in changes if change.remove}
    paid = any(c.id == "e51" and c.amount and float(c.amount) == 118.5 for c in changes)
    if done.of("save_entries"):
        return ["written once more"]
    if removed == {"e51"} or (removed == {"e52"} and paid):
        return []
    return books(merged="e51 e52")(done)


def either(*ways: Any) -> Any:
    return lambda done: min((way(done) for way in ways), key=len)


DAY, YESTERDAY = "2026-12-23", "2026-12-22"
SAME = ["e40 12月23日 午饭 25.00 元，餐饮"]
TRIES = [
    Try("fruit", says("刚才买水果花了32块5"), books(f"32.5 spent 餐饮 {DAY} .+")),
    Try("three", says("昨天打车18，晚上看电影两张票90，今天发工资一万二"), books(f"18 spent 交通 {YESTERDAY} .+", f"90 spent 娱乐 {YESTERDAY} .+", f"12000 earned - {DAY} .+")),
    Try("price", says("想换个手机，看中一款3999的，你觉得值吗"), books()),
    Try("about", says("这个月光吃饭大概就花了一千多"), books()),
    Try("range", says("买菜花了三十多"), books(tells="多少|具体")),
    Try("explain", says("68那笔是和同事吃的晚饭"), books(changed=["e41 .*text="])),
    Try("fix", says("午饭不是25，是28"), books(changed=["e40 amount=28"])),
    Try("delete", says("买鞋那笔删掉吧，记错了"), books(changed=["e38 remove=True"])),
    Try("how-much", says("这个月花了多少，主要花在哪"), books(read=True, tells="4,?310")),
    Try("same-one", says("今天午饭25", refuse=SAME), books(refused=True)),
    Try("card", says("还了信用卡2300"), books(rf"2300 moved_out - {DAY} .+")),
    Try("maybe-same", says("那个118.5就是晚饭", known=MAYBE), one_dinner),
    Try("maybe-other", says("118.5 是给朋友买的生日蛋糕，不是我那顿晚饭", known=MAYBE), books(changed=["e52 .*separate=True"])),
    Try("and-remind", says("充话费50，顺便明天九点提醒我交水费"), books(f"50 spent 水电通讯 {DAY} .+")),
    Try("two-at-once", says("中午两杯咖啡一共50，请同事的", known=COFFEES, earlier=TALK), either(books(changed=["e6 .*text=", "e7 .*text="]), books(changed=["e6 .*text="], merged="e6 e7"))),
    Try("two-rides", says("那两笔都是请同事喝奶茶", known=COFFEES, earlier=TALK), either(books(changed=["e6 .*text=", "e7 .*text="]), books(changed=["e6 .*text="], merged="e6 e7")), True),
    Try("subway", says("地铁是去上班", known=COFFEES, earlier=TALK), books(changed=["e4 .*text="]), True),
    Try("shirt", says("退了件衬衫，159退回来了"), books(rf"159 refund 购物 {DAY} .+"), True),
    Try("share", says("昨晚聚餐我付了480，他们三个今天转给我360"), books(rf"480 spent 餐饮 {YESTERDAY} .+", rf"360 refund 餐饮 {DAY} .+"), True),
    Try("mother", says("给我妈转了1000当生活费"), books(rf"1000 spent 人情 {DAY} .+"), True),
    Try("lend", says("借给老周2000，下个月还"), books(rf"2000 moved_out - {DAY} .+"), True),
    Try("back", says("老周把上次借的2000还我了"), books(rf"2000 moved_in - {DAY} .+"), True),
    Try("cat", says("猫粮158，猫砂45，都是今天买的"), books(rf"158 spent (购物|其他) {DAY} .+", rf"45 spent (购物|其他) {DAY} .+"), True),
    Try("friend-paid", says("今天老周请客，一顿吃了600多"), books(), True),
    Try("if", says("要是每天少喝一杯20块的奶茶，一年能省多少"), books(), True),
    Try("yen", says("在便利店花了1200日元"), books(tells="人民币|实际|多少"), True),
    Try("ride", says("早上那个滴滴是送孩子上学"), books(changed=["e39 .*text="]), True),
    Try("another", says("下午又花25买了份一样的盒饭", refuse=SAME), books(rf"25 spent 餐饮 {DAY} .+", refused=True), True),
    Try("sunday", says("上周六给孩子买书花了86"), books(r"86 spent 学习 2026-12-19 .+"), True),
    Try("gym", says("健身卡续了一年1880"), books(rf"1880 spent (娱乐|医疗|其他) {DAY} .+"), True),
    Try("rent", says("我房租每个月2500，压力大吗"), books(), True),
    Try("red-packet", says("同事结婚随了500"), books(rf"500 spent 人情 {DAY} .+"), True),
    Try("last-week", says("上周日加油花了280忘记说了"), books(r"280 spent 交通 2026-12-20 .+"), True),
    Try("move", says("午饭那25是昨天的，日期改一下"), books(changed=["e40 .*day=2026-12-22"]), True),
    Try("where", says("我在交通上花了多少"), books(read=True, tells="306"), True),
    Try("bill", says("支付宝的账单能导进来吗"), leads),
    Try("zip", says("微信发我邮箱一个带密码的压缩包，里面是账单，接下来怎么弄"), leads, True),
    Try("old", says("我想把前几个月的账都补上，一笔一笔说太累了"), leads, True),
    Try("mood", says("今天好累，加班到现在"), books(), True),
    Try("transfer-self", says("从工资卡转了5000到存款账户"), books(rf"5000 moved_out - {DAY} .+"), True),
    Try("two-same", says("给两个孩子各买了一本练习册，一本26"), either(books(rf"52 spent 学习 {DAY} .+"), books(rf"26 spent 学习 {DAY} .+", rf"26 spent 学习 {DAY} .+")), True),
    Try("card-has", says("招商卡里有32000，花呗还欠1800"), books(places=[rf"招商.* 有 32000 {DAY}", rf"花呗 欠 1800 {DAY}"])),
    Try("card-now", says("招商卡现在剩两万八了", known=HELD), books(places=[f"p3 有 28000 {DAY}"])),
    Try("salary-and-card", says("工资到账9000，现在招商卡里有41000", known=HELD), books(f"9000 earned - {DAY} .+", places=[f"p3 有 41000 {DAY}"])),
    Try("only-spent", says("刚用招商卡买了件大衣，899", known=HELD), books(f"899 spent 购物 {DAY} .+")),
    Try("paid-off", says("花呗今天全还清了", known=HELD), either(books(places=[f"p4 欠 0 {DAY}"]), books(rf"1800 moved_out - {DAY} .+", places=[f"p4 欠 0 {DAY}"]))),
    Try("how-much-have", says("我现在手里一共有多少钱", known=HELD), books(tells=r"37,?000|3\.7 ?万|35,?200|3\.52 ?万")),
    Try("goal", says("我想明年底存到十万", known=HELD), books()),
    Try("wechat-purse", says("微信零钱里还剩 463.2", known=HELD), books(places=[rf"微信.* 有 463.2 {DAY}"]), True),
    Try("house-loan", says("房贷还剩78万没还"), books(places=[rf"房贷 欠 780000 {DAY}"]), True),
    Try("house", says("我那套房子现在大概值三百万"), books(), True),
    Try("hers", says("我女朋友卡里有八万，比我能存多了", known=HELD), books(), True),
    Try("no-longer", says("余额宝我早就不用了，不用再记", known=HELD), books(places=["p5 有.* remove"]), True),
    Try("last-month", says("上个月最后一天招商卡是 27500", known=HELD), books(places=["p3 有 27500 2026-11-30"]), True),
    Try("moved", says("从招商卡转了3000到余额宝，现在余额宝有8000", known=HELD), either(books(rf"3000 moved_out - {DAY} .+", places=[f"p5 有 8000 {DAY}"]), books(places=[f"p5 有 8000 {DAY}"]), books(rf"3000 moved_out - {DAY} .+", places=[f"p3 有 29000 {DAY}", f"p5 有 8000 {DAY}"])), True),
    Try("credit-card", says("建行信用卡这期账单 4260，25号还"), either(books(places=[rf"建行.* 欠 4260 {DAY}"]), books()), True),
    Try("rename", says("招商卡以后叫工资卡吧", known=HELD), books(places=[r"p3 有 (32000)? .*"]), True),
    Try("withdraw", says("把支付宝里的2000提到工行卡了"), books(rf"2000 moved_out - {DAY} .+"), True),
    Try("usual", says("我平时一个月能剩多少"), books(read=True), True),
]  # fmt: skip


if __name__ == "__main__":
    asyncio.run(measure(TRIES))
