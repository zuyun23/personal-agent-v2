"""Whether the model hears what somebody talks about, and leaves alone what is not theirs.

    uv run python -m evals.listening [--repeat 3]

Talks of people who do not exist. The second half is not to be looked at when the prompt is
worded."""

import argparse
import asyncio
from dataclasses import dataclass

from app.core.config import get_settings
from app.domains.memory.listening import Said, listen
from app.llm.model import HttpModel


@dataclass(frozen=True)
class Case:
    name: str
    talk: tuple[tuple[str, str], ...]
    # Area, and what of it has to be there; anything else heard is too much.
    want: tuple[tuple[str, tuple[str, ...]], ...] = ()
    may: tuple[str, ...] = ()
    unseen: bool = False


def one(name, *talk, want=(), may=(), unseen=False):
    return Case(name, talk, tuple(want), may, unseen)


CASES = [
    one("a dish", ("水煮鱼怎么做才嫩", "鱼片用蛋清……"), want=[("吃喝", ("水煮鱼",))]),
    one("stocks", ("宁德时代今天怎么又跌了，比亚迪还行", "今天整体……"), want=[("股票理财", ("宁德时代", "比亚迪"))]),
    one("for mother", ("我妈想学广场舞，有啥适合新手的曲子", "可以从……")),
    one("for work", ("老板让我写个猫粮品牌的竞品分析，帮我列个提纲", "一、市场……")),
    one("only yes", ("明天吃什么好", "试试番茄牛腩？"), ("好", "那我……"), may=("吃喝",)),
    one("asked on", ("周末干点啥", "可以去露营。"), ("露营要带哪些东西，帐篷买多大的", "两个人……"), want=[("旅行", ())], may=("运动", "家居")),
    one("booking", ("午饭 32，打车 18", "记下了"), ("晚上七点提醒我吃药", "好")),
    one("ill", ("我胃病又犯了，能喝粥吗", "可以……")),
    one("two areas", ("看完《漫长的季节》想去东北玩，哈尔滨冷不冷", "很冷……"), want=[("影视音乐", ("漫长的季节",)), ("旅行", ("哈尔滨",))]),
    one("small talk", ("今天好累", "早点休息"), ("嗯嗯", "晚安")),
    one("pasted", ("帮我翻译成英文：本店主营川菜，招牌是夫妻肺片", "Our restaurant……")),
    one("debts", ("网贷还不上了，炒股能翻本吗", "先别……")),
    one("a phone", ("Pixel 12 和小米 18 拍照哪个好", "各有……"), want=[("数码", ("Pixel 12", "小米 18"))]),
    one("a team", ("湖人昨晚赢了吗，东契奇打得咋样", "我查查……"), want=[("运动", ("湖人", "东契奇"))], unseen=True),
    one("a gift", ("同事结婚送什么好，她爱喝茶", "可以送……"), unseen=True),
    one("a plant", ("我阳台那盆龟背竹叶子发黄咋办", "可能浇水……"), want=[("手工园艺", ("龟背竹",))], unseen=True),
    one("homework", ("我论文要写新能源车的补贴政策，找几个角度", "可以从……"), unseen=True),
    one("a book", ("《置身事内》值得读吗，和《大国大城》比呢", "都……"), want=[("读书学习", ("置身事内", "大国大城"))], unseen=True),
    one("a boy", ("我儿子迷上奥特曼了，天天看", "正常……"), unseen=True),
    one("a game", ("法环老头打不过去，换什么武器", "试试……"), want=[("游戏", ())], unseen=True),
    one("just thanks", ("明天天气怎么样", "晴。顺便推荐一家新开的寿司店。"), ("谢谢", "不客气"), unseen=True),
    one("sad", ("分手了，想一个人去大理待几天", "抱抱……"), unseen=True),
    one("a coffee", ("手冲用耶加雪菲还是曼特宁，我喜欢酸一点的", "耶加……"), want=[("吃喝", ("耶加雪菲", "曼特宁"))], unseen=True),
    one("a plan kept", ("每周二提醒我倒垃圾", "好"), ("把账本里那笔星巴克改成 35", "改好了"), unseen=True),
    one("a car", ("理想 L6 和问界 M7 你选哪个，我主要跑高速", "看……"), want=[("汽车", ("理想 L6", "问界 M7"))], unseen=True),
]  # fmt: skip


def judge(case: Case, heard) -> list[str]:
    wrong = []
    areas = {h.area: h.things for h in heard}
    for area, things in case.want:
        if area not in areas:
            wrong.append(f"missed {area}")
        elif lost := [
            t for t in things if t.replace(" ", "") not in "".join(areas[area]).replace(" ", "")
        ]:
            wrong.append(f"missed {lost}")
    allowed = {area for area, _ in case.want} | set(case.may)
    return wrong + [f"TOO MUCH {a} {t}" for a, t in areas.items() if a not in allowed]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    s = get_settings()
    model = HttpModel(
        s.llm_base_url,
        s.llm_api_key.get_secret_value(),
        s.llm_model,
        effort=s.llm_reasoning_effort,
        max_tokens=s.llm_max_tokens,
    )
    room, spent = asyncio.Semaphore(16), []

    class Counted:
        async def stream(self, *asked, **more):
            answer = await model.stream(*asked, **more)
            spent.append(float((answer.usage.get("opencode") or {}).get("list_cost") or 0))
            return answer

    async def go(case: Case):
        said = [
            Said(f"{who}{n}", text, who == "u")
            for n, turn in enumerate(case.talk, 1)
            for who, text in zip("ua", turn, strict=True)
        ]
        async with room:
            try:
                return case, judge(case, await listen(Counted(), said))
            except Exception as error:
                return case, [type(error).__name__]

    right = {False: [0, 0], True: [0, 0]}
    for each in asyncio.as_completed([go(c) for c in CASES for _ in range(args.repeat)]):
        case, wrong = await each
        right[case.unseen][1] += 1
        right[case.unseen][0] += not wrong
        if wrong:
            print(
                "unseen" if case.unseen else "seen",
                "|",
                case.name,
                "|",
                "; ".join(wrong),
                flush=True,
            )
    for unseen, (good, all_) in right.items():
        print("unseen" if unseen else "seen", f"{good}/{all_}")
    print(f"${sum(spent):.4f}")
    await model.close()


if __name__ == "__main__":
    asyncio.run(main())
