"""What is measured is kept, goes on where it stopped, and says rightly what went worse."""

import argparse
from random import Random

import pytest

from app.domains.memory.reader import NewNote, Outcome
from app.llm.model import Answer, ModelError
from evals import runs, spend
from evals.desk import Try, measure, options_of
from evals.notes import to_try
from evals.notes_cases import CASES

pytestmark = pytest.mark.anyio


class Model:
    """Says how often it was asked; may be away, or out of quota, at some calls."""

    def __init__(self, errors: dict[int, Exception] | None = None) -> None:
        self.asked, self.errors = 0, errors or {}

    async def stream(self, *_, **__) -> Answer:
        self.asked += 1
        if error := self.errors.get(self.asked):
            raise error
        return Answer(str(self.asked), usage={"opencode": {"list_cost": 0.01}})


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("AGENT_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("AGENT_LLM_API_KEY", "k")
    monkeypatch.setattr(spend, "REST", 0)


def options(folder, *more: str) -> argparse.Namespace:
    return options_of(["--save", str(folder), "--quiet", *more])


def tries(*ids: str, wrong=lambda text: [], asked: str = "") -> list[Try]:
    async def go(model):
        return (await model.stream([])).text

    whole = {"asked": asked, "dump": str, "load": str} if asked else {}
    return [Try(id, go, wrong, **whole) for id in ids]


async def test_it_goes_on_where_it_stopped(tmp_path, capsys):
    model = Model()
    await measure(tries("a", "b"), options=options(tmp_path, "--dollars", "0.03"), model=model)
    assert model.asked == 3 and "stopped: 0.03 dollars" in capsys.readouterr().out
    rows = await measure(tries("a", "b"), options=options(tmp_path), model=model)
    assert model.asked == 6 and {(r["id"], r["n"]) for r in rows} == {
        (id, n) for id in "ab" for n in range(3)
    }
    await measure(tries("a", "b"), options=options(tmp_path), model=model)
    assert model.asked == 6


async def test_a_model_that_is_away_is_no_wrong_answer(tmp_path, capsys):
    away = Model({1: ModelError("away", again=False)})
    rows = await measure(tries("a"), options=options(tmp_path, "--repeat", "2"), model=away)
    assert len(rows) == 1 and not rows[0]["faults"]
    assert "1 still to run" in capsys.readouterr().out
    odd = Model({1: ModelError("no JSON", again=False, its_own=True)})
    [_, rows] = [[], await measure(tries("c"), options=options(tmp_path / "2"), model=odd)]
    assert [bool(row["faults"]) for row in sorted(rows, key=lambda r: r["n"])].count(True) == 1


async def test_judged_anew_for_nothing_but_asked_anew_when_the_question_changed(tmp_path):
    model, once = Model(), ("--repeat", "1")
    await measure(tries("a", asked="q"), options=options(tmp_path, *once), model=model)
    stern = tries("a", wrong=lambda text: ["wrong: all"], asked="q")
    [row] = await measure(stern, options=options(tmp_path, *once), model=model)
    assert row["faults"] == ["wrong: all"] and model.asked == 1
    await measure(tries("a", asked="another"), options=options(tmp_path, *once), model=model)
    assert model.asked == 2


async def test_another_version_does_not_go_into_the_same(tmp_path, monkeypatch):
    await measure(tries("a"), options=options(tmp_path), model=Model())
    monkeypatch.setenv("AGENT_LLM_MODEL", "another")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit):
            await measure(tries("a"), options=options(tmp_path), model=Model())
    finally:
        get_settings.cache_clear()


async def test_the_unseen_are_only_counted(tmp_path, capsys):
    bad = [Try(t.id, t.go, lambda _: ["wrong: secret"], True) for t in tries("a")]
    await measure(bad, options=options_of(["--repeat", "2"]), model=Model())
    out = capsys.readouterr().out
    assert "2 of 2 with a fault" in out and "secret" not in out


async def test_a_note_is_the_same_after_it_was_stored():
    case = next(case for case in CASES if case.id == "some-day-other-city")
    what = to_try(case)
    came = Outcome(add=(NewNote(text="在考虑搬到成都", idea=True),), stays=("n1",))
    again = what.load(what.dump(came))
    assert again == came and what.faults(again) == what.faults(came) != []


async def test_it_stops_at_its_share_of_the_week():
    shares = iter([40.0, None, 50.0, None])

    async def used():
        return next(shares)

    purse = spend.Purse(week=50, used=used)
    await purse.check()
    await purse.check()  # Asked a moment ago.
    purse._next = 0
    await purse.check()  # Not told just now, but a moment ago.
    for _ in range(2):
        purse._next, purse._known = 0, -1000
        with pytest.raises(spend.Enough):
            await purse.check()
    assert spend.weekly("https://example.com/v1", "k") is None


def side(random: Random, rates: dict[str, float], unseen=False, kind="missing") -> runs.Runs:
    return {
        (id, n): {
            "id": id, "n": n, "unseen": unseen, "seconds": 1, "in": 1, "out": 1,
            "faults": [f"{kind}: x"] if random.random() < rate else [],
        }
        for id, rate in rates.items()
        for n in range(23)
    }  # fmt: skip


def test_what_did_not_change_is_seldom_blamed_and_what_did_is_found():
    random, same = Random(1), {f"q{n}": 0.2 if n < 20 else 0.02 for n in range(150)}
    blamed = [
        runs.report(side(random, same), side(random, same), [], ())[0] == 0 for _ in range(100)
    ]
    assert blamed.count(False) <= 11
    broken = same | {"q100": 0.9, "q101": 0.9}
    found = [
        runs.report(side(random, same), side(random, broken), [], ())[0] == 0 for _ in range(50)
    ]
    assert found.count(False) >= 44
    all_worse = {id: rate + 0.05 for id, rate in same.items()}
    found = [
        runs.report(side(random, same), side(random, all_worse), [], ())[0] == 0 for _ in range(50)
    ]
    assert found.count(False) >= 38


def test_what_got_better_does_not_hide_what_got_worse():
    random = Random(2)
    others, aims = {f"q{n}": 0.0 for n in range(20)}, {f"aim{n}": 1.0 for n in range(20)}
    old = side(random, others | aims)
    new = side(random, dict.fromkeys(others, 0.5) | dict.fromkeys(aims, 0.0), kind="lost")
    fine, told = runs.report(old, new, sorted(aims), ("lost",))
    assert fine == 1 and "整体变差了" in told and "对 0 → 200" in told and "要逐条看" in told
    new = side(random, dict.fromkeys(others, 0.0) | dict.fromkeys(aims, 0.4))
    fine, told = runs.report(old, new, sorted(aims), ())
    assert fine == 1 and "不到 85%" in told


def test_an_aim_that_got_worse_is_not_made_up_for_by_others():
    random, aims = Random(3), {f"aim{n}": 0.0 for n in range(10)}
    new = side(random, aims | {"aim3": 1.0})
    verdict, told = runs.report(side(random, aims), new, sorted(aims), ())
    assert verdict == 1 and "aim3：对 10 → 0 次" in told and "aim3 本来要改好" in told


def test_grave_faults_are_read_by_somebody_before_it_passes():
    random, rates = Random(4), {f"q{n}": 0.0 for n in range(20)}
    old, new = side(random, rates), side(random, rates)
    new["q1", 15]["faults"] = ["lost: x"]
    verdict, told = runs.report(old, new, [], ("lost",))
    assert verdict == 2 and "q1 lost 0 → 1" in told
    old["q1", 15]["faults"] = ["lost: x"]
    assert runs.report(old, new, [], ("lost",))[0] == 0


async def test_it_does_not_go_on_for_hours_when_the_provider_is_away(tmp_path, capsys):
    model = Model({n: ModelError("503", again=False) for n in range(1, 500)})
    many = tries(*(f"q{n}" for n in range(200)))
    await measure(many, options=options(tmp_path), at_once=4, model=model)
    assert model.asked < 15 and "the provider is away" in capsys.readouterr().out


async def test_two_at_once_or_two_of_the_same_name_are_refused(tmp_path):
    with pytest.raises(SystemExit, match="same id"):
        await measure(tries("a", "a"), options=options_of([]), model=Model())
    first = runs.Store(tmp_path, tries("a"), ("m",))
    with pytest.raises(SystemExit, match="running already"):
        runs.Store(tmp_path, tries("a"), ("m",))
    del first


def test_no_suite_has_two_questions_of_the_same_name():
    from evals import app_itself, money, outreach, plans, reminders, topics

    suites = [s.TRIES for s in (app_itself, money, outreach, plans, topics)]
    for suite in (*suites, [*reminders.SETTING, *reminders.RUNNING]):
        assert len({t.id for t in suite}) == len(suite)
