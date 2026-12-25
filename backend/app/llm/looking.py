"""Letting the model look things up by itself, for a few rounds, before it says what it found.

Only for reading: a chore has nobody watching, and what it reads was written by strangers."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm.model import Answer, Model, ModelError, ToolCall


@dataclass(frozen=True)
class Look[Arguments: BaseModel]:
    description: str
    arguments: type[Arguments]
    run: Callable[[Arguments], dict[str, Any]]


@dataclass
class Looked[Shape: BaseModel]:
    found: Shape
    # By the number the model was given with each result: the tool and what it was asked.
    asked: dict[str, tuple[str, BaseModel]] = field(default_factory=dict)
    usage: list[dict[str, Any]] = field(default_factory=list)


async def look[Shape: BaseModel](
    model: Model,
    purpose: str,
    instructions: str,
    material: str,
    looks: Mapping[str, Look],
    shape: type[Shape],
    rounds: int,
    amiss: Callable[[Looked[Shape]], str] | None = None,
) -> Looked[Shape]:
    """After so many rounds it has to say what it has. `amiss` says what is wrong with that, if
    anything: the model hears it once, and may look again and say all of it anew."""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": instructions},
        {"role": "user", "content": material},
    ]
    tools = [
        {
            "name": name,
            "description": one.description,
            "parameters": one.arguments.model_json_schema(),
        }
        for name, one in looks.items()
    ]
    asked: dict[str, tuple[str, BaseModel]] = {}
    usage = []
    left, told, broken = rounds, amiss is None, 0
    while True:
        answer = await _next(model, messages, tools, left > 0, purpose)
        usage.append(answer.usage)
        messages.append(answer.as_message())
        if answer.calls and left > 0:
            messages += [_answered(call, looks, asked) for call in answer.calls]
            left -= 1
            continue
        try:
            looked = Looked(shape.model_validate_json(_json(answer.text)), asked, usage)
        except ValidationError as error:
            if broken:
                raise ModelError("no JSON", again=False, its_own=True) from None
            broken += 1
            why = "; ".join(e["msg"] for e in error.errors()[:3])
            messages.append({"role": "user", "content": f"只输出要求的 JSON。读不了：{why}"})
            continue
        if told or not (wrong := amiss(looked)):
            return looked
        told, left = True, max(left, 2)
        messages.append({"role": "user", "content": wrong})


async def _next(model: Model, messages, tools, may_call: bool, purpose: str) -> Answer:
    for last in (False, False, True):
        try:
            return await model.stream(messages, tools, may_call=may_call, purpose=purpose)
        except ModelError as error:
            if last or not error.again:
                raise
    raise AssertionError("unreachable")


def _json(text: str) -> str:
    begins, ends = text.find("{"), text.rfind("}")
    return text[begins : ends + 1] if 0 <= begins < ends else text


def _answered(
    call: ToolCall, looks: Mapping[str, Look], asked: dict[str, tuple[str, BaseModel]]
) -> dict[str, Any]:
    one = looks.get(call.name)
    try:
        if one is None:
            raise ValueError("没有这个工具")
        arguments = one.arguments.model_validate_json(call.arguments or "{}")
        result = one.run(arguments)
        number = f"q{len(asked) + 1}"
        asked[number] = call.name, arguments
        result = {"id": number, **result}
    except (ValueError, ArithmeticError, LookupError) as error:
        # Whatever it asked for, it can ask better. A ValidationError is a ValueError, too.
        result = {"error": str(error)[:300]}
    content = json.dumps(result, ensure_ascii=False, default=str)
    return {"role": "tool", "tool_call_id": call.id, "content": content}
