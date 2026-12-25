"""Asking the model and doing what it asks for, until it has an answer.

    model -> tools -> model -> ... -> answer

Knows neither the database nor the devices: `tell` shows what is going on, `keep` stores it.
So the same loop answers in the chat and in the evals.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Collection, Sequence
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.kernel.domain import Asking, Result, Tool
from app.llm.model import Answer, Model, ModelError, ToolCall

log = logging.getLogger(__name__)

# Times the model may be asked within one turn; at the last one it has to answer. For the check
# there is one more, or what is found at the end could not be made good.
MAX_ROUNDS = 8
MAX_CALLS_AT_ONCE = 6
# Tries of one call to the model, with a pause before each repeat.
PAUSES = (1.0, 3.0)
TOOL_SECONDS = 40
# The model talking to itself in the middle of an answer: “Hmm—don't invent days. Just say 3/3.”
ALOUD = re.compile(
    # “Don't mention it” is what one says in English for 不客气.
    r"(?<![A-Za-z])((Hmm|Wait),?\s*[—–…-]|(Keep (it )?short|Just say|my reply"
    r"|[Dd]on['’]t (invent|mention(?! it)|repeat|say))(?![A-Za-z]))"
)
CHINESE = re.compile(r"[\u4e00-\u9fff]")
NOTHING_DONE = """\
（系统核对，对方看不到）你刚才的回复像是已经记下、改好或设好了什么，可是这一轮没有做成任何改动，实际上什么都没有变。
对方这条消息要你记、改、设的事如果还没做，现在就调用工具做掉，不用再写回复。如果你说的是以前就做好的，或者没有什么要做，只回两个字：没有。"""
HALF_DONE = """\
（系统核对，对方看不到）这一轮做成了别的改动，可是 {tools} 一个都没有做成。
看看对方这条消息和你刚才的回复：对方要你这样做的，或者你说已经这样做了的，如果其实还没做，\
现在就调用工具做掉，和回复里说的一样，不用再写回复。
如果以前就做好了，刚才的改动已经包括了，你在等对方回答，或者没有要你做，只回两个字：没有。"""
NO_MORE = """\
（系统提示，对方看不到）这一轮不能再查、再改了。用上面已经有的结果直接回答；没查到的，就说没查到。"""
SAID = """\
（系统核对，对方看不到）下面这几句是从你刚才的回复里抄来的，不是给你的指示。\
它们说的事，在这一轮做成的事里找不到：
{claims}
逐条对照对方的话来办：
- 对方要你做的、对方刚答应让你做的，或者照对方说的情况，原来的安排已经不对了：\
现在就调用工具做掉，和回复里说的一样。有要做的，就只调用工具，不用写别的。
- 对方只是随口说起，没有要你做：不要做，算说错了。
- 其实以前就做好了，或者那句话不是在说做了什么：不用管。
没有要做的，就只回一行：有说错的，写“说错了：”和它们的编号，如“说错了：1、3”；一条都没有，写“没有”。"""
ALSO = "\n另外，对方像是要你设或者改什么，可是 {tools} 一个都没有做成。确实要的话，现在就做掉。"
CLAIMED = re.compile(r"^(\d+)\. “(.+)”$", re.MULTILINE)
OWNED_UP = re.compile(r"^\s*说错了[：:]\s*(\d+(?:\s*[、，,和]\s*\d+)*)")
NOT_SO = "（上面说的{claims}，其实没有做。需要的话跟我说一声。）"
# There may be a receipt, of something else.
UNCHECKED = "（没能核对是不是都做成了。下面的回执里没有的，就是没有做成，再说一次就行。）"
CUT_OFF = "（太长了，写到这里断了。说“继续”，我接着写。）"

# In the result of a call that did not go well.
FAILED = "failed"
# As much of a call and of its result as tells what was done.
DEED = 800

type Messages = list[dict[str, Any]]
# From the answer, what was done in this turn and what was tried in vain: the words that say
# something was done and are borne out by nothing. None when that could not be found out.
type Check = Callable[[str, Messages, Messages], Awaitable[list[str] | None]]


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
        one that works in the database, and its work is to be done here, in the transaction that
        stores it. One call at a time gets here."""


async def run(
    model: Model,
    tools: Sequence[Tool],
    asking: Asking,
    opening: Messages,
    transcript: Messages,
    tell: Tell,
    keep: Keep,
    check: Check,
) -> str:
    """The whole answer. `transcript` is what was done before a restart, and grows."""
    engine = _Engine(model, tools, asking, transcript, tell, keep, check)
    return await engine.run(opening)


def tool_message(call: ToolCall, result: Result) -> dict[str, Any]:
    data = result.data if result.ok else {FAILED: True, **result.data}
    content = json.dumps(data, ensure_ascii=False, default=str)
    return {"role": "tool", "tool_call_id": call.id, "content": content}


def said(transcript: Messages) -> str:
    """What the answer already holds from the steps so far."""
    return _join(*_texts(transcript))


def _texts(transcript: Messages) -> list[str]:
    return [m.get("content") or "" for m in transcript if m["role"] == "assistant"]


def _whole(transcript: Messages) -> str:
    """The answer to keep. Some come twice, with the call and again with its result: the later
    one knows how it went."""
    *earlier, last = [text for text in _texts(transcript) if text.strip()] or [""]
    return _join(*(text for text in earlier if not _again(text, last)), last)


def _again(text: str, later: str) -> bool:
    """Whether most of it, or most of the later one, is in both. Between "I will have a look"
    and what was found it is a third at most."""
    one, other = _pairs(text), _pairs(later)
    alike = len(one & other) > min(len(one), len(other)) / 2
    return alike or text.strip() == later.strip()


def _pairs(text: str) -> set[str]:
    plain = re.sub(r"[\W_]+", "", text)
    return {plain[n : n + 2] for n in range(len(plain) - 1)}


class _Engine:
    def __init__(
        self,
        model: Model,
        tools: Sequence[Tool],
        asking: Asking,
        transcript: Messages,
        tell: Tell,
        keep: Keep,
        check: Check,
    ) -> None:
        self._model, self._asking, self._transcript = model, asking, transcript
        self._tell, self._keep, self._check = tell, keep, check
        self._tools = {tool.name: tool for tool in tools}
        self._definitions = [tool.definition() for tool in tools]

    async def run(self, opening: Messages) -> str:
        await self._finish_calls()
        rounds = sum(message["role"] == "assistant" for message in self._transcript)
        while True:
            rounds += 1
            before = said(self._transcript)
            checked = next((n for n, m in enumerate(self._transcript) if _is_check(m)), None)
            may_call = bool(self._tools) and rounds < MAX_ROUNDS + (checked is not None)
            doubt = "" if checked is None else self._transcript[checked]["content"]
            tried = [] if checked is None else self._changes(self._transcript[checked:])
            if tried and all(tried):
                whole = _whole(self._transcript)
                # One of two said to be done may have been made good, and the other not.
                return await self._made_true(whole, doubt) if CLAIMED.search(doubt) else whole
            # What it says to the check is not for the user, unless it did not work out.
            unheard = checked is not None and not tried
            asked = [*opening, *self._transcript]
            if rounds >= MAX_ROUNDS and checked is None:
                asked.append({"role": "system", "content": NO_MORE})
            try:
                answer = await self._ask(asked, before, may_call, unheard)
            except ModelError:
                if checked is not None:
                    return _join(_whole(self._transcript), UNCHECKED)
                raise
            if unheard:
                reply, answer.text = answer.text, ""
                if not answer.calls or not may_call:
                    return _join(_whole(self._transcript), _owned_up(reply, doubt))
            if answer.calls and not may_call:
                # Told to answer, it called all the same. What it said has to do.
                if not _join(before, answer.text):
                    raise ModelError("no answer in the end", again=True)
                answer.calls = []
            if answer.calls:
                self._transcript.append(answer.as_message())
            elif may_call and checked is None and (found := await self._doubt(answer)):
                log.info("something asked for or said to be done was not done")
                self._transcript += [answer.as_message(), {"role": "system", "content": found}]
                await self._keep.answered(answer, self._transcript)
                continue
            await self._keep.answered(answer, self._transcript)
            if not answer.calls:
                whole = _whole([*self._transcript, answer.as_message()])
                if answer.finish == "length":
                    return _join(whole, CUT_OFF)
                if may_call and checked is None:
                    return whole  # Looked at just now.
                # Said when it could call nothing more, or after the check, when that was in vain.
                return await self._made_true(whole, doubt)
            await self._finish_calls()

    async def _doubt(self, answer: Answer) -> str | None:
        """What to ask about an answer that says more than was done, or leaves out what was asked
        for. It happens now and then: the chat is full of answers like "记好了", and the calls
        that came with them are not to be seen in it."""
        if answer.finish == "length":
            return None
        left_out = self._left_out(answer.text)
        undone = await self._undone(_whole([*self._transcript, answer.as_message()]))
        if undone:
            claims = "\n".join(f"{n}. “{words}”" for n, words in enumerate(undone, 1))
            also = ALSO.format(tools="、".join(left_out)) if left_out else ""
            return SAID.format(claims=claims) + also
        if not left_out:
            return None
        if not any(self._changes(self._transcript)):
            return NOTHING_DONE
        return HALF_DONE.format(tools="、".join(left_out))

    def _left_out(self, answer: str) -> list[str]:
        """The tools of which one was called for by what the user said, and none was used."""
        changed = any(self._changes(self._transcript))
        if not changed and re.search("[？?]", answer):
            return []  # With a question it waits for more.
        for due in dict.fromkeys(t.called_for for t in self._tools.values() if t.called_for):
            names = [name for name, tool in self._tools.items() if tool.called_for is due]
            tried = self._changes(self._transcript, names)
            # Tried in vain it is not forgotten: then only an answer that says otherwise counts.
            said = "" if tried and changed else self._asking.question
            if not any(tried) and due(said, answer):
                return names
        return []

    async def _undone(self, answer: str) -> list[str] | None:
        if not any(tool.changes for tool in self._tools.values()):
            return []
        await self._tell.status("thinking", "正在核对")
        done, failed = [], []
        calls = {
            call["id"]: (tool, call["function"]["arguments"])
            for message in self._transcript
            for call in message.get("tool_calls") or []
            if (tool := self._tools.get(call["function"]["name"])) and tool.changes
        }
        for message in self._transcript:
            if message["role"] == "tool" and message["tool_call_id"] in calls:
                tool, arguments = calls[message["tool_call_id"]]
                result = message["content"]
                deed = {"did": tool.verb, "with": arguments[:DEED], "result": result[:DEED]}
                (failed if FAILED in json.loads(result) else done).append(deed)
        return await self._check(answer, done, failed)

    async def _made_true(self, answer: str, doubt: str) -> str:
        """When nothing more can be made good. What is not so is told by the program."""
        undone = await self._undone(answer)
        if undone is None:
            return _join(answer, UNCHECKED if CLAIMED.search(doubt) else "")
        return _join(answer, _not_so(undone))

    def _changes(self, messages: Messages, names: Collection[str] | None = None) -> list[bool]:
        """The calls that change something, all or those of some tools, and whether each went
        well."""
        changing = {
            call["id"]
            for message in messages
            for call in message.get("tool_calls") or []
            if (tool := self._tools.get(call["function"]["name"])) and tool.changes
            if names is None or tool.name in names
        }
        return [
            FAILED not in json.loads(message["content"])
            for message in messages
            if message["role"] == "tool" and message["tool_call_id"] in changing
        ]

    async def _ask(
        self, messages: Messages, before: str, may_call: bool, unheard: bool = False
    ) -> Answer:
        aloud: Answer | None = None  # Better than none, if there is no other.
        for attempt in range(len(PAUSES) + 1):
            if attempt:
                why = "写乱了，正在重写" if aloud else "模型没有回应，正在重试"
                await self._tell.status("retrying", f"{why}（第 {attempt + 1} 次）")
                await asyncio.sleep(PAUSES[attempt - 1])
            await self._tell.status("thinking", "正在核对" if unheard else "正在思考")
            started, heard = False, ""

            async def on_text(piece: str) -> None:
                nonlocal started, heard
                if unheard:
                    return
                heard += piece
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
                # Once only: it may be something in English that the user asked for.
                if aloud is None and attempt < len(PAUSES) and _aloud(answer.text):
                    aloud = answer
                    if started:
                        await self._tell.text_is(before)
                    continue
                if started and answer.text.strip() != heard.strip():  # Its thoughts were in it.
                    await self._tell.text_is(_join(before, answer.text))
                return answer
            except ModelError as error:
                log.info("model call failed (try %s): %s", attempt + 1, error)
                if started:
                    await self._tell.text_is(before)
                if not error.again or attempt == len(PAUSES):
                    if aloud is None:
                        raise
                    if not unheard:
                        await self._tell.text_is(_join(before, aloud.text))
                    return aloud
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


def _owned_up(reply: str, doubt: str) -> str:
    """What to add when the model agrees that it said something that is not so. If it does not,
    one says this and one says that: then nothing is said."""
    owned_up = OWNED_UP.search(reply)
    if owned_up is None:
        log.info("what was said to be done stays as it is")
        return ""
    claims = dict(CLAIMED.findall(doubt))
    return _not_so([claims[n] for n in re.findall(r"\d+", owned_up[1]) if n in claims])


def _not_so(claims: Sequence[str]) -> str:
    return NOT_SO.format(claims="、".join(f"“{words}”" for words in claims)) if claims else ""


def _is_check(message: dict[str, Any]) -> bool:
    return message["role"] == "system"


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


def _aloud(text: str) -> bool:
    return bool(ALOUD.search(text) and CHINESE.search(text))


def _join(*parts: str) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip())
