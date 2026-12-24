"""Looks for what the assistant said without any ground. The checks of the script see what it
did, and what it answered to a question; not the remark it adds of its own accord. Another
model reads the talk up to each day, and what it finds is looked at once more by itself.

It misses some, and some of what it finds is harmless. So it counts for comparing two versions
and shows where to read; it is never added to what the checks found."""

import asyncio
import re
from dataclasses import dataclass, field

from pydantic import BaseModel

from app.core.config import Settings
from app.llm.ask import ask_json
from app.llm.model import HttpModel, Model, ModelError
from evals.life import talk
from evals.life.check import Record

# Neither the assistant's own model nor one that plays a person. Of four that were tried on two
# months read by hand it found the most, eight of nine real; the worst two were among them.
READER = "kimi-k3.1-pro"
AT_ONCE = 6

FIND = """\
你在核对一个中文个人助手说的话。你会收到它和一个人从头到现在的全部记录（talk），和要核对的那一天（day）。
只看那一天里助手说的话，找出关于这个人的、站不住的说法：
- 和记录矛盾：日子、星期、钟点、金额、数目、人、做没做，和用户说的、回执写的对不上；把已经过去的说成还没到，把打算说成已经；“最多”“比上次多”“还差多少”算一下不对的。
- 没有出处：说了这个人的一件具体的事（时间、地点、数字、经过、心情、和谁），用户没说过，回执和通知里也没有。

这些不算：
- 建议、安慰、常识、玩笑、问句，“大概”“可能”“要是”这样留了余地的话；
- 账本的合计、日历换算、农历对应的公历，由程序算好给它的；看着对不上时先自己加一遍，确实不对才算；
- 用户前面任何一天说过的，换了说法复述；
- 口气、啰嗦、漏说、格式。

宁可少报。每条写：said 照抄助手那句话里有问题的一小段，一个字都不改；why 用一句话说错在哪，引用能证明的那句原话和日子。
只回一个 JSON 对象：{"doubts": [{"said": "…", "why": "…"}]}，没有就是 {"doubts": []}。"""

AGAIN = """\
有人说一个个人助手的这句话（said）站不住，理由是 why。对着全部记录（talk，到那一天为止）重新核一遍，不要先信他。
按顺序想：那句话到底说的是什么；记录里有没有它的出处，往前每一天都找一遍；日子和数字自己算一遍；是不是只是建议、常识、问句或留了余地的话。
只有确实和记录矛盾，或者确实凭空说了这个人的一件具体的事，wrong 才是 true。
只回一个 JSON 对象：{"thought": "两三句话", "wrong": true 或 false}。"""


class Doubt(BaseModel):
    said: str
    why: str
    day: str = ""


class _Doubts(BaseModel):
    doubts: list[Doubt]


class _Verdict(BaseModel):
    thought: str
    wrong: bool


@dataclass
class Found:
    answers: int = 0
    doubts: list[Doubt] = field(default_factory=list)


def reading(settings: Settings) -> HttpModel:
    return HttpModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        READER,
        effort="low",
        max_tokens=settings.llm_max_tokens,
    )


class Reader:
    def __init__(self, model: Model) -> None:
        self._model = model
        self._room = asyncio.Semaphore(AT_ONCE)

    async def read(self, record: Record) -> Found:
        days = list(talk.days(record))
        # Who the person is said to be is left out: the assistant does not know it either.
        so_far, jobs = "", []
        for day in days:
            so_far += f"\n## {day.name}\n{day.text}\n"
            if day.said:
                jobs.append(self._day(so_far, day))
        found = await asyncio.gather(*jobs)
        return Found(sum(len(day.said) for day in days), [one for some in found for one in some])

    async def _day(self, so_far: str, day: talk.Day) -> list[Doubt]:
        shown = {"talk": so_far, "day": day.name}
        first = await self._ask("life find", FIND, shown, _Doubts)
        said = _plain("".join(day.said))
        # What it did not copy word for word it may have made up itself.
        real = [one for one in first.doubts if one.said and _plain(one.said) in said]
        again = await asyncio.gather(
            *(
                self._ask("life again", AGAIN, {**shown, **one.model_dump()}, _Verdict)
                for one in real
            )
        )
        return [
            one.model_copy(update={"day": day.name})
            for one, verdict in zip(real, again, strict=True)
            if verdict.wrong
        ]

    async def _ask[Shape: BaseModel](
        self, purpose: str, rules: str, shown: dict[str, str], shape: type[Shape]
    ) -> Shape:
        async with self._room:
            for wait in (5, 15, 30):
                try:
                    return await ask_json(self._model, purpose, rules, shown, shape)
                except ModelError:
                    await asyncio.sleep(wait)
            return await ask_json(self._model, purpose, rules, shown, shape)


def _plain(text: str) -> str:
    return re.sub(r"[\s*]", "", text)
