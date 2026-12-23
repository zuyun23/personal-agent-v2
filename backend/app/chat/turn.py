"""Answering one message: ask the model, do what it asks for, until it has an answer.

    message -> context -> model -> tools -> model -> ... -> answer

What the user sees along the way comes from here, from what was actually done, never from
what the model says it did.
"""

import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from app.chat import context, store
from app.chat.events import Hub, Teller
from app.db import Database, now
from app.llm.model import Answer, Model, ModelError, ToolCall
from app.tools import Asking, Result, Tool

log = logging.getLogger(__name__)

# Times the model may be asked within one turn; at the last one it has to answer.
MAX_ROUNDS = 8
MAX_CALLS_AT_ONCE = 6
# Tries of one call to the model, with a pause before each repeat.
PAUSES = (1.0, 3.0)
TOOL_SECONDS = 40
# Before trying again to store that a turn failed.
STORE_PAUSE = 5.0
CUT_OFF = "（太长了，写到这里断了。说“继续”，我接着写。）"


class Turn:
    def __init__(
        self, db: Database, hub: Hub, model: Model, tools: Sequence[Tool], work: store.Work
    ) -> None:
        self._db, self._model, self._work = db, model, work
        self._tools = {tool.name: tool for tool in tools}
        self._definitions = [tool.definition() for tool in tools]
        self._tell = Teller(db, hub, work.turn_id, work.last_event)
        self._transcript = list(work.transcript)
        self._steps = list(work.steps)
        self._usage = list(work.usage)

    async def run(self) -> None:
        """Always ends the turn, as done or as failed, unless the server is stopping."""
        try:
            await self._answer()
        except ModelError as error:
            log.warning("turn %s failed: %s", self._work.turn_id, error)
            await self._fail("model" if error.again else "refused", start_over=not error.again)
        except Exception:
            log.exception("turn %s failed", self._work.turn_id)
            await self._fail("internal", start_over=False)

    async def _answer(self) -> None:
        await self._tell.status("preparing", "正在看之前的对话")
        if self._work.last_event:
            # Cut off by a restart: what was shown of an unfinished piece is written anew.
            await self._tell.text_is(self._said())
        opening = context.messages(self._work, [tool.verb for tool in self._tools.values()])
        await self._finish_calls()
        rounds = sum(message["role"] == "assistant" for message in self._transcript)
        while True:
            rounds += 1
            answer = await self._ask([*opening, *self._transcript], rounds < MAX_ROUNDS)
            self._usage.append(answer.usage)
            if not answer.calls:
                cut_off = CUT_OFF if answer.finish == "length" else ""
                await self._done(_join(self._said(), answer.text, cut_off))
                return
            self._transcript.append(answer.as_message())
            await self._save()
            await self._finish_calls()

    async def _ask(self, messages: list[dict[str, Any]], may_call: bool) -> Answer:
        said = self._said()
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
                    piece = ("\n\n" if said else "") + piece.lstrip()
                await self._tell.text(piece)

            try:
                answer = await self._model.stream(
                    messages, self._definitions, may_call=may_call, on_text=on_text
                )
                await self._tell.flush()
                return answer
            except ModelError as error:
                log.info("model call failed (try %s): %s", attempt + 1, error)
                if started:
                    await self._tell.text_is(said)
                if not error.again or attempt == len(PAUSES):
                    raise
        raise AssertionError("unreachable")

    async def _finish_calls(self) -> None:
        """Run the calls of the last answer that have no result yet. After a restart those that
        finished before it are not run again."""
        calls, answered = _open_calls(self._transcript)
        if not calls:
            return
        doing = [self._doing(call) for call in calls]
        known = [d for d in doing if d is not None]
        if known:
            more = f"，还有 {len(known) - 1} 项" if len(known) > 1 else ""
            await self._tell.status("tool", f"正在{known[0]}{more}")
        one_by_one = asyncio.Lock()

        async def finish(call: ToolCall, too_many: bool) -> None:
            data, step = await self._run(call, too_many=too_many)
            content = json.dumps(data, ensure_ascii=False, default=str)
            # Stored as each one ends, not all together: a restart repeats only the others.
            async with one_by_one:
                self._transcript.append(
                    {"role": "tool", "tool_call_id": call.id, "content": content}
                )
                if step is not None:
                    self._steps.append(step)
                await self._save()
                if step is not None:
                    await self._tell.step(step)

        async with asyncio.TaskGroup() as group:
            for i, call in enumerate(calls):
                group.create_task(finish(call, answered + i >= MAX_CALLS_AT_ONCE))

    async def _run(self, call: ToolCall, *, too_many: bool) -> tuple[Any, dict[str, Any] | None]:
        """What the model is told, and the step the user sees (none if nothing was tried)."""
        tool = self._tools.get(call.name)
        if tool is None:
            return {"error": f"没有叫 {call.name} 的工具"}, None
        if too_many:
            return {"error": "一次调用太多，这个没有执行。需要的话下一步再调用"}, None
        try:
            arguments = tool.arguments.model_validate_json(call.arguments or "{}")
        except ValidationError as error:
            problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]
            return {"error": "参数不对，没有执行", "problems": problems}, None
        asking = Asking(self._work.user_id, self._work.timezone, now())
        try:
            async with asyncio.timeout(TOOL_SECONDS):
                result = await tool.run(asking, arguments)
        except Exception:
            log.exception("tool %s failed", call.name)
            result = Result({"error": "没有成功，原因不明"}, ok=False, note="没有成功")
        about = tool.about(arguments)
        return result.data, {
            "id": call.id,
            "verb": tool.verb,
            "about": about,
            "ok": result.ok,
            "note": result.note,
            "links": [{"title": link.title, "url": link.url} for link in result.links],
        }

    def _doing(self, call: ToolCall) -> str | None:
        tool = self._tools.get(call.name)
        if tool is None:
            return None
        try:
            about = tool.about(tool.arguments.model_validate_json(call.arguments or "{}"))
        except ValidationError:
            return None
        return f"{tool.verb}：{about}" if about else tool.verb

    def _said(self) -> str:
        """What the answer already holds from the steps before this one."""
        return _join(
            *(m.get("content") or "" for m in self._transcript if m["role"] == "assistant")
        )

    async def _save(self) -> None:
        turn_id = self._work.turn_id
        await self._db.run(
            lambda s: store.save_progress(s, turn_id, self._transcript, self._steps, self._usage)
        )

    async def _done(self, text: str) -> None:
        await self._save()
        turn_id, seq = self._work.turn_id, self._tell.next_seq()
        await self._db.run(lambda s: store.finish(s, turn_id, seq, text, self._steps))
        self._tell.tell()

    async def _fail(self, error: str, *, start_over: bool) -> None:
        turn_id, seq = self._work.turn_id, self._tell.next_seq()
        while True:
            try:
                await self._db.run(
                    lambda s: store.fail(s, turn_id, seq, error, start_over=start_over)
                )
                break
            except Exception:
                # Left as it is, the turn would look as if it were still going on.
                log.exception("could not store that turn %s failed; trying again", turn_id)
                await asyncio.sleep(STORE_PAUSE)
        self._tell.tell()


def _open_calls(transcript: list[dict[str, Any]]) -> tuple[list[ToolCall], int]:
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


def _join(*parts: str) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip())
