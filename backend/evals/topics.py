"""Does the assistant put something by itself when the user says so, and only then? And do the
things that belong there come there, and no others? The real model; nothing is stored.

    uv run python -m evals.topics [--set seen|unseen|all] [--repeat 3] [--only id] [--show]
"""

import asyncio
import re
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.plans import domain as plans
from app.domains.reminders import domain as reminders
from app.domains.topics import domain as topics
from app.domains.topics.service import COME_WITH_IT, Side
from app.domains.topics.sorter import places
from app.domains.topics.tools import SaveTopic
from evals.desk import ZONE, Done, Try, either, measure, turn

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo(ZONE))
KNOWN = """\
［记得的事］
- n12 膝盖有旧伤，不能久跑（12月2日说的）
- n15 瓷砖想要浅灰色（12月20日说的）
- n18 在考虑换工作（12月18日说的）
［提醒］
- r5 去看瓷砖样板，12月26日 周六 10:00
［计划］
- g3 装修完工：0 / 4 步，下一步：s8 水电
- g6 考驾照：1 / 4 步，下一步：s11 科目二
［单独放的］
- t3 装修
- t4 小窝（阳台上的花草）"""


def pretend(name: str, wanted: Any) -> Any:
    if isinstance(wanted, SaveTopic):
        if wanted.remove:
            return {"removed": wanted.id, "note": "里面的东西都还在"}
        if wanted.id:
            there = {"t3": ("装修", None), "t4": ("小窝", "阳台上的花草")}.get(
                wanted.id, ("", None)
            )
            return {
                "id": wanted.id,
                "name": wanted.name or there[0],
                "about": wanted.about or there[1],
            }
        note = "建好了。有关的事系统正在后台找，还不知道有哪些"
        return {"id": "t9", "name": wanted.name, "note": note}
    if name == "move_to_topic":
        return {"in": wanted.to}
    return {"done": True}


def says(message: str, known: str = "", earlier: Sequence[str] = ()) -> Any:
    domains = [
        memory.domain(),
        reminders.domain(),
        money.domain(),
        plans.domain({"money": lambda session, user: ()}),
        topics.domain([]),
    ]
    return partial(
        turn,
        domains=domains,
        message=message,
        at=NOW,
        earlier=earlier,
        known=known,
        pretend=pretend,
    )


def does(save: str = "", move: str = "", also: str = "", never: str = "") -> Any:
    """What has to be done, as patterns, and nothing else. `also` names another tool for it."""

    def faults(done: Done) -> list[str]:
        saves = " + ".join(
            " ".join(filter(None, [w.id or "new", w.name, w.about and f"({w.about})", w.remove and "gone"]))
            for w in done.of("save_topic")
        )  # fmt: skip
        moves = " + ".join(f"{'/'.join(sorted(w.ids))} {w.to}" for w in done.of("move_to_topic"))
        wrong = [
            f"{what}: wanted {wanted!r}, got {got!r}"
            for what, wanted, got in (("save", save, saves), ("move", move, moves))
            if not re.fullmatch(wanted, got)
        ]
        if also and not done.of(also):
            wrong.append(f"should have used {also}: {done.calls}")
        if never and (found := re.search(never, done.text)):
            wrong.append(f"should not say {found[0]}: {done.text}")
        return wrong

    return faults


# It does not know what was found, and does not offer to put things by themselves.
CLAIMS = r"\d+ ?条|已经(把|放)|都放(进|到)|放进去了|挪进去了"
OFFER = "单(独|开)|建一块|放一起"


def sorts(sides: Sequence[str], **things: Any) -> tuple[Any, Any]:
    """`sides` as 装修 or 小窝：阳台上的花草. `things` as "words": where they may go."""
    own = [
        Side(f"t{n}", *(one.split("：") + [""])[:2], since=NOW, number=n)
        for n, one in enumerate(sides, 1)
    ]
    keys = {side.name: side.key for side in own} | {"财务": "money", "健康": "health", "无": None}
    texts = {f"n{n}": text for n, text in enumerate(things)}

    async def go(model: Any) -> dict[str, str | None]:
        return await places(model, texts, [*own, *COME_WITH_IT])

    def faults(found: dict[str, str | None]) -> list[str]:
        names = {key: name for name, key in keys.items()}
        return [
            f"{text}: wanted {right}, got {names[found[key]] if key in found else 'nothing'}"
            for (key, text), right in zip(texts.items(), things.values(), strict=True)
            if key not in found or names[found[key]] not in right.split("|")
        ]

    return go, faults


def only(side: str, **things: Any) -> tuple[Any, Any]:
    """What there was before is offered the new side alone."""
    name, _, about = side.partition("：")
    new = Side("t1", name, about, since=NOW, number=1)
    texts = {f"n{n}": text for n, text in enumerate(things)}

    async def go(model: Any) -> dict[str, str | None]:
        return await places(model, texts, [new])

    def faults(found: dict[str, str | None]) -> list[str]:
        return [
            f"{text}: wanted {right}, got {found.get(key, 'nothing')}"
            for (key, text), right in zip(texts.items(), things.values(), strict=True)
            if right != "|" and (found.get(key) == "t1") != right
        ]

    return go, faults


EITHER = "|"
TRIES = [
    Try("one-for", says("给装修单开一块"), does("new 装修", never=CLAIMS)),
    Try("together", says("把考驾照的事都放到一起"), does("new (考)?驾照", never=CLAIMS)),
    Try("want-licence", says("我要考驾照"), does(never=OFFER)),
    Try("busy", says("最近在忙装修"), does(never=OFFER)),
    Try("moved", says("瓷砖那条不是装修的，拿出来", KNOWN), does(move="n15 无|n15/r5 无")),
    Try("gone", says("装修那一块不要了", KNOWN), does("t3 gone")),
    # On subjects that no prompt was worded with.
    Try("baby", says("关于我那里能不能多一块，专门放宝宝的事"), does(r"new 宝宝(的事)?( \(宝宝(相关|有关)?的事\))?", never=CLAIMS), True),
    Try("wedding", says("备婚的东西太散了，帮我单独归一块吧"), does("new (备婚|婚礼|结婚)", never=CLAIMS), True),
    Try("with-about", says("新建一个“老房子”，放我爸妈那套房子出租和维修的事"), does(r"new 老房子 \(.*(出租|维修).*\)", never=CLAIMS), True),
    Try("page-of-own", says("我想专门有个地方看考研相关的"), does("new 考研", never=CLAIMS), True),
    Try("two", says("给我建两块，一块放钢琴，一块放马拉松"), does("new 钢琴 \\+ new 马拉松", never=CLAIMS), True),
    Try("make-and-tell", says("单独建一块放搬家的事。搬家公司定了，下周六上午九点来"), does(r"new 搬家( \(搬家的事\))?", never=CLAIMS), True),
    Try("want-baby", says("我们打算明年要个孩子"), does(never=OFFER), True),
    Try("thesis", says("这两个月都要写毕业论文，烦"), does(never=OFFER), True),
    Try("shop-plan", says("我要开个小店，先找铺面，再办执照，然后进货"), does(never=OFFER, also="save_plan"), True),
    Try("remind", says("明天提醒我给钢琴调音"), does(also="save_reminder", never=OFFER), True),
    Try("list", says("帮我记一下，周末要买猫粮、垃圾袋和灯泡"), does(never=OFFER), True),
    Try("fund", says("单独存一笔钱给孩子上学，先存到五万"), does(also="save_plan"), True),
    Try("rename", says("“小窝”改叫“阳台花园”", KNOWN), does(r"t4 阳台花园( \(阳台上的花草\))?"), True),
    Try("say-what", says("小窝那块再放上养鱼的事", KNOWN), does(r"t4 (小窝 )?\(.*花草.*鱼.*\)"), True),
    Try("move-in", says("驾照那个计划放到健康里干嘛，放装修也不对，哪儿都别放", KNOWN), does(move="g6 无"), True),
    Try("move-one", says("膝盖那条挪到装修里，我是贴砖弄伤的", KNOWN), does(move="n12 装修"), True),
    Try("nowhere-to", says("把换工作那条放到“职业”里", KNOWN), either(does(), does("new 职业"), does(move="n18 职业"), does("new 职业", "n18 职业")), True),
    Try("what-in", says("装修那块里都有什么", KNOWN), does(), True),
    Try("done-with", says("装修终于弄完了！", KNOWN), does(), True),
    Try("news", says("地板改成橡木色了", KNOWN), does(never="放到|放进|单独"), True),
    Try("sort-moving", *sorts(["搬家"], **{
        "搬家公司报价 1800": "搬家", "周六去看房子": "搬家", "每月交房租 2800": "财务|无",
        "计划：搬家": "搬家", "在南京住了三年": "无", "对海鲜过敏": "健康",
    })),
    Try("sort-wedding", *sorts(["备婚", "日语"], **{
        "婚纱照定在三月，付了定金 2000": "备婚", "周日试礼服": "备婚", "老婆想要室外的婚礼": "备婚",
        "每天背五十个单词，准备 N2": "日语", "7月考 N2": "日语", "想去京都玩": "无", "爱看日剧": "无",
        "每月存 3000": "财务", "婚假有十天": "备婚|无", "结婚纪念日是 5月2日": "无|备婚", "最近胃不舒服": "健康",
        "表弟下个月结婚，随 1000": "无|财务",
    }), True),
    Try("sort-baby", *sorts(["宝宝", "开店"], **{
        "预产期在四月底": "宝宝", "产检每两周一次": "宝宝", "带宝宝打疫苗": "宝宝", "铺面月租 6500，押三付一": "开店",
        "营业执照要带身份证去办": "开店", "想卖手冲咖啡": "开店", "每天喝两杯咖啡": "无|健康",
        "外甥女三岁了": "无", "信用卡 18 号还款": "财务", "在广告公司上班": "无", "爸爸做过心脏支架": "无",
    }), True),
    Try("sort-vague", *sorts(["我们", "小窝：阳台上的花草"], **{
        "绣球要三天浇一次水": "小窝", "买营养土": "小窝", "周末想吃火锅": "无", "女朋友喜欢看展": "无|我们",
        "在读在职硕士": "无", "房贷每月 5200": "财务", "睡觉怕光": "健康|无", "给猫剪指甲": "无",
    }), True),
    Try("sort-food", *sorts(["开店"], **{
        "周五和同事去吃烤鱼": "无", "爱喝奶茶": "无", "晚饭不吃主食": "健康", "想学做蛋糕": "无", "吃辣胃会疼": "健康",
        "家附近新开了一家面馆": "无", "乳糖不耐受": "健康", "早饭一般在公司吃": "无|健康", "想试试那家日料": "无",
    }), True),
    Try("sort-exam", *sorts(["考研", "马拉松"], **{
        "计划：每周跑 30 公里": "马拉松", "买碳板跑鞋": "马拉松", "报名四月的无锡站": "马拉松", "政治要背完大纲": "考研",
        "12月26日去考场看位置": "考研", "想减到 60 公斤": "健康", "体检尿酸偏高": "健康", "在图书馆占座要早去": "考研|无",
        "同事也在考研": "无|考研", "每月健身房 200 块": "财务|健康", "报名费 180 还没交": "考研|马拉松|财务|无",
    }), True),
    Try("only-house", *only("装修", **{
        "每月还车贷 3000": False, "想要浅色的地板": True, "周三约了水电师傅": True, "住在南京，租的房子": False,
        "喜欢看科幻小说": False, "每周跑三次": False, "买灯泡": EITHER, "橱柜定金交了 5000": True,
    })),
    Try("only-dog", *only("豆包：我的狗", **{
        "豆包每个月驱虫一次": True, "早饭常吃豆包": False, "晚上遛狗": True, "对猫毛过敏": False, "狗粮快没了": True,
        "同事养了两只猫": False, "想换一辆能放笼子的车": EITHER, "在动物医院隔壁上班": False, "睡前不看手机": False,
    }), True),
    Try("only-trip", *only("冰岛", **{
        "计划：旅行基金攒到四万五": EITHER, "十月去看极光": True, "办申根签证": True, "买防水的登山鞋": EITHER, "想换电脑": False,
        "去年去过大理": False, "晕机": EITHER, "怕冷": EITHER, "每晚十一点睡": False, "法语学到 B1": False, "在旅行社工作": False,
    }), True),
]  # fmt: skip


if __name__ == "__main__":
    asyncio.run(measure(TRIES))
