"""Which of many notes have to do with something. By the words they share, for now: whoever finds
a better way puts it in `closest`, and nothing else has to know."""

import math
import re
from collections import Counter
from collections.abc import Sequence

# What does harm when it is forgotten. First the body: illness, medicine, what somebody must not
# have. Then what is owed, and what hurts when it is mentioned. Only for what stays when not all
# of it fits: one too many takes the place of another, so an everyday word is not enough.
BODY = re.compile(
    "过敏|起疹|哮喘|癫痫|血压|降压|血糖|血脂|糖尿|痛风|心脏|心梗|支架|脑梗|中风|肝炎|肝硬化|肾"
    "|癌|肿瘤|抑郁|焦虑症|怀孕|孕期|手术|慢性|确诊|[有得]病|的病|病[史了]"
    "|吃药|服药|用药|的药|处方|药片|胶囊|胰岛素|医生[^，。；]{0,4}[说让叮嘱要]"
    "|忌口|不能[吃喝碰用]|吃不了|喝不了|不耐|清真|回民|吃素|素食"
)
CARE = re.compile(
    "[借欠][^，。；]{0,12}[钱块元万千百]|欠款|借款|贷款|[房车]贷|还款|还清|还钱|信用卡|押金|担保"
    "|去世|过世|人不在了|离婚|忌讳|不吃|不喝|千万[别不要记小]|绝对不"
)


def weight(text: str) -> int:
    """How bad it is not to see this: 2 for the body, 1 for the rest that matters, else 0."""
    return 2 if BODY.search(text) else 1 if CARE.search(text) else 0


# A pair with one of these is no word of its own, as 一只 in 养了一只乌龟.
SMALL = set("一二两三几个只的了着过是在有和不很就都也还我你他她它这那")
# What notes of all kinds have in them: 喜欢吃辣 has nothing to do with 喜欢看电影.
COMMON = re.compile(
    "喜欢|讨厌|每[天周月年]|最近|现在|以前|平时|经常|常去|习惯|已经|开始|打算|准备|计划|时候"
    "|早上|上午|中午|下午|晚上|周末|今年|明年|去年"
)


NOT = re.compile("[不没别]")


def pieces(text: str) -> list[str]:
    """Characters and pairs of them. One says little, but 糖 may be all there is in common."""
    found: list[str] = []
    for run in re.findall(r"[一-鿿]+|[a-z0-9.]+", text.lower()):
        if "一" <= run[0] <= "鿿":
            found += [*run, *pairs(run)]
        else:
            found.append(run)
    return found


def pairs(run: str) -> list[str]:
    return [run[i : i + 2] for i in range(len(run) - 1)]


class Index:
    """BM25 over pieces of words."""

    def __init__(self, texts: Sequence[str]) -> None:
        self._rows = [Counter(pieces(text)) for text in texts]
        lengths = [sum(row.values()) for row in self._rows]
        usual = sum(lengths) / len(lengths) if lengths else 1
        self._long = [0.25 + 0.75 * length / (usual or 1) for length in lengths]
        there = Counter(piece for row in self._rows for piece in row)
        self._worth = {
            piece: math.log(1 + (len(texts) - n + 0.5) / (n + 0.5)) for piece, n in there.items()
        }

    def closest(self, asked: str, most: int) -> list[int]:
        """Only those with something in common; of equal ones the later first."""
        words = set(pieces(asked)) & self._worth.keys()
        scores = []
        for i, row in enumerate(self._rows):
            score = sum(
                self._worth[word] * 2.2 * row[word] / (row[word] + 1.2 * self._long[i])
                for word in words
                if word in row
            )
            if score:
                scores.append((score, i))
        return [i for _, i in sorted(scores, reverse=True)[:most]]


def telling(text: str) -> set[str]:
    """The words in it that say what it is about, each of two characters at least."""
    found = set(pieces(COMMON.sub(" ", text)))
    return {p for p in found if len(p) > 1 and (p == "过敏" or not SMALL & set(p))}


def alike(one: str, other: str) -> bool:
    return bool(telling(one) & telling(other))


def speaks_of(said: str, texts: Sequence[str]) -> list[int]:
    """Which of these were spoken of once more: most of what they say is in the words, not just
    one of them: 花生 alone is not 对花生过敏. Nor is 今天喝咖啡了 about 不喝咖啡."""
    words = telling(said)
    found = []
    for i, text in enumerate(texts):
        its = telling(text)
        both = len(its & words)
        if NOT.search(text) and not NOT.search(said):
            continue
        # With a single word in it, 在上海 is in too much: then all of it has to be there.
        if text in said if len(its) < 2 else both >= 2 and both * 5 >= len(its) * 3:
            found.append(i)
    return found
