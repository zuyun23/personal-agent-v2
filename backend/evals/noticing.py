"""What the model makes of the payments of somebody who does not exist.

    uv run python -m evals.noticing [--people lin,xu] [--ways both,summary,raw] [--repeat 1]

Things are planted: some that the summary shows, some that only the lines show. In the shuffled
book the days and the hours are drawn anew, so whatever is found about them there is chance."""

import argparse
import asyncio
import random
import re
from dataclasses import replace
from datetime import date, timedelta

from app.core.config import get_settings
from app.domains.money.noticing import Noticed, notice
from app.domains.money.patterns import Book, Compare
from app.domains.money.queries import Payment
from app.llm.model import HttpModel

TODAY, FIRST = date(2026, 12, 20), date(2026, 8, 20)
DAY = timedelta(days=1)
DAYS = [FIRST + n * DAY for n in range((TODAY - FIRST).days)]


class Purse:
    def __init__(self, seed: int) -> None:
        self.chance, self.rows = random.Random(seed), []

    def pay(self, day, hour, yuan, payee, item=None, category=None):
        cents = round(yuan * 100 * self.chance.uniform(0.85, 1.15))
        self.rows.append(Payment(0, day, hour, cents, payee, item, None, category))

    def same(self, day, hour, yuan, payee, item=None, category=None):
        self.rows.append(Payment(0, day, hour, round(yuan * 100), payee, item, None, category))

    def some(self, share, first=FIRST, last=TODAY, weekdays=range(7)):
        return [
            d for d in DAYS
            if first <= d <= last and d.weekday() in weekdays and self.chance.random() < share
        ]  # fmt: skip

    def book(self) -> Book:
        rows = sorted(self.rows, key=lambda p: (p.day, p.hour or 0))
        rows = [replace(p, id=n) for n, p in enumerate(rows, 1)]
        return Book(rows, FIRST, TODAY, lambda first, last: first >= FIRST and last < TODAY)


def everyday(purse: Purse) -> None:
    pick = purse.chance.choice
    for day in purse.some(0.8):
        shop = pick(["老张面馆", "沙县小吃", "便民快餐", "兰州拉面", "公司食堂", "东北饺子馆"])
        purse.pay(day, pick([11, 12, 12, 13]), 24, shop, None, "餐饮")
    for day in purse.some(0.35):
        purse.pay(day, pick(range(9, 22)), 45, pick(["惠民超市", "罗森", "永辉生活"]), None, "餐饮")
    for day in purse.some(0.12):
        item = pick(["垃圾袋", "数据线", "洗衣液", "袜子", "收纳盒", "台灯", "雨伞", "拖鞋"])
        purse.pay(day, pick(range(9, 23)), 60, pick(["京东", "拼多多", "淘宝"]), item, "购物")
    for day in purse.some(0.5, weekdays=range(5)):
        purse.pay(day, pick([8, 18]), 4, "某市地铁", None, "交通")


def lin() -> Book:
    purse = Purse(7)
    pick = purse.chance.choice
    everyday(purse)
    for day in purse.some(0.75, weekdays=range(5)):
        purse.pay(day, pick([8, 9]), 16, "瑞幸咖啡", "生椰拿铁", "餐饮")
    for day in purse.some(0.16):
        purse.pay(day, pick([23, 23, 0, 0, 1, 23, 0, 15]), 38, "滴滴出行", "快车", "交通")
    for day in purse.some(0.85, weekdays=[4]):
        purse.pay(day, pick([19, 20]), 118, "巷子里精酿", None, None)
    for day in purse.some(0.1, last=date(2026, 10, 31)):
        purse.pay(day, 19, 33, "美团外卖", None, "餐饮")
    for day in purse.some(0.42, first=date(2026, 11, 1)):
        purse.pay(day, pick([19, 20, 21]), 33, "美团外卖", None, "餐饮")
    for day in (date(2026, 11, 8), date(2026, 11, 21), date(2026, 12, 6), date(2026, 12, 16)):
        item = pick(["成猫粮 2kg", "豆腐猫砂 6L", "猫条 20 支"])
        purse.pay(day, 21, 88, pick(["京东", "天猫"]), item, "购物")
    for month in (9, 10, 11, 12):
        purse.same(date(2026, month, 5), 10, 99, "力健健身", "连续包月", "娱乐")
    return purse.book()


def xu() -> Book:
    purse = Purse(11)
    pick = purse.chance.choice
    everyday(purse)
    for month in (9, 10, 11, 12):
        purse.same(date(2026, month, 12), 3, 25, "腾讯视频", "会员自动续费", "娱乐")
    for n, day in enumerate(d for d in DAYS if d.weekday() == 4):
        if n % 2 == 0:
            purse.pay(day, pick([17, 18]), 73, "中国铁路", "高铁票", "交通")
    for day in purse.some(0.45, last=date(2026, 10, 20)):
        purse.pay(day, pick([15, 16]), 17, "茶百道", "杨枝甘露", "餐饮")
    for day in purse.some(0.05, first=date(2026, 10, 21)):
        purse.pay(day, 15, 17, "茶百道", None, "餐饮")
    for day in purse.some(0.6, weekdays=[5, 6]):
        purse.pay(day, pick([9, 10]), 36, "蓝天羽毛球馆", "场地费", None)
    for day in (date(2026, 11, 14), date(2026, 11, 28), date(2026, 12, 9)):
        purse.pay(day, 22, 140, pick(["当当", "京东"]), pick(["法考真题", "法考讲义"]), "学习")
    for day in purse.some(0.22):
        purse.pay(day, pick([18, 19]), 42, "蜀香小馆", pick(["水煮鱼", "麻婆豆腐"]), "餐饮")
    return purse.book()


def qiao() -> Book:
    """Not to be looked at when the prompt is worded."""
    purse = Purse(23)
    pick = purse.chance.choice
    everyday(purse)
    for month in (9, 10, 11, 12):
        purse.same(date(2026, month, 18), 6, 21, "云上贵州", "云空间 200G", None)
    for day in purse.some(0.9, weekdays=[2]):
        purse.pay(day, pick([19, 20]), 39, "万象影城", "电影票", "娱乐")
    for day in purse.some(0.5):
        purse.pay(day, pick([12, 12, 13]), 32, "绿野轻食", "鸡胸沙拉", "餐饮")
    for day in purse.some(0.2):
        purse.pay(day, pick([22, 23, 0, 23]), 15, "全家", "关东煮", "餐饮")
    for day in purse.some(0.4, last=date(2026, 10, 25), weekdays=range(5)):
        purse.pay(day, 8, 2, "哈啰单车", None, "交通")
    for day in (date(2026, 11, 10), date(2026, 11, 22), date(2026, 12, 5), date(2026, 12, 13)):
        purse.pay(day, 20, 160, pick(["淘宝", "拼多多"]), pick(["鱼竿", "鱼线轮", "鱼饵"]), "购物")
    return purse.book()


PEOPLE = {"lin": lin, "xu": xu, "qiao": qiao}
# By person: what is there, and whether the summary shows it.
THERE = {
    "lin": {
        "咖啡": (r"瑞幸|咖啡|拿铁", True),
        "外卖多了": (r"外卖", True),
        "健身会员": (r"健身", True),
        "深夜打车": (r"(打车|滴滴|快车).*(夜|晚)|(夜|晚).*(打车|滴滴|快车)", False),
        "周五精酿": (r"精酿|啤酒|酒", False),
        "开始养猫": (r"猫", False),
    },
    "xu": {
        "视频会员": (r"视频|会员", True),
        "奶茶少了": (r"奶茶|茶百道|茶饮", True),
        "川菜馆": (r"蜀香|川菜", True),
        "周五高铁": (r"高铁|铁路|火车", False),
        "周末羽毛球": (r"羽毛球", False),
        "法考的书": (r"法考", False),
    },
    "qiao": {
        "云空间": (r"云", True),
        "轻食": (r"轻食|沙拉", True),
        "单车不骑了": (r"单车|哈啰", True),
        "周三电影": (r"电影|影城", False),
        "夜里便利店": (r"关东煮|全家", False),
        "开始钓鱼": (r"鱼竿|鱼线|鱼饵|钓", False),
    },
}


def shuffled(book: Book) -> Book:
    chance = random.Random(3)
    days, hours = [p.day for p in book.payments], [p.hour for p in book.payments]
    chance.shuffle(days)
    chance.shuffle(hours)
    mixed = [replace(p, day=d, hour=h) for p, d, h in zip(book.payments, days, hours, strict=True)]
    mixed.sort(key=lambda p: (p.day, p.hour or 0))
    return replace(book, payments=[replace(p, id=n) for n, p in enumerate(mixed, 1)])


def about_time(one) -> bool:
    asked = one.asked
    return isinstance(asked, Compare) or one.kind == "new" or asked.timed or bool(asked.weekdays)


def cost(found: Noticed) -> float:
    total = 0.0
    for used in found.usage:
        total += float((used.get("opencode") or {}).get("list_cost") or 0)
    return total


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--people", default="lin,xu")
    parser.add_argument("--ways", default="both,shuffled")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    s = get_settings()
    model = HttpModel(
        s.llm_base_url,
        s.llm_api_key.get_secret_value(),
        s.llm_model,
        effort=s.llm_reasoning_effort,
        max_tokens=s.llm_max_tokens,
    )
    spent = 0.0

    async def one(name: str, way: str):
        book = PEOPLE[name]()
        if way == "shuffled":
            book = shuffled(book)
        try:
            return name, way, await notice(model, book, raw=way != "summary", summary=way != "raw")
        except Exception as error:
            return name, way, error

    todo = [
        (name, way)
        for _ in range(args.repeat)
        for way in args.ways.split(",")
        for name in args.people.split(",")
    ]
    for each in asyncio.as_completed([one(*each) for each in todo]):
        name, way, found = await each
        if isinstance(found, Exception):
            print(f"\n{name} {way}: {type(found).__name__} {found}")
            continue
        spent += cost(found)
        print(f"\n{name} {way}: {len(found.usage)} calls, ${cost(found):.4f}", flush=True)
        for f in found.new:
            print(f"  [{f.kind}] {f.text}（{f.shown.figures}）")
        for text, why in found.refused:
            print(f"  x {text} | {why}")
        if way == "shuffled":
            print("  by chance:", sum(about_time(f) for f in found.new))
            continue
        texts = [f.text for f in found.new]
        for plain in (True, False):
            there = {k: r for k, (r, shown) in THERE[name].items() if shown is plain}
            hit = [k for k, r in there.items() if any(re.search(r, t) for t in texts)]
            missed = sorted(there.keys() - set(hit))
            where = "in the summary" if plain else "only in the lines"
            print(f"  {where}: {len(hit)}/{len(there)}", *(f"missed {k}" for k in missed))
    print(f"\n${spent:.4f}")
    await model.close()


if __name__ == "__main__":
    asyncio.run(main())
