"""Asking the questions, in the same words whatever remembered the talks."""

import json
from collections.abc import Sequence
from typing import Any

from app.core.dates import WEEKDAYS
from app.llm.model import Model
from evals.compare.ways import SEARCHES, Way
from evals.compare.world import Person, Question

TELL = """\
你是用户的私人助手，用中文简短地回答，直接说结论。
下面的［资料］是从你和用户以前的对话里得来的，带着日期。只根据它回答：
- 前后说法不一样时，以后来的为准；用户问的是以前，才说以前的情况。
- 分清说的是用户自己还是别人。
- 资料里没有的，直接说不知道或者没听用户提过，不要猜，也不要编。"""
MORE = "- 资料不够时，用 search 在以前的对话和记录里查，最多两次。"
TOOL = {
    "name": "search",
    "description": "在以前的对话和记录里查。",
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "要查什么：几个关键词，用空格隔开"}
        },
        "required": ["query"],
    },
}


async def ask(model: Model, way: Way, person: Person, question: Question) -> dict[str, Any]:
    at = person.asked_at
    given = await way.brief(question, at)
    day = f"现在是{at:%Y年%m月%d日 %H:%M}，星期{WEEKDAYS[at.weekday()]}。"
    told = "\n".join([TELL, *([MORE] if way.searches else [])])
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": f"{told}\n\n{day}\n\n［资料］\n{given}"},
        {"role": "user", "content": question.ask},
    ]
    tools: Sequence[dict[str, Any]] = [TOOL] if way.searches else []
    looked: list[dict[str, str]] = []
    while True:
        may = way.searches and len(looked) < SEARCHES
        answer = await model.stream(messages, tools, may_call=may, purpose="compare")
        if not answer.calls or not may:
            break
        messages.append(answer.as_message())
        for call in answer.calls:
            if len(looked) < SEARCHES:
                query = _query(call.arguments)
                found = await way.find(query, at) if query else "要写查什么。"
                looked.append({"query": query, "found": found or "没有找到。"})
                content = looked[-1]["found"]
            else:
                content = "已经查了两次，不能再查。"
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
    return {"answer": answer.text.strip(), "given": given, "looked": looked}


def _query(arguments: str) -> str:
    try:
        return str(json.loads(arguments).get("query") or "").strip()
    except (ValueError, AttributeError):
        return ""
