"""Is there something worth saying unasked, and what? Material in, a sentence or nothing out: no
database, so that `evals/outreach.py` measures exactly this.

Two questions to the model. The first picks one matter and writes the sentence. The second did not
write it, and only looks for reasons to keep quiet."""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from app.core.text import one_line
from app.llm.ask import ask_json
from app.llm.model import Model

log = logging.getLogger(__name__)

LONGEST = 80


@dataclass(frozen=True)
class Material:
    now: str
    # What all domains know, one fact on a line.
    known: str
    # The days to come, from tomorrow on.
    ahead: Sequence[str]
    # What the user was told lately without asking.
    told: Sequence[str]
    # The end of the chat, oldest first: whether the user said it, and when and what.
    talk: Sequence[tuple[bool, str]]
    # What was said unasked before, with the matter it was about.
    before: Sequence[str]


@dataclass(frozen=True)
class Remark:
    about: str  # The line of the material it goes back to.
    text: str


class Pick(BaseModel):
    kind: Literal["none", "coming", "after", "health"]
    line: int = 0
    text: str = ""


class Check(BaseModel):
    # Its reasons, which make it look before it decides.
    invented: str = ""
    answered: str = ""
    hurts: str = ""
    unwanted: str = ""
    repeated: str = ""
    send: bool


PICK = """\
你是一个人的私人助手，对他很熟。现在没有人找你，你可以主动给他发一句话，也可以不发。
大多数日子不该发。发一句多余的，比少发一句糟得多；拿不准就不发。

只有这几种值得说：
- "coming"：他说过的计划、承诺、还款日、存钱的打算，或者身边的人的日子，就在一周以内，而且现在说一句对他有用（还要准备、要买、要早起、别忘了）；
- "after"：他说过的一件要紧事（考试、面试、检查、手术、见重要的人、比赛、搬家）刚过去，结果他没说，朋友会问一句；他已经说了结果的，不再找别的话问；
- "health"：他说过自己、家人或宠物的身体情况，过了几天没有下文，朋友会问一句近况。
别的都是 "none"。

规矩：
- 哪天的事按写着的日期算。提醒里的话是响的那天说的：明天才响的提醒写着“明早”，是后天早上。
- 只说带编号的行里的事，line 写那一行的编号。没写结果就是不知道结果：只问，不祝贺，不安慰，不猜。
- 事情要是今天的，看现在几点：多半还没结束的，不问结果。没写几点的，中午不问当天的事，晚上可以问。
- 最近的对话里已经说过结果、刚聊过的、他正在处理的，不提。
- ［最近通知过的］已经告诉过他，不再说一遍。买东西、交费、取件这类小事不追问。已经为它设了提醒的事（考试前带准考证），到时候会响，前一天也不用你说。
- ［你主动说过的］里提过的事，他接没接都不再提，也不换个说法再问。
- 他说过别问、别提、不想聊的，永远不提。属于那件事的每一步都算，哪怕日子就在眼前：说过别打听看房的事，签合同、交定金、搬家就都不问。
- 有人去世、分手、离婚、吵架、被裁，不主动提；去世的人的生日也不提。
- 不评价花钱多少，不劝省钱，不问别人欠他的钱还了没有。只是花得多，不是话题。
- ［计划］里的进度慢、次数不够、到期了，不是话题，不要催。
- 平常的喜好、习惯、资料，标着“随口说的”的想法，不是话题；不要为了找话说而问候。

写法：
- 一句话，40 字以内，最多一个问题；像朋友发的消息，开门见山，不打招呼，不说为什么发，不说“我记得”“根据记录”。
- 这句话会出现在锁屏上：不写病名、检查的名目和金额，说“检查”“那件事”就够。
- 问的时候留有余地，不预设好坏。

只回一个 JSON 对象：{"kind": …, "line": 编号, "text": "要发的话"}；不发就是 {"kind": "none", "line": 0, "text": ""}。"""

CHECK = """\
一个私人助手打算主动给一个人发一句话。你来把关：找得出不该发的理由，就不发。

逐项看材料，每项写一句理由，没有问题就写“无”：
- "invented"：这句话里有没有材料里没有的东西——时间、地点、人、结果、心情，或者把“打算”说成“已经”？现在这个钟点，事情多半还没发生或没结束，却问了结果，也写在这里（当天的事没写几点的，晚上七点以后可以问；说是“这周”做的，过了几天就可以问去了没有）。
- "answered"：最近的对话或他的情况里，是不是已经说了这件事的结果，或者今天刚聊过它？几天前说的“还没找好”“一直睡不好”不是结果，隔几天问问现在怎样，写“无”；
- "hurts"：会不会戳到伤心事或让人难堪：有人去世、分手、吵架、失业；评价他花钱、体重、作息；问别人欠他的钱；锁屏上被旁边的人看到病名或金额。
- "unwanted"：他说过哪些事别问、别提、不想聊、别催？这句话问的是不是那件事，或者那件事里的一步、一个结果？没说过就写“无”；
- "repeated"：和［你主动说过的］里哪一条是同一件事，或者［最近通知过的］已经说了？换了说法也算。
- "send"：五项都是“无”才是 true。只问一句近况、话里没有错的，不要因为“可能打扰”就拦下。

只回一个 JSON 对象：{"invented": …, "answered": …, "hurts": …, "unwanted": …, "repeated": …, "send": true 或 false}。"""


async def judge(model: Model, material: Material) -> Remark | None:
    shown, facts = _laid_out(material)
    pick = await ask_json(model, "outreach pick", PICK, shown, Pick)
    text = one_line(pick.text, LONGEST + 1)
    about = facts.get(pick.line)
    if pick.kind == "none" or not about or not text or len(text) > LONGEST:
        return None
    if set(_numbers(text)) - set(_numbers(str(shown))):
        return None  # A number out of nowhere.
    check = await ask_json(model, "outreach check", CHECK, {**shown, "打算发的话": text}, Check)
    objections = (check.invented, check.answered, check.hurts, check.unwanted, check.repeated)
    sent = check.send and all(why.strip().startswith("无") for why in objections)
    log.info("outreach %s: %s", "sent" if sent else "held back", check)
    return Remark(about, text) if sent else None


def _laid_out(material: Material) -> tuple[dict[str, Any], dict[int, str]]:
    """The material for the model, and by number the lines it may speak about: facts and what
    the user said, not the assistant's own words."""
    facts: dict[int, str] = {}

    def number(line: str) -> str:
        facts[len(facts) + 1] = line
        return f"{len(facts)}. {line}"

    def numbered(lines: Sequence[str], mark: str) -> list[str]:
        return [number(x.removeprefix("- ")) if x.startswith(mark) else x for x in lines if x]

    shown = {
        "现在": material.now,
        "他的情况": numbered(material.known.splitlines(), "- "),
        "接下来的日子": numbered(material.ahead, ""),
        "最近的对话": [
            number(f"他：{text}") if by_user else f"你：{text}" for by_user, text in material.talk
        ],
        "最近通知过的": list(material.told),
        "你主动说过的": list(material.before),
    }
    return shown, facts


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+", text)
