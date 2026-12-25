"""Which of many notes have to do with something. By the words they share, for now: whoever finds
a better way puts it in `closest`, and nothing else has to know."""

import math
import re
from collections import Counter
from collections.abc import Sequence

# What does harm when it is forgotten: health, what somebody must not have, and what is owed.
# Better one too many than one too few; it only decides what stays when not all of it fits.
VITAL = re.compile(
    "过敏|哮喘|癫痫|血压|血糖|血脂|糖尿|心脏|肝炎|肝硬化|肾|怀孕|孕期|手术|慢性|确诊|[有得]病|的病|病[史了]"
    "|吃药|服药|用药|的药|处方|药片|胶囊|胰岛素|医生|忌口|忌讳|不能[吃喝碰用]|不吃|不喝|吃不了|喝不了|不耐"
    "|清真|回民|吃素|素食|千万|绝对不"
    "|[借欠](?!口|条件|鉴|此)|贷款?|还款|还清|信用卡|押金|担保"
    "|去世|过世|不在了|离婚"
)


# A pair with one of these is no word of its own, as 一只 in 养了一只乌龟.
SMALL = set("一二两三几个只的了着过是在有和不很就都也还我你他她它这那")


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


def alike(one: str, other: str) -> bool:
    """Whether they share a word, which is two characters at least."""
    both = set(pieces(one)) & set(pieces(other))
    return any(len(piece) > 1 and not SMALL & set(piece) for piece in both)
