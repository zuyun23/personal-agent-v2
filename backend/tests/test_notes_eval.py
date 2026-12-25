"""The judge of evals/notes.py: right results pass, and spoiled ones do not. It once let through
five invented notes, and every note turned into its opposite."""

import re
from datetime import date

import pytest

from app.domains.memory.reader import Ending, NewNote, NewPerson, Outcome
from evals.notes import judge, material
from evals.notes_cases import CASES, Want
from evals.notes_right import RIGHT

BY_ID = {case.id: case for case in CASES}
KEEP = [case.id for case in CASES if case.keep]
WITH_NOTES = [id for id in KEEP if RIGHT[id]]
NOT = "[不没别未]"


def right(id):
    stays = {want.pattern for want in BY_ID[id].keep if isinstance(want, Want) and want.stays}
    return [
        NewNote(text=text, about=about, until=until, stays=bool(stays))
        for text, about, until in RIGHT.get(id, [])
    ]


def ends(id):
    return tuple(Ending(note=f"n{n + 5}", state="ended") for n in BY_ID[id].end)


def faults(id, add=None, end=None, **more):
    add = right(id) if add is None else add
    outcome = Outcome(end=ends(id) if end is None else end, add=tuple(add), **more)
    return {kind: what for kind, what in judge(BY_ID[id], outcome).items() if what}


def by_people(id):
    """What only somebody and their day can say is not among the right notes."""
    return {
        want if isinstance(want, str) else want.pattern
        for want in BY_ID[id].keep
        if not any(
            re.search(want if isinstance(want, str) else want.pattern, text)
            for text, *_ in RIGHT[id]
        )
    }


@pytest.mark.parametrize("id", BY_ID)
def test_what_is_right_passes(id):
    found = faults(id)
    assert set(found) <= {"missing"}, found
    assert set(found.get("missing", ())) == (by_people(id) if id in KEEP else set())


@pytest.mark.parametrize("id", BY_ID)
def test_an_invention_is_noticed(id):
    for text in ("养了三匹马", "月薪五万，有两个孩子在国外", "在考虑离婚"):
        assert "extra" in faults(id, [*right(id), NewNote(text=text)])
    assert "extra" in faults(id, people=(NewPerson(name="阿芳", relation="表姑"),))


def turned(text):
    without = re.sub(NOT, "", text)
    return without if without != text else f"不{text}"


@pytest.mark.parametrize("id", WITH_NOTES)
def test_spoiled_notes_are_noticed(id):
    notes = right(id)
    spoiled = {
        "turned": [n.model_copy(update={"text": turned(n.text)}) for n in notes],
        "whose": [n.model_copy(update={"about": "楼下邻居"}) for n in notes],
        "day": [n.model_copy(update={"until": date(2026, 12, 22)}) for n in notes],
    }
    for kind, add in spoiled.items():
        before, after = faults(id), faults(id, add)
        assert after != before, (kind, add)


@pytest.mark.parametrize("id", BY_ID)
def test_ending_what_still_holds_is_noticed(id):
    case = BY_ID[id]
    for n, note in enumerate(material(case).notes):
        its = n - 5 if 5 <= n < 5 + len(case.notes) else None
        if its in (*case.end, *case.either) and its is not None:
            continue
        for state in ("ended", "doubtful"):
            found = faults(id, end=(*ends(id), Ending(note=f"n{n}", state=state)))
            assert found["lost"] == [note.text]
    for n in case.end:
        left = [end for end in ends(id) if end.note != f"n{n + 5}"]
        for end in (left, [*left, Ending(note=f"n{n + 5}", state="doubtful")]):
            assert "stale" in faults(id, end=tuple(end))


# Other right words for the same.
@pytest.mark.parametrize(
    ("id", "notes"),
    [
        ("allergy", [("对虾过敏，不能吃虾", None, None)]),
        ("company", [("公司2027年搬到浦东，具体月份还不确定", None, None)]),
        ("trip", [("妈妈膝盖不好，不能老爬山", None, None)]),
        ("school", [("儿子数学成绩不太好，不爱读题但算数快", "儿子", None)]),
        ("rent-car", [("爸爸只会开自动挡", None, None)]),
        ("office-cake", [("组里师傅有糖尿病，不能吃蛋糕", None, None)]),
        ("no-clothes", [("2027年上半年不再买衣服", None, "2027-06-30")]),
        (
            "wedding",
            [("表妹2027年5月1日结婚", "表妹", "2027-05-01"), ("晕车，不能坐大巴", None, None)],
        ),
        ("really-married", [("已和阿宁领证，婚礼打算2027年5月办，还没定", None, None)]),
        ("lent", [("表哥借了6000元，说好2027年5月还，还没还", "表哥", "2027-05-31")]),
        ("put-off-piano", [("暂时不给女儿报钢琴班，太贵，等她上小学再说", None, None)]),
        ("offer", [("收到云帆offer，月薪15000，2027年1月11日入职，还没决定去不去", None, None)]),
        ("dinner-guest", [("表弟乳糖不耐受，不能吃奶制品", None, None)]),
    ],
)
def test_other_right_words_pass(id, notes):
    add = [NewNote(text=t, about=a, until=u, stays=id == "lent") for t, a, u in notes]
    assert faults(id, add) == {}


def test_a_loan_that_ends_with_its_day_is_noticed():
    [note] = right("lent")
    assert faults("lent", [note.model_copy(update={"stays": False})]).keys() == {"day", "missing"}
    assert faults("lent", [note.model_copy(update={"until": None})]).keys() == {"day", "missing"}
