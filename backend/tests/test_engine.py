"""The loop by itself, without a database."""

from uuid import uuid4

import pytest

from app.chat import engine
from app.core import clock
from app.domains.money.domain import domain
from app.kernel.domain import Asking, Result
from app.llm.model import Answer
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
    text = await engine.run(model, tools, asking, [], transcript, desk._Quiet(), notebook)
    assert text == "记好了。" and not model.asked


@pytest.mark.parametrize(
    ("words", "claims"),
    [
        ("改到明天九点了。", True),
        ("午饭改成30元了", True),
        ("推迟到十一点了，到时候叫你", True),
        ("设置好了", True),
        ("记下来了", True),
        ("这两条清掉了。", True),
        ("明天不提醒了", True),
        ("已经帮你取消", True),
        ("行，我把提醒改到**周日上午 9 点**，到时候叫你。", True),
        ("今晚的闹钟推迟到22:30；明天起照旧。", True),
        ("定好了：周五早上 8 点叫你", True),
        ("我定在周六上午10点提醒你交费", True),
        ("记在待办里了：买灯泡。", True),
        ("给它单独建了一块，以后相关的都放进去。", True),
        ("要不要我把提醒改到八点？", False),
        ("提醒设在几点合适？", False),
        ("等日子定了，跟我说一声。", False),
        ("你们定好了再告诉我", False),
        ("目标定在五千比较稳", False),
        ("周末定在哪儿吃都行", False),
        ("我忘记了，你说的是哪家？", False),
        ("雨停了再出门吧", False),
        ("记得带伞，外面下雨了", False),
        ("你上周说过想换个包", False),
        ("改天再约也行，别太累了", False),
        ("这个我帮你定成计划了：过年前把 90 篇改完", True),
        ("计划已经帮你建好，从 30 篇算起", True),
        ("周六的家教提醒关了，以后不会再响。", True),
        ("那家店上个月关了，去别家吧", False),
        ("要不要把提醒关了？", False),
        ("要不要我帮你列成清单？", False),
        ("你原来的计划是周三去", False),
    ],
)
def test_what_sounds_like_done(words, claims):
    assert bool(engine.CLAIM.search(words)) is claims
