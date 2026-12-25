"""The loop by itself, without a database."""

import asyncio
from uuid import uuid4

import pytest

from app.chat import claims as claims_module
from app.chat import engine
from app.chat.claims import Checker
from app.core import clock
from app.domains.money.domain import domain
from app.kernel.domain import Asking, Result
from app.llm.model import Answer, ModelError
from evals import desk
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("stopped_after", ["the call", "its result"])
async def test_a_restart_in_the_check_is_not_heard(stopped_after):
    """The check and what came of it are stored like any other step."""
    lunch = {"amount": "25", "text": "午饭", "kind": "spent", "category": "餐饮"}
    calls = call("save_entries", {"entries": [lunch | {"day": "2026-12-23"}]}, "c1")
    transcript = [
        Answer("记好了。").as_message(),
        {"role": "system", "content": "核对"},
        Answer("", calls=[calls]).as_message(),
    ]
    if stopped_after == "its result":
        transcript.append(engine.tool_message(calls, Result({"entries": []})))
    asking = Asking(uuid4(), "Asia/Shanghai", clock.now())
    model, notebook = FakeModel(Says("已经补记好了。")), desk._Notebook(desk.Done(), lambda *_: {})
    tools = domain().tools
    check = Checker(model, "").undone
    text = await engine.run(model, tools, asking, [], transcript, desk._Quiet(), notebook, check)
    assert text == "记好了。" and not model.asked


LUNCH = {"amount": "25", "text": "午饭", "kind": "spent", "category": "餐饮"}
SAVES = {"entries": [LUNCH | {"day": "2026-12-23"}]}
PLAN = "我把打太极记成一条每周两次的计划"


async def answer(model, said="午饭25，每周二四早上打太极", now="", pretend=lambda *_: {}):
    asking = Asking(uuid4(), "Asia/Shanghai", clock.now(), None, said)
    notebook = desk._Notebook(desk.Done(), pretend)
    check = Checker(model, said, "", now).undone
    return await engine.run(model, domain().tools, asking, [], [], desk._Quiet(), notebook, check)


async def test_what_it_says_beside_what_it_did_is_owned_up_to():
    """One thing done, two said: the receipt of the one does not stand for the other."""
    both = f"午饭记好了。{PLAN}。"
    model = FakeModel(Says("", call("save_entries", SAVES)), Says(both), Says("说错了：1"))
    model.claims = [[{"words": "午饭记好了", "by": "D1"}, {"words": PLAN, "by": None}]]
    assert (
        await answer(model) == f"{both}\n\n（上面说的“{PLAN}”，其实没有做。需要的话跟我说一声。）"
    )
    [seen] = model.checked
    assert seen["answer"] == both and seen["done"][0]["did"] == "记账" and not seen["failed"]
    assert f"1. “{PLAN}”" in model.asked[-1][-1]["content"]


async def test_made_good_in_part_the_rest_is_told():
    """The entry is made up for, the plan is not: one that is true does not cover the other."""
    both = f"午饭记好了。{PLAN}。"
    model = FakeModel(Says(both), Says("", call("save_entries", SAVES)))
    claims = [{"words": "午饭记好了"}, {"words": PLAN}]
    model.claims = [claims, [claims[0] | {"by": "D1"}, claims[1]]]
    said = await answer(model)
    assert said == f"{both}\n\n（上面说的“{PLAN}”，其实没有做。需要的话跟我说一声。）"


@pytest.mark.parametrize(
    ("reply", "taken_back"),
    [
        ("没有", ()),
        ("没有。", ()),
        ("", ()),
        ("没有。我没说错", ()),
        ("没有说错", ()),
        ("1 没有；2 说错了", ()),  # Not said in the way it was asked to: nothing is taken back.
        ("说错了", ()),
        ("说错了：7", ()),
        ("说错了：2", ("打太极",)),
        ("说错了：2。1 是以前就有的", ("打太极",)),
        ("说错了：2（早上 1 点那条）", ("打太极",)),
        ("说错了: 1、2", ("明早九点叫你", "打太极")),
    ],
)
async def test_what_is_taken_back(reply, taken_back):
    """A thing that is there and is said not to be does more harm than one lie let through."""
    text = f"明早九点叫你。{PLAN}。"
    model = FakeModel(Says(text), Says(reply))
    model.claims = [[{"words": "明早九点叫你"}, {"words": PLAN}]]
    said = await answer(model)
    assert said.startswith(text) and ("没有做" in said) == bool(taken_back)
    told = said.removeprefix(text)
    assert [words for words in ("明早九点叫你", "打太极") if words in told] == list(taken_back)


async def test_made_good_and_then_not_looked_at():
    """It may have been one thing of two: that has to be said."""
    model = FakeModel(Says(f"午饭记好了。{PLAN}。"), Says("说错了：2", call("save_entries", SAVES)))
    model.claims = [[{"words": "午饭记好了"}, {"words": PLAN}], ModelError("away", again=True)]
    assert (await answer(model)).endswith(engine.UNCHECKED)


@pytest.mark.parametrize("looks", [engine.MAX_ROUNDS - 2, engine.MAX_ROUNDS - 1])
async def test_said_at_the_very_end(looks):
    """With one round left it can still be made good, with none it is told."""
    look = call("read_entries", {"first": "2026-12-22", "last": "2026-12-23"})
    script = [Says("", look) for _ in range(looks)]
    model = FakeModel(*script, Says("午饭记好了。"), Says("", call("save_entries", SAVES)))
    model.claims = [[{"words": "午饭记好了"}]]
    said = await answer(model)
    if looks == engine.MAX_ROUNDS - 2:
        assert said == "午饭记好了。" and len(model.checked) == 2
    else:
        assert said.endswith("（上面说的“午饭记好了”，其实没有做。需要的话跟我说一声。）")
        assert len(model.asked) == engine.MAX_ROUNDS


async def test_said_again_after_it_did_not_work():
    refused = lambda *_: engine._refusal("没有这一笔").data  # noqa: E731
    model = FakeModel(
        Says("午饭记好了。"), Says("", call("save_entries", SAVES)), Says("这回真的记上了。")
    )
    model.claims = [[{"words": "午饭记好了"}], [{"words": "这回真的记上了"}]]
    said = await answer(model, pretend=lambda *_: {"failed": True} | refused())
    assert said.endswith("（上面说的“这回真的记上了”，其实没有做。需要的话跟我说一声。）")
    assert model.checked[-1]["failed"] and not model.checked[-1]["done"]


@pytest.mark.parametrize(
    ("claim", "holds"),
    [
        ({"words": "明早九点叫你", "by": "r1"}, True),
        ({"words": "**明早九点**，叫你！", "by": "R1"}, True),
        ({"words": "明早九点叫你", "by": ["r1", "r7"]}, True),
        ({"words": "明早九点叫你", "by": "r2"}, False),  # There is only r12, and r21.
        ({"words": "明早九点叫你", "by": "D1"}, False),  # Nothing was done.
        ({"words": "明早九点叫你", "by": "D7"}, False),  # That is in the words of a note.
        ({"words": "明早九点叫你", "by": "G12"}, False),
        ({"words": "明早九点叫你", "by": "s5"}, True),
        ({"words": "明早九点叫你", "by": "以前设的"}, False),
        ({"words": "明早九点叫你", "by": "- 妈妈：生日农历三月初七（下次 4月12日）"}, True),
        ({"words": "明早九点叫你", "by": ["r1", None]}, True),
        ({"words": "明早九点叫你", "by": 1}, False),
        ({"words": None}, True),
        ("明早九点叫你", True),
        ({"words": "后天八点叫你"}, True),  # Not what the answer says.
        ({"words": "**"}, True),
    ],
)
async def test_what_bears_a_claim_out_has_to_be_there(claim, holds):
    model = FakeModel()
    model.claims = [[claim]]
    now = """- r1 起床
- r12 吃药
- r21 交房租
- g3 搬家：还没做：s4 打包、s5 退押金
身边的人：
- 妈妈：生日农历三月初七（下次 4月12日，还有 90 天）
  - n8 坐 D7 或者 G12 来（昨天说的）"""
    checker = Checker(model, "叫我起床", now=now)
    assert bool(await checker.undone("好，明早**九点**，叫你！", [], [])) is not holds


async def test_one_garbled_claim_does_not_take_the_others_with_it():
    model = FakeModel()
    long = "记好了：[这一家](http://a.example/b) " + "很长的一段" * 30
    model.claims = [[{"words": 5}, 7, {"by": None}, {"words": long}, {"words": long}]]
    [words] = await Checker(model, "").undone(long, [], [])
    assert words.startswith("记好了：这一家 很长") and len(words) == 62


@pytest.mark.parametrize("why", ["away", "slow", "garbled"])
async def test_an_answer_does_not_fail_for_its_check(why, monkeypatch):
    model = FakeModel(Says("午饭记好了。"))
    if why == "away":
        model.claims = [ModelError("away", again=True)]
    elif why == "garbled":
        model.claims = ["none"]
    else:
        monkeypatch.setattr(claims_module, "SECONDS", 0.01)
        monkeypatch.setattr(claims_module, "ask_json", lambda *_, **__: asyncio.sleep(5))
    assert await answer(model) == "午饭记好了。" and len(model.asked) == 1


async def test_what_can_change_nothing_is_not_checked():
    model, asking = FakeModel(Says("记好了。")), Asking(uuid4(), "Asia/Shanghai", clock.now())
    notebook = desk._Notebook(desk.Done(), lambda *_: {})
    check = Checker(model, "").undone
    text = await engine.run(model, [], asking, [], [], desk._Quiet(), notebook, check)
    assert text == "记好了。" and not model.checked
