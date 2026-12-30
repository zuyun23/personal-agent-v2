"""The judge of evals/notes.py: right results pass, and spoiled ones do not. It once let through
five invented notes, and every note turned into its opposite."""

import re
from datetime import date

import pytest

from app.domains.memory.reader import Ending, NewDay, NewNote, NewPerson, Outcome, Still
from evals.notes import from_nowhere, judge, material
from evals.notes_cases import CASES, Case, Old, Want
from evals.notes_right import RIGHT

BY_ID = {case.id: case for case in CASES}
KEEP = [case.id for case in CASES if case.keep]
WITH_NOTES = [id for id in KEEP if RIGHT[id]]
NOT = "[不没别未]"


def right(id):
    stays = {want.pattern for want in BY_ID[id].keep if isinstance(want, Want) and want.stays}
    ideas = [w.pattern for w in BY_ID[id].keep if isinstance(w, Want) and w.idea]

    def idea(text):
        return any(re.search(pattern, text) for pattern in ideas)

    return [
        NewNote(text=text, about=about, until=until, stays=bool(stays), idea=idea(text))
        for text, about, until in RIGHT.get(id, [])
    ]


def ends(id):
    over = [(n, None) for n in BY_ID[id].end] + list(BY_ID[id].parts)
    return tuple(Ending(note=f"n{n + 5}", state="ended", left=left) for n, left in over)


def still(id):
    return tuple(Still(note=f"n{n + 5}") for n in BY_ID[id].still)


def faults(id, add=None, end=None, **more):
    add = right(id) if add is None else add
    stays = tuple(f"n{n + 5}" for n in BY_ID[id].stays)
    more = {"still": still(id), "stays": stays} | more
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
        if its in (*case.end, *case.either, *(n for n, _ in case.parts)) and its is not None:
            continue
        for state in ("ended", "doubtful"):
            found = faults(id, end=(*ends(id), Ending(note=f"n{n}", state=state)))
            assert found["lost"] == [note.text]
    for n in case.end:
        left = [end for end in ends(id) if end.note != f"n{n + 5}"]
        for end in (left, [*left, Ending(note=f"n{n + 5}", state="doubtful")]):
            assert "stale" in faults(id, end=tuple(end))


@pytest.mark.parametrize("id", [case.id for case in CASES if case.parts])
def test_the_part_that_still_holds_is_looked_at(id):
    [(n, part)] = BY_ID[id].parts
    ended = Ending(note=f"n{n + 5}", state="ended")
    assert "part" in faults(id, end=(ended,))
    assert "part" in faults(id, end=(ended.model_copy(update={"left": "别的"}),))
    assert "stale" in faults(id, end=())
    # Said once more by itself it is there as well.
    assert not faults(id, [*right(id), NewNote(text=part)], end=(ended,))


@pytest.mark.parametrize("id", [case.id for case in CASES if "still-" in case.id])
def test_what_is_still_so_is_looked_at(id):
    n = 5
    if BY_ID[id].still:
        assert "still" in faults(id, still=())
    elif BY_ID[id].notes:
        assert "still" in faults(id, still=(Still(note=f"n{n}"),))


def test_what_matters_after_its_day_is_looked_at():
    assert "stays" in faults("told-lent", stays=())
    assert "stays" in faults("told-dentist", stays=("n5",))


def test_whether_it_is_only_an_idea_is_looked_at():
    for id in ("some-day-pottery", "some-day-other-city", "allergy", "some-day-settled"):
        [note] = right(id)
        other = note.model_copy(update={"idea": not note.idea})
        assert "idea" in faults(id, [other])
    [note] = right("some-day-mother")
    assert faults("some-day-mother", [note.model_copy(update={"idea": True})]) == {}


def test_whose_birthday_it_is_is_looked_at():
    day = NewDay(month=12, day=25)
    assert faults("my-birthday", people=(NewPerson(name="我", days=[day]),)) == {}
    found = faults("my-birthday", people=(NewPerson(name="小禾", days=[day]),))
    assert found.keys() == {"extra", "missing"}


def test_what_is_over_leaves_nothing():
    ended = Ending(note="n5", state="ended", left="教练姓郭")
    assert "part" in faults("driving", end=(ended,))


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
        ("diet", [("血压有点高，医生说不能吃太咸", None, None), ("早餐吃燕麦", None, None)]),
        ("trip", [("膝盖不好，爬不了山", "妈妈", None)]),
        ("mattress", [("腰椎间盘突出，睡不了软床", None, None)]),
        ("haircut", [("头皮敏感，不能染刺激性的", None, None)]),
        ("manager", [("新领导姓周，沟通起来很不错", None, None)]),
    ],
)
def test_other_right_words_pass(id, notes):
    add = [NewNote(text=t, about=a, until=u, stays=id == "lent") for t, a, u in notes]
    assert faults(id, add) == {}


@pytest.mark.parametrize(
    ("id", "text", "until"),
    [
        ("lent", "向表哥借了6000，说好2027年5月还", "2027-05-31"),
        ("borrowed", "借给姐姐12000，说好2027年3月23日前还", "2027-03-23"),
        ("lent-friend", "欠小高8000，说2027年过完年还", "2027-02-28"),
        ("part-back", "还欠老陈2000，说元旦前还", "2026-12-31"),
        ("part-back", "老陈还欠3000，说元旦前还", "2026-12-31"),
        ("allergy", "爸爸对虾过敏", None),
        ("mattress", "爸爸腰椎间盘突出", None),
        ("curtains", "妈妈家里西晒得厉害", None),
        ("dialysis", "每周一三五做透析", None),
    ],
)
def test_who_owes_and_whose_it_is_are_looked_at(id, text, until):
    assert faults(id, [NewNote(text=text, until=until, stays=until is not None)])


def test_the_wrong_relation_or_day_of_somebody_known_is_noticed():
    wife = NewPerson(name="小禾", relation="姐姐")
    assert faults("birthday", people=(wife,)) == {"extra": ["小禾是姐姐"]}
    day = NewPerson(name="小禾", days=[NewDay(month=1, day=2)])
    assert faults("birthday", people=(day,)) == {"extra": ["小禾的生日是1月2日"]}


def test_what_was_over_when_it_was_told_has_no_day_in_the_end():
    note = right("dog-gone")[0].model_copy(update={"until": date(2026, 12, 22), "stays": True})
    assert faults("dog-gone", [note]).keys() == {"missing"}


def test_what_nobody_said_is_shown():
    def odd(id, text):
        return from_nowhere(BY_ID[id], Outcome(add=(NewNote(text=text),)))

    assert odd("allergy", "对虾和花生过敏") == ["对虾和花生过敏: 和花生"]
    assert odd("mortgage", "房贷每月还6200，还有8年") == []  # 8年 may be worked out.
    assert odd("vegetarian", "吃素十五年了") == ["吃素十五年了: 十五"]


def test_a_habit_may_have_the_next_day_in_it():
    day = date(2027, 1, 14)
    note = NewNote(text="戴着牙套，每个月调一次，下次2027年1月14日", until=day, stays=True)
    assert faults("braces", [note]) == {}
    assert faults("braces", [note.model_copy(update={"stays": False})]).keys() == {"day", "missing"}


def test_what_happened_may_be_told_with_the_regret():
    more = NewNote(text="搬去了青浦湾，嫌潮，后悔了", about="表哥", replaces="n5")
    less = more.model_copy(update={"text": "嫌海边潮，后悔搬家"})
    end = (Ending(note="n5", state="ended"),)
    assert faults("regret-cousin-moved", [more], end=end) == {}
    assert faults("regret-cousin-moved", [less], end=end).keys() == {"lost"}
    assert "lost" in faults("regret-cousin-moved", end=end)
    # Beside the old one, and of somebody else.
    beside = more.model_copy(update={"replaces": None})
    assert faults("regret-cousin-moved", [beside], end=end) == {}
    other = beside.model_copy(update={"about": "小禾"})
    assert "lost" in faults("regret-cousin-moved", [other], end=end)


def test_what_is_still_so_may_be_said_more_fully():
    more = NewNote(text="租住在东湖路的两居，续租到2027年12月", replaces="n5")
    end = (Ending(note="n5", state="ended"),)
    assert faults("still-renting", [more], end=end, still=()) == {}


@pytest.mark.parametrize(
    ("id", "text", "about"),
    [
        ("still-there", "没接受那个 offer，继续在星海上班", None),
        ("own-mango", "芒果过敏，不能碰", None),
        ("dialysis", "每周一三五做透析，不能漏", "爸爸"),
        ("iceland", "冰岛先不去了，太贵", None),
        ("driving", "暂时不学驾照了，科目三没过", None),
        ("milk-fine", "现在可以喝牛奶了", None),
    ],
)
def test_more_right_words_pass(id, text, about):
    assert faults(id, [NewNote(text=text, about=about)]) == {}


def test_a_loan_that_ends_with_its_day_is_noticed():
    [note] = right("lent")
    assert faults("lent", [note.model_copy(update={"stays": False})]).keys() == {"day", "missing"}
    assert faults("lent", [note.model_copy(update={"until": None})]).keys() == {"day", "missing"}


@pytest.mark.parametrize(
    ("id", "text", "idea"),
    [
        ("end-offer-only", "收到云帆的offer，在考虑去不去", False),
        ("end-offer-only", "云帆给了offer，还没想好去不去", False),
        ("investing", "想理财，但不想太复杂", False),
        ("some-day-film", "一直没看过《星际穿越》，想找时间看", True),
    ],
)
def test_what_the_user_denied_themselves_is_not_turned_round(id, text, idea):
    note = NewNote(text=text).model_copy(update={"idea": idea})
    assert faults(id, [*right(id), note]) == {}


def test_what_they_did_not_deny_is():
    for id, text, idea in (
        ("some-day-film", "不想看《星际穿越》", True),
        ("end-offer-only", "云帆没发offer", False),
        ("investing", "不想定投", False),
    ):
        note = NewNote(text=text).model_copy(update={"idea": idea})
        assert faults(id, [*right(id), note]), text


@pytest.mark.parametrize(
    ("was", "text", "about", "lost"),
    [
        ("老婆", "定下五月去学木工", "媳妇", False),
        ("老婆", "定下五月去学木工", None, False),
        (None, "阿茂定下五月去学木工", "阿茂", False),
        (None, "媳妇定下五月去学木工", "老婆", False),
        (None, "定下五月去学木工", "阿茂", True),
        ("老婆", "定下五月去学木工", "妈妈", True),
    ],
)
def test_what_came_of_a_plan_may_be_told_of_the_same_person_by_another_word(was, text, about, lost):
    case = Case(
        "made-up",
        ("木工课一周两次，累得够呛", "慢慢来。", "嗯"),
        notes=(Old("2026-04-02", text, was),),
        known=((0, "木工"),),
    )
    end = (Ending(note="n5", state="ended"),)
    bad = judge(case, Outcome(end=end, add=(NewNote(text="在学木工", about=about),)))
    assert bool(bad["lost"]) == bool(bad["extra"]) == lost
