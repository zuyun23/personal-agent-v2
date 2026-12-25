"""Whether the check of an invented long life sees what is wrong with it, and whether what the
assistant gets to see of it is counted right."""

from dataclasses import replace
from datetime import date

import pytest

from app.domains.memory import notes
from app.domains.memory.finding import Index
from evals.finding import Nothing, by, look, newest
from evals.old import KINDS, Asked, Life, Old, faults

BEFORE = Old("a", date(2024, 5, 1), "在南京租房", ended=date(2025, 8, 1), by="b")
AFTER = Old("b", date(2025, 8, 1), "在苏州买了房")
MOTHER = Old("c", date(2024, 2, 1), "妈妈对花生过敏", about="妈妈")
OTHERS = [Old(f"h{n}", date(2024, 3, 1), f"小事 {n}") for n in range(300)]
GONE = [Old(f"g{n}", date(2024, 3, 1), f"旧事 {n}", ended=date(2025, 1, 1)) for n in range(30)]
WHERE = Asked("q", "now", "我现在住哪", "苏州", ("b",), ("a",), must=(("苏州",),), wrong=("南京",))
FILL = {
    "never": Asked("", "never", "车牌多少", "从没提过", absent=("车牌",)),
    "several": replace(WHERE, needs=("b", "c")),
}
QUESTIONS = [
    replace(FILL.get(kind, WHERE), id=f"{kind}{n}", kind=kind)
    for kind, many in KINDS.items()
    for n in range(many)
]
LIFE = Life(
    "x", date(2026, 12, 20), ("妈妈",), (BEFORE, AFTER, MOTHER, *OTHERS, *GONE), tuple(QUESTIONS)
)


def test_nothing_is_wrong():
    assert faults(LIFE) == []


@pytest.mark.parametrize(
    "was, now, says",
    [
        (AFTER, {"text": "在南京租房"}, "twice"),
        (AFTER, {"text": "长" * 61}, "longer"),
        (AFTER, {"said": date(2027, 1, 1)}, "after it is asked"),
        (BEFORE, {"by": "z"}, "`by`"),
        (BEFORE, {"ended": date(2024, 1, 1)}, "ended before"),
        (BEFORE, {"ended": None, "by": None}, "has ended"),
        (MOTHER, {"about": "爸爸"}, "among the people"),
    ],
)
def test_notes(was, now, says):
    notes = tuple(replace(was, **now) if note is was else note for note in LIFE.notes)
    assert any(says in fault for fault in faults(replace(LIFE, notes=notes)))


@pytest.mark.parametrize(
    "now, says",
    [
        ({"needs": ("a",), "near": ("b",)}, "what has ended"),
        ({"needs": ("z",)}, "not there"),
        ({"near": ()}, "`near`"),
        ({"ask": "是苏州吗"}, "gives itself away"),
        ({"must": (("杭州",),)}, "in its notes"),
        ({"wrong": ("北京",)}, "in no note"),
        ({"kind": "never", "needs": (), "must": (), "absent": ("苏州",)}, "is in the notes"),
        ({"kind": "hidden"}, "of each kind"),
    ],
)
def test_questions(now, says):
    questions = [replace(q, **now) if q.id == "now0" else q for q in LIFE.questions]
    assert any(says in fault for fault in faults(replace(LIFE, questions=tuple(questions))))


def test_what_a_question_needs_is_there_or_not(db):
    old = Old("nuts", date(2024, 1, 2), "在青石巷那家配的眼镜", about="妈妈")
    ask = Asked("q", "plain", "青石巷配眼镜那家叫什么", "", ("nuts",))
    both = replace(ask, id="r", needs=("nuts", "a"))
    never = replace(ask, id="s", kind="never", needs=())
    life = replace(LIFE, notes=(old, *LIFE.notes), questions=(ask, both, never))
    index = notes.Index
    with db.begin() as session:
        ways = {"newest": newest, "words": by(Index), "nothing": by(Nothing)}
        seen = {(way, q.id): there for way, q, there in look(session, life, ways, 300, 0)}
    assert seen == {
        ("newest", "q"): False,
        ("words", "q"): True,
        ("nothing", "q"): False,
        # What has ended is never shown.
        **{(way, "r"): False for way in ways},
    }
    assert notes.Index is index
