"""Asking the model and doing what it asks for, until it has an answer.

    model -> tools -> model -> ... -> answer

Knows neither the database nor the devices: `tell` shows what is going on, `keep` stores it.
So the same loop answers in the chat and in the evals.
"""

import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.kernel.domain import Asking, Result, Tool
from app.llm.model import Answer, Model, ModelError, ToolCall

log = logging.getLogger(__name__)

# Times the model may be asked within one turn; at the last one it has to answer.
MAX_ROUNDS = 8
MAX_CALLS_AT_ONCE = 6
# Tries of one call to the model, with a pause before each repeat.
PAUSES = (1.0, 3.0)
TOOL_SECONDS = 40
CUT_OFF = "（太长了，写到这里断了。说“继续”，我接着写。）"

type Messages = list[dict[str, Any]]


class Tell(Protocol):
    async def status(self, state: str, label: str) -> None: ...
    async def text(self, piece: str) -> None: ...
    async def text_is(self, text: str) -> None: ...
    async def flush(self) -> None: ...


class Keep(Protocol):
    async def answered(self, answer: Answer, transcript: Messages) -> None:
        """After every answer of the model, the last one too."""

    async def settle(
        self,
        call: ToolCall,
        tool: Tool | None,
        arguments: BaseModel | None,
        result: Result | None,
        transcript: Messages,
    ) -> dict[str, Any]:
        """Store the result of a call and return it as a message. Without a result, the tool is
        one that works in the database, and its work is to be done here, in the transaction
        that stores it. One call at a time gets here."""


async def run(
    model: Model,
    tools: Sequence[Tool],
    asking: Asking,
    opening: Messages,
    transcript: Messages,
    tell: Tell,
    keep: Keep,
) -> str:
    """The whole answer. `transcript` is what was done before a restart, and grows."""
    engine = _Engine(model, tools, asking, transcript, tell, keep)
    return await engine.run(opening)


def tool_message(call: ToolCall, result: Result) -> dict[str, Any]:
    content = json.dumps(result.data, ensure_ascii=False, default=str)
    return {"role": "tool", "tool_call_id": call.id, "content": content}


def said(transcript: Messages) -> str:
    """What the answer already holds from the steps so far."""
    return _join(*(m.get("content") or "" for m in transcript if m["role"] == "assistant"))


class _Engine:
    def __init__(
        self,
        model: Model,
        tools: Sequence[Tool],
        asking: Asking,
        transcript: Messages,
        tell: Tell,
        keep: Keep,
    ) -> None:
        self._model, self._asking, self._transcript = model, asking, transcript
        self._tell, self._keep = tell, keep
        self._tools = {tool.name: tool for tool in tools}
        self._definitions = [tool.definition() for tool in tools]

    async def run(self, opening: Messages) -> str:
        await self._finish_calls()
        rounds = sum(message["role"] == "assistant" for message in self._transcript)
        while True:
            rounds += 1
            before = said(self._transcript)
            may_call = bool(self._tools) and rounds < MAX_ROUNDS
            answer = await self._ask([*opening, *self._transcript], before, may_call)
            if answer.calls and not may_call:
                # Told to answer, it called all the same. What it said has to do.
                if not _join(before, answer.text):
                    raise ModelError("no answer in the end", again=True)
                answer.calls = []
            if answer.calls:
                self._transcript.append(answer.as_message())
            await self._keep.answered(answer, self._transcript)
            if not answer.calls:
                return _join(before, answer.text, CUT_OFF if answer.finish == "length" else "")
            await self._finish_calls()

    async def _ask(self, messages: Messages, before: str, may_call: bool) -> Answer:
        for attempt in range(len(PAUSES) + 1):
            if attempt:
                await self._tell.status(
                    "retrying", f"模型没有回应，正在重试（第 {attempt + 1} 次）"
                )
                await asyncio.sleep(PAUSES[attempt - 1])
            await self._tell.status("thinking", "正在思考")
            started = False

            async def on_text(piece: str) -> None:
                nonlocal started
                if not started:
                    if not piece.strip():
                        return
                    started = True
                    await self._tell.status("writing", "正在写回复")
                    piece = ("\n\n" if before else "") + piece.lstrip()
                await self._tell.text(piece)

            try:
                answer = await self._model.stream(
                    messages, self._definitions, may_call=may_call, on_text=on_text, purpose="chat"
                )
                await self._tell.flush()
                return answer
            except ModelError as error:
                log.info("model call failed (try %s): %s", attempt + 1, error)
                if started:
                    await self._tell.text_is(before)
                if not error.again or attempt == len(PAUSES):
                    raise
        raise AssertionError("unreachable")

    async def _finish_calls(self) -> None:
        """Run the calls of the last answer that have no result yet. After a restart those that
        finished before it are not run again."""
        calls, answered = _open_calls(self._transcript)
        if not calls:
            return
        known = [doing for call in calls if (doing := self._doing(call)) is not None]
        if known:
            more = f"，还有 {len(known) - 1} 项" if len(known) > 1 else ""
            await self._tell.status("tool", f"正在{known[0]}{more}")
        # Each result is stored as soon as it is there: a restart repeats only the others.
        storing = asyncio.Lock()

        async def finish(call: ToolCall, too_many: bool) -> None:
            tool, arguments, result = self._prepare(call, too_many)
            if tool is not None and tool.run is not None:
                result = await self._run(tool, arguments)
            async with storing:
                self._transcript.append(
                    await self._keep.settle(call, tool, arguments, result, self._transcript)
                )

        async with asyncio.TaskGroup() as group:
            for i, call in enumerate(calls):
                group.create_task(finish(call, answered + i >= MAX_CALLS_AT_ONCE))

    def _prepare(
        self, call: ToolCall, too_many: bool
    ) -> tuple[Tool | None, BaseModel | None, Result | None]:
        """The tool and its checked arguments, or what the model is told instead."""
        tool = self._tools.get(call.name)
        if tool is None:
            return None, None, _refusal(f"没有叫 {call.name} 的工具")
        if too_many:
            return None, None, _refusal("一次调用太多，这个没有执行。需要的话下一步再调用")
        try:
            return tool, tool.arguments.model_validate_json(call.arguments or "{}"), None
        except ValidationError as error:
            problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]
            data = {"error": "参数不对，没有执行", "problems": problems}
            return None, None, Result(data, ok=False)

    async def _run(self, tool: Tool, arguments: BaseModel) -> Result:
        try:
            async with asyncio.timeout(TOOL_SECONDS):
                return await tool.run(self._asking, arguments)
        except Exception:
            log.exception("tool %s failed", tool.name)
            return Result({"error": "没有成功，原因不明"}, ok=False, note="没有成功")

    def _doing(self, call: ToolCall) -> str | None:
        tool = self._tools.get(call.name)
        if tool is None:
            return None
        try:
            about = tool.about(tool.arguments.model_validate_json(call.arguments or "{}"))
        except ValidationError:
            return None
        return f"{tool.verb}：{about}" if about else tool.verb


def _open_calls(transcript: Messages) -> tuple[list[ToolCall], int]:
    """The calls still without a result, and how many of the same answer have one."""
    answered = set()
    for message in reversed(transcript):
        if message["role"] == "tool":
            answered.add(message["tool_call_id"])
        elif message["role"] == "assistant":
            calls = [
                ToolCall(c["id"], c["function"]["name"], c["function"]["arguments"])
                for c in message.get("tool_calls") or []
            ]
            return [call for call in calls if call.id not in answered], len(answered)
    return [], 0


def _refusal(words: str) -> Result:
    return Result({"error": words}, ok=False)


def _join(*parts: str) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip())
