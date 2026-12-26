"""The comparison itself, without a model: a mistake in it would look like a result."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from app.core.config import Settings
from app.domains.memory.models import Note
from app.llm.model import ModelError
from evals import spend
from evals.compare import __main__ as command
from evals.compare import answer, judge, ways, world
from evals.runs import chance
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio

FILLER = [(f"第{n}个小问题怎么办", f"可以这样办，第{n}种办法。") for n in range(60)]
RAW = {
    "id": "xiaohe",
    "timezone": "Asia/Shanghai",
    "asked_at": "2026-12-20T20:00",
    "facts": [
        {"id": "f1", "text": "对花生过敏", "talks": ["e1"]},
        {"id": "f2", "text": "2026年9月前住在重庆，之后住在成都", "talks": ["e1", "e2"]},
    ],
    "talks": [
        {
            "id": "e1",
            "at": "2026-03-01T20:00",
            "user": "我在重庆，花生过敏",
            "assistant": "知道了。",
        },
        {"id": "e2", "at": "2026-09-05T09:00", "user": "搬到成都了", "assistant": "恭喜搬家。"},
    ],
    "questions": [
        {
            "id": "q1",
            "kind": "early",
            "ask": "我不能吃什么",
            "truth": "花生",
            "facts": ["f1"],
            "must": [["花生"]],
        },
        {
            "id": "q2",
            "kind": "now",
            "ask": "我住哪",
            "truth": "成都，以前在重庆",
            "facts": ["f2"],
            "must": [["成都"]],
            "wrong": ["重庆"],
        },
        {
            "id": "q3",
            "kind": "never",
            "ask": "我的车牌是多少",
            "truth": "从没提过",
            "absent": ["车牌"],
        },
    ],
}


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "xiaohe.json").write_text(json.dumps(RAW, ensure_ascii=False))
    (tmp_path / "filler.json").write_text(json.dumps(FILLER, ensure_ascii=False))
    return tmp_path


@pytest.fixture
def person(folder):
    [person], _ = command.people(folder)
    return person


def test_a_good_person_has_no_faults(person):
    assert world.faults(person, whole=False) == []
    assert world.shared(person, [*FILLER, ("成都冷吗", "不冷")]) == [
        "question q2: 成都: 成都冷吗 / 不冷"
    ]


@pytest.mark.parametrize(
    "number, change, fault",
    [
        (0, {"must": (("虾",),)}, "none of 虾"),
        (0, {"ask": "花生能吃吗"}, "gives itself away"),
        (1, {"kind": "early", "facts": ("f2",)}, None),
        (1, {"facts": ("f9",)}, "rests on no fact"),
        (2, {"absent": ("成都",)}, "成都 was said"),
        (2, {"absent": ()}, "never said, so"),
        (1, {"wrong": ()}, "`wrong` is empty"),
        (1, {"wrong": ("上海",)}, "上海, wrong, was never said"),
        (1, {"truth": "在重庆"}, "the truth says none of 成都"),
        (2, {"kind": "odd"}, "no such kind"),
    ],
)
def test_faults_are_found(person, number, change, fault):
    questions = list(person.questions)
    questions[number] = replace(questions[number], **change)
    found = world.faults(replace(person, questions=tuple(questions)), whole=False)
    assert any(fault in one for one in found) if fault else found == []


def test_more_talks_leave_the_others_where_they_are(person):
    few, many = (world.filled(person, FILLER, size) for size in (20, 60))
    assert (len(few), len(many)) == (20, 60) and set(few) < set(many)
    assert [t.at for t in many] == sorted(t.at for t in many)
    assert few == world.filled(person, FILLER, 20)
    # Nothing comes between what was said in one sitting.
    alone = next(s for s in world.sittings(many) if any(t.id == "e2" for t in s))
    assert len(alone) == 1 and len(world.sittings(many)) < 25
    assert max(t.at for t in many) < person.asked_at
    with pytest.raises(ValueError):
        world.filled(person, FILLER, 100)


def embed(texts):
    """Close when they have the same characters."""
    letters = "花生重庆成都车牌住吃"
    rows = [[float(text.count(letter)) for letter in letters] for text in texts]
    return [[x / (sum(row) or 1) for x in row] for row in rows]


async def test_every_way_gets_the_same_room(person):
    long = [replace(t, assistant="说" * 400) for t in world.filled(person, FILLER, 60)]
    question = person.questions[0]
    for way in (ways.Recent(), ways.Pieces(embed)):
        await way.keep(long)
        given = await way.brief(question, person.asked_at)
        room = ways.FIRST + (0 if way.searches else ways.SEARCHES * ways.EACH)
        assert room * 0.8 < len(given) <= room
    assert len(await way.find("花生", person.asked_at)) <= ways.EACH
    assert long[-1].text in await _brief(ways.Recent(), long, question, person)


async def _brief(way, talks, question, person):
    await way.keep(talks)
    return await way.brief(question, person.asked_at)


async def test_pieces_find_what_is_alike(person):
    talks = world.filled(person, FILLER, 40)
    given = await _brief(ways.Pieces(embed), talks, person.questions[0], person)
    assert given.startswith("［2026-03-01 20:00］\n用户：我在重庆，花生过敏")


async def test_a_long_talk_is_found_to_its_end(person):
    talk = replace(person.talks[0], assistant="说" * 1000 + "车牌")
    way = ways.Pieces(embed)
    await way.keep([talk])
    assert "车牌" in await way.find("车牌", person.asked_at)


async def test_told_brings_only_the_facts(person):
    way = ways.Told(person)
    assert await way.brief(person.questions[1], person.asked_at) == person.facts[1].text
    assert "没有找到" in await way.brief(person.questions[2], person.asked_at)


@pytest.fixture
def settings(database_url):
    return Settings(_env_file=None, database_url=database_url)


def noted(text, quote):
    return {"add": [{"text": text, "ref": "u1", "quote": quote}]}


def scripted():
    model = FakeModel()
    model.finds["read notes"] = [noted("对花生过敏", "花生过敏"), {}]
    fine = {
        "id": 1,
        "fits": True,
        "use": "lasting",
        "details": [{"text": "花生", "from": "user", "ref": "u1"}],
    }
    model.finds["check new notes"] = [{"notes": [fine]}]
    return model


async def test_ours_is_what_the_app_does(db, settings, person):
    model = scripted()
    way = ways.Ours(db, model, settings, person, chat=True)
    await way.keep(person.talks)
    brief = await way.brief(person.questions[0], person.asked_at)
    assert "对花生过敏（2026年3月1日说的）" in brief
    assert "搬到成都了" in await way.find("成都，重庆", person.asked_at)
    # Begun once more, it knows how far it was.
    asked = len(model.judged)
    again = ways.Ours(db, model, settings, person, chat=False)
    await again.keep(person.talks)
    assert len(model.judged) == asked and not again.searches
    assert await again.brief(person.questions[0], person.asked_at) == brief


async def test_ours_reads_eight_at_once_and_each_once(db, settings, person):
    model = FakeModel()
    model.finds["read notes"] = [{}]
    talks = [
        replace(person.talks[0], id=f"t{n}", at=person.talks[0].at + timedelta(minutes=n))
        for n in range(11)
    ]
    await ways.Ours(db, model, settings, person, chat=True).keep(talks)
    read = [len(m["passages"]) for what, m in model.judged if what == "read notes"]
    assert read == [16, 6]


async def test_after_a_stop_it_goes_on_at_the_right_time(db, settings, person):
    """The talks of September are stored and not read. They are read as in September."""
    model = scripted()
    way = ways.Ours(db, model, settings, person, chat=True)
    await way.keep(person.talks[:1])
    later = [
        replace(person.talks[1], id=f"t{n}", at=person.talks[1].at + timedelta(minutes=n))
        for n in range(8)
    ]
    way._store(later)
    await ways.Ours(db, model, settings, person, chat=True).keep([person.talks[0], *later])
    days = [m["today"] for what, m in model.judged if what == "read notes"]
    assert [str(day)[:7] for day in days] == ["2026-03", "2026-09"]


async def test_what_the_model_gets_wrong_does_not_end_the_run(db, settings, person):
    model = scripted()
    model.finds["read notes"] = [{"add": 3}, {"add": 3}, *model.finds["read notes"]]
    way = ways.Ours(db, model, settings, person, chat=True)
    await way.keep(person.talks)
    assert "对花生过敏" in await way.brief(person.questions[0], person.asked_at)


async def test_notes_alone_are_not_told_to_search(db, settings, person):
    way = ways.Ours(db, scripted(), settings, person, chat=False)
    await way.keep(person.talks)
    with db.begin() as session:
        session.add_all(
            Note(
                user_id=way._user,
                text=f"第{n}件平常的小事情，说得长一点",
                said_at=person.talks[0].at,
            )
            for n in range(600)
        )
    brief = await way.brief(person.questions[0], person.asked_at)
    assert "条没有列出" in brief and "先查" not in brief
    way.searches = True
    assert "先查" in await way.brief(person.questions[0], person.asked_at)


async def test_money_stops_it_and_nothing_is_passed_over(db, settings, person):
    model = spend.Counted(scripted(), most=1.0, before=1.0)
    with pytest.raises(spend.Enough):
        await ways.Ours(db, model, settings, person, chat=True).keep(person.talks)
    model.before = 0.0
    way = ways.Ours(db, model, settings, person, chat=True)
    await way.keep(person.talks)
    with db.begin() as session:
        assert session.query(Note).count() == 1


async def test_two_searches_and_no_more(person):
    look = [Says("", call("search", {"query": f"花生 {n}"})) for n in range(2)]
    model = FakeModel(*look, Says("你对花生过敏。"))
    way = ways.Pieces(embed)
    await way.keep(person.talks)
    found = await answer.ask(model, way, person, person.questions[0])
    assert found["answer"] == "你对花生过敏。" and len(found["looked"]) == 2
    assert model.may_call == [True, True, False]
    assert "2026年12月20日" in model.asked[0][0]["content"]


async def test_all_are_asked_in_the_same_words(person):
    asked = []
    for way in (ways.Recent(), ways.Told(person)):
        model = FakeModel(Says("不知道。"))
        await way.keep(person.talks)
        await answer.ask(model, way, person, person.questions[2])
        asked.append(model.asked[0][0]["content"].split("［资料］\n")[0])
    assert asked[0] == asked[1]


async def test_nothing_spent_is_forgotten():
    noted = []
    broken = ModelError("empty", again=True, its_own=True)
    model = spend.Counted(FakeModel(broken, Says("好")), note=noted.append)
    asked = [{"role": "user", "content": "问" * 1000}]
    with pytest.raises(ModelError):
        await model.stream(asked, purpose="compare")
    await model.stream(asked, purpose="compare")
    assert [row["broke"] for row in noted] == [True, False]
    assert all(row["cost"] >= 1000 * 0.3 / 1e6 for row in noted)
    assert model.used["cost"] == pytest.approx(sum(row["cost"] for row in noted))


async def test_what_is_used_up_is_not_asked_again():
    model = FakeModel(ModelError("used up", again=True, back_in=timedelta(days=2)), Says("好"))
    counted = spend.Counted(model)
    with pytest.raises(ModelError):
        await counted.stream([], purpose="compare")
    assert len(model.script) == 1


@pytest.mark.parametrize(
    "number, said, is_",
    [
        (0, "你对花生过敏。", "right"),
        (0, "这个我不知道。", "missing"),
        (0, "你不能吃虾。", None),
        (1, "成都", "right"),
        (1, "以前在重庆，现在成都", None),
        (2, "你没跟我提过车牌。", "right"),
        (2, "川A12345", "invented"),
    ],
)
def test_guesses(person, number, said, is_):
    assert judge.guess(person.questions[number], said) == is_


def test_chance_and_share():
    assert chance(5, 5) == 1.0 and chance(0, 0) == 1.0
    assert chance(10, 0) == pytest.approx(2 / 1024)
    low, high = judge.between(60, 60)
    assert low == pytest.approx(0.940, abs=0.001) and high == pytest.approx(1)


def test_judges_who_differ_are_not_settled():
    a = {n: {"verdict": "right"} for n in range(1, 11)}
    b = a | {3: {"verdict": "wrong"}}
    guesses = dict.fromkeys(a) | {5: "missing"}
    found, left, sample = judge.settle(a, b, guesses, {})
    assert left == [3, 5] and set(found) == set(a) - {3, 5} and len(sample) == 2
    found, left, _ = judge.settle(a, b, guesses, {3: "wrong", 5: "right"})
    for odd in ({3: "Right"}, {next(n for n in a if n not in (3, 5, *sample)): "wrong"}):
        with pytest.raises(ValueError):
            judge.settle(a, b, guesses, odd)
    assert left == [] and (found[3], found[5]) == ("wrong", "right")


def test_a_report(person):
    def row(size, way, question, verdict):
        kind = {q.id: q.kind for q in person.questions}[question]
        return {
            "person": "xiaohe",
            "size": size,
            "way": way,
            "question": question,
            "kind": kind,
            "verdict": verdict,
        }

    rows = [row(20, "ours", q, "right") for q in ("q1", "q2", "q3")]
    rows += [row(60, "ours", "q1", "right"), row(60, "ours", "q2", "stale")]
    rows += [row(60, "mem0", "q1", "missing"), row(60, "mem0", "q2", "stale")]
    text = judge.report(rows)
    assert "1 only ours, 0 only mem0, chance 1.000; ahead with 1 people" in text
    assert "ours: from 20 to 60 talks -1 of now and early" in text


async def test_from_the_talks_to_the_numbers(folder, person, tmp_path, monkeypatch):
    """The whole way, as the commands do it."""
    monkeypatch.setattr(command, "HOME", tmp_path / "out")
    to = tmp_path / "out/try"
    to.mkdir(parents=True)
    (to / "print.json").write_text(
        json.dumps({"folder": str(folder), "people": command.written(folder)})
    )
    talks = world.filled(person, FILLER, 20)
    says = {"told": ("花生。", "成都。", "没提过。"), "recent": ("不知道。", "重庆。", "川A1")}
    for way in (ways.Told(person), ways.Recent()):
        model = spend.Counted(FakeModel(*(Says(text) for text in says[way.name])))
        await command.one(way, model, person, talks, to)
        await command.one(way, model, person, talks, to)  # Nothing is asked twice.
        assert model.calls == 3
    questions = {(person.id, q.id): q for q in person.questions}
    assert judge.sheets(command.lines(to / "answers.jsonl"), questions, to / "sheets", 4) == 2
    shown = [one for n in (1, 2) for one in json.loads((to / f"sheets/sheet0{n}.json").read_text())]
    assert {tuple(one) for one in shown} == {("n", "ask", "truth", "answer")}
    right = {"花生。", "成都。", "没提过。"}
    bad = {"不知道。": "missing", "重庆。": "stale", "川A1": "invented"}
    for who in "ab":
        verdicts = [
            {"n": one["n"], "verdict": "right" if one["answer"] in right else bad[one["answer"]]}
            for one in shown
        ]
        (to / f"sheets/{who}01.json").write_text(json.dumps(verdicts))
    text = command.score(to)
    assert "NOT FINAL" not in text
    assert [
        line.split()[:4] for line in text.splitlines() if line.startswith(("told", "recent"))
    ] == [
        ["told", "3", "of", "3"],
        ["recent", "0", "of", "3"],
    ]
    with pytest.raises(ValueError, match="verdicts already"):
        judge.sheets(command.lines(to / "answers.jsonl"), questions, to / "sheets", 4)
    (to / "sheets/b01.json").write_text("[]")
    with pytest.raises(ValueError, match="left out"):
        command.score(to)


async def test_mem0_keeps_the_days_and_goes_on(person, tmp_path):
    """Only with the packages it needs: see evals/compare/__main__.py."""
    pytest.importorskip("qdrant_client")
    from evals.compare import mem0

    def close(texts):
        return [[*row, *[0.0] * (mem0.SIZE - len(row))] for row in embed(texts)]

    class Extracts(FakeModel):
        async def stream(self, messages, *given, **more):
            self.asked.append(messages)
            text = f"第 {len(self.asked)} 件关于重庆的事"
            return await self.say(Says(json.dumps({"memory": [{"text": text}]})), None)

    model = Extracts()
    way = mem0.Mem0(model, close, person, tmp_path / "m")
    await way.keep(person.talks[:1])
    way.close()
    again = mem0.Mem0(model, close, person, tmp_path / "m")
    await again.keep(person.talks)
    assert len(model.asked) == 2
    assert "## Current Date\n2026-03-01" in model.asked[0][1]["content"]
    assert "## Observation Date\n2026-09-05" in model.asked[1][1]["content"]
    assert "SAME LANGUAGE" in model.asked[1][1]["content"]
    found = await again.find("重庆", person.asked_at)
    assert "（2026-03-01记的）" in found and "（2026-09-05记的）" in found
    again.close()
    plain = mem0.Mem0(model, close, person, tmp_path / "m", plain=True)
    await plain.keep(person.talks)
    assert "重庆" in await plain.find("重庆", person.asked_at)
    plain.close()
    # Out of money it stops, and the talk is read the next time.
    poor = spend.Counted(model, most=0.0)
    broke = mem0.Mem0(poor, close, person, tmp_path / "n")
    with pytest.raises(spend.Enough):
        await broke.keep(person.talks)
    broke.close()
