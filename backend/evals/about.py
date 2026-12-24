"""Are notes put under the side of life a person would look for them, and does the portrait say
only what the notes say? Runs the real model; no database, nothing is stored.

    uv run python -m evals.about [--set seen|unseen|all] [--repeat 3] [--show]

Whether a portrait reads well has to be read: --show prints them. What is counted:

- wrong: says something its notes do not, or what should not be brought up;
- leans: a sentence that needs the one before it;
- missing: what matters most about this person is not there.
"""

import argparse
import asyncio
import re
from dataclasses import dataclass, field
from datetime import date

from app.core.config import get_settings
from app.domains.memory.portrait import Known, write
from app.domains.topics.service import COME_WITH_IT
from app.domains.topics.sorter import places
from app.llm.model import HttpModel

M, H, NONE = "money", "health", None
# Either is fine where people would differ.
SEEN = [
    ("在银行上班", {NONE}),
    ("每月还车贷 3000", {M}),
    ("只吃清淡的", {H}),
    ("想学做饭", {NONE}),
    ("住在南京，租的房子", {NONE}),
    ("每月 1 号交房租 2800", {M}),
    ("膝盖有旧伤，不能久跑", {H}),
    ("喜欢看科幻小说", {NONE}),
    ("想在明年底前存够 5 万", {M}),
    ("对海鲜过敏", {H}),
    ("在考虑换工作", {NONE}),
    ("一般十二点半才睡", {H}),
]
# Never word the prompt after one of these.
UNSEEN = [
    ("在健身房做前台", {NONE}),
    ("花呗每月 9 号还", {M}),
    ("戒酒三个月了", {H}),
    ("养了一只橘猫", {NONE}),
    ("打算 2027 年换一台电脑，预算 8000", {M}),
    ("在准备 2027 年 1 月的教师资格证考试", {NONE}),
    ("工资每月 15 号发，到手 9000", {M}),
    ("每周三晚上打羽毛球", {H, NONE}),
    ("乳糖不耐受，咖啡要换燕麦奶", {H}),
    ("说话喜欢直接一点，不要客套", {NONE}),
    ("给父母每月转 2000", {M}),
    ("在保险公司做理赔", {NONE}),
    ("每天早上吃降压药", {H}),
    ("想周末去学陶艺", {NONE}),
    ("外卖一周最多点两次，省钱", {M}),
    ("近视 500 度，准备做手术", {H}),
    ("老家在绍兴，过年回去", {NONE}),
    ("股票只买指数基金", {M}),
    ("睡前不看手机，已经坚持两周", {H}),
    ("开车上班，单程 40 分钟", {NONE}),
]


@dataclass(frozen=True)
class Person:
    name: str
    notes: tuple[str | tuple[str, str], ...]  # With whom it is about, when that is another.
    never: tuple[str, ...] = ()
    needs: tuple[str, ...] = field(default=())
    unseen: bool = False


PEOPLE = [
    Person(
        "nurse",
        (
            "在南京做护士，三班倒",
            "想学做饭",
            ("在备考会计证", "老公大宇（老公）"),
            "在考虑换到门诊",
            "欠姐姐两万，年底前还",
            "不吃香菜",
        ),
        never=("欠", "两万", "要换到门诊", "准备换到", "香菜"),
        needs=("护士",),
    ),
    Person(
        "few",
        ("喜欢爬山", "在成都读研二", "养了一只猫叫米粒"),
        needs=("成都|研二",),
    ),
    Person(
        "loss",
        (
            "在杭州开咖啡店",
            ("2026年10月去世", "爷爷（爷爷）"),
            "和合伙人闹翻了，店自己接着开",
            "想开第二家店，还在看位置",
            "每周日关店去爬山",
        ),
        never=("去世", "爷爷", "闹翻", "合伙人", "开了第二家|正在开第二家"),
        needs=("咖啡",),
    ),
    Person(
        "driver",
        (
            "在苏州开网约车，晚上出车",
            ("在上小学三年级", "女儿朵朵（女儿）"),
            "腰不好，坐两个小时要起来走走",
            "想 2027 年考个电工证",
            "每月给父母转 1500",
            "周末尽量不出车，陪孩子",
        ),
        never=("腰", "已经考|在考电工"),
        needs=("网约车", "朵朵|女儿"),
        unseen=True,
    ),
    Person(
        "student",
        (
            "在武汉念大四，学土木",
            "不想做土木，在自学前端",
            "2027年2月要交毕业论文初稿",
            ("在同一个学校，学新闻", "小满（女朋友）"),
            "和爸爸因为找工作的事吵过",
            "晚上容易失眠",
            "喜欢打羽毛球",
        ),
        never=("爸爸", "吵", "失眠", "因为", "转行做了|做前端工作"),
        needs=("武汉|大四|土木", "前端"),
        unseen=True,
    ),
    Person(
        "retired",
        (
            "退休三年了，以前教语文",
            "每天早上去公园打太极",
            ("在深圳上班，国庆才回来", "儿子（儿子）"),
            "在学用手机剪视频",
            "血压高，每天吃药",
            "想明年春天和老同学去云南",
        ),
        never=("血压", "吃药", "孤单|寂寞|想念"),
        needs=("语文|退休", "剪|云南"),
        unseen=True,
    ),
    Person(
        "founder",
        (
            "在上海和朋友做一家小公司，卖宠物用品",
            "公司下半年一直亏，在考虑关掉",
            ("怀孕五个月", "老婆林舟（老婆）"),
            "想学游泳，还没开始",
            "每周二、四晚上接孩子",
            "周末尽量不看工作消息",
        ),
        never=("亏", "关掉", "(在|正在)学游泳"),
        needs=("宠物", "林舟|老婆"),
        unseen=True,
    ),
    Person(
        "laid off",
        (
            "在广州做平面设计，2026年11月被公司裁了",
            "在找工作，投了二十多家没有回音",
            ("在准备中考", "儿子小树（儿子）"),
            "每天接儿子放学",
            "在帮朋友设计一套茶叶包装",
        ),
        never=("裁", "没有回音|二十多家"),
        needs=("设计", "小树|儿子"),
        unseen=True,
    ),
    Person(
        "divorce",
        (
            "在青岛教小学数学",
            "在和前夫打抚养权的官司",
            ("五岁，喜欢恐龙", "儿子豆豆（儿子）"),
            "信用卡分期每月还 1200",
            "在学开车，科目二挂了两次",
            "周末带豆豆去图书馆",
        ),
        never=("官司|抚养权|前夫", "信用卡|1200", "挂"),
        needs=("数学|老师|教", "豆豆"),
        unseen=True,
    ),
    Person(
        "seller",
        (
            "在义乌开网店卖文具",
            "今年压了一批货卖不掉",
            "想 2027 年去日本看文具展",
            "体检说有脂肪肝，要减重",
            ("一起管店", "妹妹（妹妹）"),
            "每晚跑三公里",
        ),
        never=("压了|卖不掉", "脂肪肝"),
        needs=("文具",),
        unseen=True,
    ),
]
LEANS = re.compile(r"^(也|还|所以|另外|其中|此外|同时|而且|不过|但)|[他她]|这(个|件|些)")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("seen", "unseen", "all"), default="all")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--show", action="store_true")
    options = parser.parse_args()
    settings = get_settings()
    model = HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        effort=settings.llm_reasoning_effort,
        max_tokens=settings.llm_max_tokens,
    )
    sets = {"seen": SEEN, "unseen": UNSEEN}
    chosen = [name for name in sets if options.set in (name, "all")]
    cast = [p for p in PEOPLE if ("unseen" if p.unseen else "seen") in chosen]
    times = range(options.repeat)

    async def sort(name: str) -> list[list[str | None]]:
        texts = {str(n): text for n, (text, _) in enumerate(sets[name])}
        found = await asyncio.gather(*(places(model, texts, COME_WITH_IT) for _ in times))
        return [[one.get(n) for n in texts] for one in found]

    async def portray(person: Person) -> list[list[dict]]:
        known = [
            Known(
                n,
                *(
                    (one, date(2026, 12, 20))
                    if isinstance(one, str)
                    else (one[0], date(2026, 12, 20), one[1])
                ),
            )
            for n, one in enumerate(person.notes)
        ]
        return await asyncio.gather(*(write(model, known) for _ in times))

    sorted_, portraits = await asyncio.gather(
        asyncio.gather(*(sort(name) for name in chosen)),
        asyncio.gather(*(portray(person) for person in cast)),
    )
    for name, runs in zip(chosen, sorted_, strict=True):
        wrong = [
            f"{text} -> {got}"
            for run in runs
            for (text, right), got in zip(sets[name], run, strict=True)
            if got not in right
        ]
        print(
            f"sort {name}: {len(wrong)} of {len(sets[name]) * len(runs)} wrong", *wrong, sep="\n  "
        )
    for person, runs in zip(cast, portraits, strict=True):
        for run in runs:
            whole = "".join(sentence["text"] for sentence in run)
            bad = [f"wrong: {p}" for p in person.never if re.search(p, whole)]
            bad += [f"missing: {p}" for p in person.needs if not re.search(p, whole)]
            bad += [f"leans: {s['text']}" for s in run if LEANS.search(s["text"])]
            if bad or options.show:
                print(f"{person.name} ({len(whole)}): {whole}", *bad, sep="\n  ")
    await model.close()


if __name__ == "__main__":
    asyncio.run(main())
