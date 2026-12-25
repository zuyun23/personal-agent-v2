"""Asking the questions, in the same words whatever remembered the talks."""

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.dates import WEEKDAYS
from app.llm.model import Answer, Model, ModelError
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
TRIES, REST = 4, 15.0
# Dollars for a million tokens in and out, when prices are double.
DEAR = (0.30, 1.20)


class Enough(ModelError):
    """As much was spent as was agreed to. To the app it looks like a model that is away, so that
    nothing is passed over because of it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason, again=False)


@dataclass
class Counted:
    """The model, with what it took counted, and no more asked of it than was agreed to. Each call
    is told to `note` at once, so that nothing is lost however it ends."""

    model: Model
    most: float | None = None  # In dollars, by the list of the provider.
    before: float = 0.0  # Spent by earlier runs.
    note: Callable[[dict[str, Any]], None] = lambda row: None
    calls: int = 0
    used: dict[str, float] = field(default_factory=lambda: dict.fromkeys(("in", "out", "cost"), 0))

    async def stream(self, *given: Any, **more: Any) -> Answer:
        for last in range(TRIES):
            if self.most is not None and self.before + self.used["cost"] >= self.most:
                raise Enough(f"{self.before + self.used['cost']:.2f} dollars are spent")
            try:
                answer = await self.model.stream(*given, **more)
                break
            except (ModelError, asyncio.CancelledError) as error:
                # What broke off may have been paid for all the same.
                self._count(*given, usage={}, purpose=more.get("purpose", ""), broke=True)
                if isinstance(error, asyncio.CancelledError):
                    raise
                # Used up is not a busy moment. What lies in the question is for who asked it.
                if error.back_in or error.its_own or not error.again or last == TRIES - 1:
                    raise
                await asyncio.sleep(REST * (last + 1))
        self._count(*given, usage=answer.usage, purpose=more.get("purpose", ""))
        return answer

    def _count(
        self, messages: Any, *_: Any, usage: dict[str, Any], purpose: str, broke: bool = False
    ) -> None:
        """Where the provider says nothing of the cost, rather too much than too little."""
        size = sum(len(str(message.get("content") or "")) for message in messages)
        into = usage.get("prompt_tokens") or size
        out = usage.get("completion_tokens") or 0
        cost = (usage.get("opencode") or {}).get("list_cost")
        if cost is None:
            cost = (into * DEAR[0] + out * DEAR[1]) / 1e6
        self.calls += 1
        row = {"in": into, "out": out, "cost": float(cost)}
        for name, much in row.items():
            self.used[name] += much
        self.note({"what": purpose, **row, "broke": broke})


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
