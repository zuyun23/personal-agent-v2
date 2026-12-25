"""Asking the model and doing what it asks for, until it has an answer.

    model -> tools -> model -> ... -> answer

Knows neither the database nor the devices: `tell` shows what is going on, `keep` stores it.
So the same loop answers in the chat and in the evals.
"""

import asyncio
import json
import logging
import re
from collections.abc import Collection, Sequence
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
# Words that say something was stored or changed.
_DOES = "记|补|改|设|删|存|停|标|加|清|换|挪|登记|设置|更新|取消|合并|推迟|提前|延后|安排|调整|关"
CLAIM = re.compile(
    rf"(?<!忘)({_DOES})(好|上|下来|下|成|掉|进|到|为|完|住)[^，。！？；\n]{{0,14}}了|"
    "(?<!忘)(记|补|改|删|清|更新|取消|合并|推迟|提前|延后|(?<![雨雪风])停)了|不再?提醒了|"
    rf"已经?(帮你|给你|为你|把.{{1,20}})?({_DOES})|"
    # Without 了 at the end: “我把提醒改到 9 点，到时候叫你”, “定好了：周五 9 点”, “记在待办里了”.
    r"((提醒|闹钟|待办)(时间)?(也|都|就|先|给你|帮你)*(改|调|挪|换|推迟|提前|延|设|定)(到|在|成|为)"
    r"|(^|[，。！\n])(好的?，)?(已经|都|我)?定(好了|了[：:，]|在(?=.{1,16}(提醒|叫)你))"
    # “这个我帮你定成计划了”, “计划建好了”.
    r"|(定|建|立|设|列)(成|好|了|下来)[^，。！？；\n]{0,8}(计划|目标|提醒|任务|清单|待办)"
    r"|(计划|目标|任务|待办)(也|都|就|已经|给你|帮你|我)*(定|建|立|列)(好|成|下来)"
    # “周六的提醒关了”; by itself 关了 is said of shops and lamps.
    r"|(提醒|闹钟|任务|待办)((?!没|以后|之后|自己)[^，。！？；\n]){0,6}(关|撤|设|加|建|挪|换)了"
    r"|[建开]了?一块|记在[^，。！？\n]{1,8}里了)(?![^，。！\n]{0,16}[？?吗])"
)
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
# There may be a receipt, of something else.
UNCHECKED = "（没能核对是不是都做成了。下面的回执里没有的，就是没有做成，再说一次就行。）"
CUT_OFF = "（太长了，写到这里断了。说“继续”，我接着写。）"

# In the result of a call that did not go well.
FAILED = "failed"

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
) -> str:
    """The whole answer. `transcript` is what was done before a restart, and grows."""
    engine = _Engine(model, tools, asking, transcript, tell, keep)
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
            checked = next((n for n, m in enumerate(self._transcript) if _is_check(m)), None)
            tried = [] if checked is None else self._changes(self._transcript[checked:])
            if tried and all(tried):
                return _whole(self._transcript)  # Now it is true.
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
                answer.text = ""
                if not answer.calls or not may_call:
                    return _whole(self._transcript)
            if answer.calls and not may_call:
                # Told to answer, it called all the same. What it said has to do.
                if not _join(before, answer.text):
                    raise ModelError("no answer in the end", again=True)
                answer.calls = []
            if answer.calls:
                self._transcript.append(answer.as_message())
            elif may_call and checked is None and (doubt := self._left_out(answer)):
                log.info("something asked for or said to be done was not done")
                self._transcript += [answer.as_message(), {"role": "system", "content": doubt}]
                await self._keep.answered(answer, self._transcript)
                continue
            await self._keep.answered(answer, self._transcript)
            if not answer.calls:
                whole = _whole([*self._transcript, answer.as_message()])
                return _join(whole, CUT_OFF if answer.finish == "length" else "")
            await self._finish_calls()

    def _left_out(self, answer: Answer) -> str | None:
        """What to ask about an answer that says more than was done. It happens now and then: the
        chat is full of answers like "记好了", and the calls that came with them are not to be
        seen in it."""
        could = any(tool.changes for tool in self._tools.values())
        if not could or answer.finish == "length":
            return None
        called_for = dict.fromkeys(t.called_for for t in self._tools.values() if t.called_for)
        if not any(self._changes(self._transcript)):
            # “好了，周五九点提醒你” is no claim by its words. With a question it waits for more.
            forgot = not re.search("[？?]", answer.text) and any(
                due(self._asking.question, answer.text) for due in called_for
            )
            return NOTHING_DONE if forgot or CLAIM.search(answer.text) else None
        # Of two things asked for in one sentence it did one, and mostly it says both.
        for due in called_for:
            names = [name for name, tool in self._tools.items() if tool.called_for is due]
            tried = self._changes(self._transcript, names)
            # Tried in vain it is not forgotten: then only an answer that says otherwise counts.
            said = "" if tried else self._asking.question
            if not any(tried) and due(said, answer.text):
                return HALF_DONE.format(tools="、".join(names))
        return None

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
