"""Reading the model's stream."""

import json
from datetime import timedelta

import httpx
import pytest

from app.llm.model import HttpModel, ModelError

pytestmark = pytest.mark.anyio


def stream(*deltas, finish="stop", end=True) -> bytes:
    chunks = [{"choices": [{"index": 0, "delta": delta}]} for delta in deltas]
    if finish:
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
    chunks.append({"choices": [], "usage": {"total_tokens": 7}})
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    return "".join([*lines, "data: [DONE]\n\n" if end else ""]).encode()


def model(reply, seen=None) -> HttpModel:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, content=reply)

    return HttpModel("https://m.example/v1", "k", "m", transport=httpx.MockTransport(handle))


async def test_pieces_are_put_together_and_passed_on():
    pieces, seen = [], []

    async def on_text(piece):
        pieces.append(piece)

    body = stream(
        {"reasoning_content": "想"},
        {"reasoning_content": "想"},
        {"content": "你"},
        {"content": "好"},
    )
    asked = [{"role": "user", "content": "hi"}]
    answer = await model(body, seen).stream(asked, purpose="test", on_text=on_text)
    assert (answer.text, answer.thinking) == ("你好", "想想")
    assert pieces == ["你", "好"]
    assert answer.usage == {"total_tokens": 7}
    assert seen[0]["stream"] is True and "tools" not in seen[0]


async def test_several_calls_arrive_in_pieces():
    def part(index, id=None, name=None, arguments=None):
        function = {k: v for k, v in (("name", name), ("arguments", arguments)) if v}
        return {"tool_calls": [{"index": index, "id": id, "function": function}]}

    body = stream(
        part(0, "a", "search_web", '{"que'),
        part(0, arguments='ry": "x"}'),
        part(1, "b", "search_web", "{}"),
        finish="tool_calls",
    )
    answer = await model(body).stream([], [{"name": "search_web"}], purpose="test")
    assert [(c.id, c.name, c.arguments) for c in answer.calls] == [
        ("a", "search_web", '{"query": "x"}'),
        ("b", "search_web", "{}"),
    ]
    assert answer.as_message()["tool_calls"][0]["function"]["arguments"] == '{"query": "x"}'


@pytest.mark.parametrize(
    ("reply", "again"),
    [
        (httpx.Response(400), False),
        (httpx.Response(401), False),
        (httpx.Response(429), True),
        (httpx.Response(503), True),
        (httpx.ReadTimeout("slow"), True),
        (stream({"content": "半句"}, finish=None), True),
        (stream({"reasoning_content": "只想没说"}), True),
        (b"data: {not json\n\n", True),
        (b'data: {"error": {"message": "overloaded"}}\n\n', True),
    ],
)
async def test_failures_say_whether_to_try_again(reply, again):
    with pytest.raises(ModelError) as error:
        await model(reply).stream([], purpose="test")
    assert error.value.again is again


async def test_a_call_written_as_text_is_no_answer():
    """Seen when it had to answer but would rather have looked once more."""
    body = stream({"content": "<｜DSML｜ calls>"}, {"content": '<｜DSML｜ invoke name="look">'})
    with pytest.raises(ModelError, match="as text") as error:
        await model(body).stream([], purpose="test")
    assert error.value.again
    fine = stream({"content": "3 < 5｜对吧，<html> 也行"})
    assert (await model(fine).stream([], purpose="test")).text == "3 < 5｜对吧，<html> 也行"


async def test_thoughts_in_the_middle_of_an_answer_are_not_said():
    body = stream(
        {"reasoning_content": "想"},
        {"content": "记好了：茶叶 560 560 元。Wait, garbled."},
        {"content": "</think>\n记好了：茶叶 560 元。"},
    )
    answer = await model(body).stream([], purpose="test")
    assert answer.text == "记好了：茶叶 560 元。" and "garbled" in answer.thinking
    about = stream({"content": "正文里的 `</think>` 是思考结束的标记。"})
    assert (await model(about).stream([], purpose="test")).text.startswith("正文里的")
    with pytest.raises(ModelError, match="empty"):
        await model(stream({"content": "好的。</think>"})).stream([], purpose="test")


@pytest.mark.parametrize(
    ("status", "said", "back_in"),
    [
        (429, "6570", 6570),
        (429, "60", None),  # A busy moment. It may work by the next try.
        (429, None, None),
        (429, "Thu, 24 Dec 2026 22:51:00 GMT", None),
        (503, "3600", None),
    ],
)
async def test_how_long_the_provider_takes_no_more(status, said, back_in):
    reply = httpx.Response(status, headers={"retry-after": said} if said else {})
    with pytest.raises(ModelError) as raised:
        await model(reply).stream([], purpose="test")
    error = raised.value
    assert error.back_in == (back_in and timedelta(seconds=back_in))
    assert error.again is (back_in is None) and not error.its_own
