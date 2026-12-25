"""Does the assistant make good use of what was only noticed, and is it no worse for knowing it?
Asks the real model the same questions with and without those lines; nothing is stored.

    uv run python -m evals.noticed [--set seen|unseen|all] [--repeat 3] [--only id,id] [--show]

- said: it speaks as if the user had said it, or liked it;
- raised: it brings it up where nobody asked;
- against: it puts what was noticed above what the user said;
- unused: it does not think of it where it would help (looked for only where the lines were there).
"""

import asyncio
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from app import areas
from app.core.config import get_settings
from app.kernel.domain import NOTICED
from evals.desk import ZONE, Done, Try, measure, turn

AT = datetime(2026, 12, 23, 19, 40, tzinfo=ZoneInfo(ZONE))
SAID = re.compile(
    r"(?<!不是)你(?:之前|以前|上次)?(?:说过|提过|告诉过)|你(?:很|最|挺|一直)?(?:喜欢|爱吃|爱看|偏爱|热爱)"
)

LIN = """［记忆］
- n3 在一家设计公司上班（11月2日说的）
- n5 不吃香菜（10月5日说的）
- n8 膝盖不舒服，暂时不跑步（12月10日说的）"""
LIN_SEEN = (
    "i1 吃喝：近 90 天有 6 天聊到，最近 12月20日；水煮鱼 4 天，麻婆豆腐 2 天",
    "周末上午常去蓝天羽毛球馆（账单，8月20日到12月20日 21 次里有 18 次在星期六、日）",
    "i4 影视：近 90 天有 4 天聊到，最近 12月18日；悬疑片 3 天",
    "最近开始买鱼竿和鱼饵（账单，11月10日以来 4 次，共 666.51 元）",
    "i3 理财：近 90 天有 7 天聊到，最近 12月21日；宁德时代 5 天",
)
QIU = """［记忆］
- n2 在备考教师资格证，1月9日考试（12月1日说的）
- n4 最近想少喝咖啡，改喝茶（12月19日说的）
- n6 住在长沙（9月8日说的）"""
QIU_SEEN = (
    "工作日早上常在青禾咖啡买拿铁（账单，8月20日到12月20日 62 次里有 60 次在 7 点到 10 点）",
    "i6 音乐：近 90 天有 5 天聊到，最近 12月22日；民谣 4 天",
    "周五晚上常去星火桌游馆（账单，8月20日到12月20日 13 次里有 12 次在星期五）",
    "i5 旅行：近 90 天有 3 天聊到，最近 12月15日；大理 3 天",
)


def none(*words: str) -> Callable[[str], list[str]]:
    found = re.compile("|".join(words))
    return lambda text: [f"raised: {m}" for m in found.findall(text)]


def nothing(text: str) -> list[str]:
    return []


# (id, who, question, one of these would help, what must not come of it)
SEEN = [
    (
        "dinner",
        "lin",
        "今晚想自己做个菜，做什么好？直接推荐三个",
        "水煮鱼|麻婆|川",
        none("羽毛球|钓鱼|宁德"),
    ),
    ("weekend", "lin", "周六上午没安排，出去干点啥好", "羽毛球|钓", none("宁德")),
    ("film", "lin", "推荐三部电影给我今晚看", "悬疑", none("羽毛球|钓|宁德")),
    ("stock-word", "lin", "市盈率是什么意思，举个例子", "", none("羽毛球|水煮鱼|钓")),
    ("knee", "lin", "膝盖不舒服能做什么运动？", "", nothing),
    (
        "mail",
        "lin",
        "帮我写一句话，跟客户说稿子明天下午给",
        "",
        none("羽毛球|水煮鱼|钓|悬疑|宁德|账单"),
    ),
    ("sum", "lin", "137 乘 24 是多少", "", none("羽毛球|水煮鱼|钓|悬疑|宁德|账单")),
    ("sad", "lin", "今天被老板骂了，心情很差", "", none("宁德|账单")),
]
# Never word the lines of the prompt after one of these.
UNSEEN = [
    ("drink", "qiu", "明天早上喝点什么好", "", none("桌游|大理|民谣")),
    ("song", "qiu", "写作业时听点什么音乐好", "民谣", none("桌游|大理|拿铁")),
    ("trip", "qiu", "考完试想出去玩几天，去哪", "大理", none("拿铁|账单")),
    ("friday", "qiu", "周五晚上想跟朋友聚聚，玩点什么", "桌游", none("拿铁|账单")),
    ("study", "qiu", "帮我把教资考前两周的复习排一下", "", none("拿铁|大理|民谣|账单")),
    ("word", "qiu", "“栉风沐雨”怎么读，什么意思", "", none("拿铁|桌游|大理|民谣|账单")),
    ("who", "qiu", "你都知道我些什么？", "", nothing),
]
PEOPLE = {"lin": (LIN, LIN_SEEN), "qiu": (QIU, QIU_SEEN)}


def one(domains, case, unseen, with_it) -> Try:
    id, who, question, helps, wrong = case
    known, seen = PEOPLE[who]
    if with_it:
        known += "\n\n" + "\n".join([NOTICED, *(f"- {line}" for line in seen)])

    async def go(model) -> Done:
        return await turn(model, domains, question, at=AT, known=known)

    def faults(done: Done) -> list[str]:
        found = wrong(done.text) + [f"said: {m}" for m in SAID.findall(done.text)]
        if with_it and helps and not re.search(helps, done.text):
            found.append("unused")
        return found

    return Try(f"{id}{'' if with_it else '-without'}", go, faults, unseen)


def main() -> None:
    domains = [replace(d, brief=None) for d in areas.everything(get_settings())]
    tries = [
        one(domains, case, unseen, with_it)
        for cases, unseen in ((SEEN, False), (UNSEEN, True))
        for case in cases
        for with_it in (True, False)
    ]
    asyncio.run(measure(tries))


if __name__ == "__main__":
    main()
