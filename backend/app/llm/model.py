"""One streamed call to the model, over the OpenAI chat-completions protocol."""

import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol
from uuid import uuid4

import httpx

log = logging.getLogger(__name__)

CLIENT_NAME = "personal-agent/0.1"
CONNECT_SECONDS = 10
# The longest wait for the next piece. Thinking is streamed too, so silence means trouble.
SILENCE_SECONDS = 45
MAX_BYTES = 8_000_000
# Told to wait longer than this, something is used up. Less is a busy moment, and tried again.
BUSY_SECONDS = 300

OnPiece = Callable[[str], Awaitable[None]]


# The marks the model writes a call with, which the provider should have turned into one. They
# come through when it calls though it may not. No reader is to see them.
_INNER = re.compile(r"<｜[^｜\n]{0,24}｜")
# Now and then it thinks once more in the middle of the answer, and starts anew after this mark.
# Between backquotes somebody only talks about it.
_THOUGHT = re.compile(r"^.*(?<!`)</think>(?!`)", re.DOTALL)


class ModelError(Exception):
    """The call failed. `again` says whether the same call may work if repeated right away.

    `its_own` says whose fault it may be: of what was asked, or, when false, of a model that is
    away. Work in the background counts the first kind and gives up after a few; the second
    kind it waits out, however long that takes.

    `back_in` is for how long the provider takes no more, when it says so: what was paid for is
    used up. Until then it is no use to ask."""

    def __init__(
        self,
        reason: str,
        *,
        again: bool,
        its_own: bool = False,
        back_in: timedelta | None = None,
    ) -> None:
        super().__init__(reason)
        self.again, self.its_own, self.back_in = again, its_own, back_in


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class Answer:
    text: str = ""
    thinking: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    finish: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    def as_message(self) -> dict[str, Any]:
        """The answer as the protocol wants it back in the next call of the same turn."""
        message: dict[str, Any] = {"role": "assistant", "content": self.text}
        if self.thinking:
            message["reasoning_content"] = self.thinking
        if self.calls:
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in self.calls
            ]
        return message


class Model(Protocol):
    async def stream(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] = (),
        *,
        may_call: bool = True,
        on_text: OnPiece | None = None,
        as_json: bool = False,
        think: bool = True,
        purpose: str,
    ) -> Answer: ...


class HttpModel:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        effort: str | None = None,
        max_tokens: int = 8192,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._model, self._effort, self._max_tokens = model, effort, max_tokens
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": CLIENT_NAME,
                # Some gateways keep one session on one machine, where its prompt is cached.
                "x-opencode-session": str(uuid4()),
            },
            timeout=httpx.Timeout(SILENCE_SECONDS, connect=CONNECT_SECONDS),
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def stream(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] = (),
        *,
        may_call: bool = True,
        on_text: OnPiece | None = None,
        as_json: bool = False,
        think: bool = True,
        purpose: str,
    ) -> Answer:
        """`purpose` is for the log: it has to show what the calls are spent on."""
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": list(messages),
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": self._max_tokens,
            "thinking": {"type": "enabled" if think else "disabled"},
        }
        if self._effort and think:
            payload["reasoning_effort"] = self._effort
        if tools:
            payload["tools"] = [{"type": "function", "function": tool} for tool in tools]
            payload["tool_choice"] = "auto" if may_call else "none"
        if as_json:
            payload["response_format"] = {"type": "json_object"}
        reader, started = _Reader(on_text), time.monotonic()
        try:
            async with self._http.stream("POST", "chat/completions", json=payload) as response:
                if response.status_code != 200:
                    await response.aread()
                    code, back_in = response.status_code, _back_in(response)
                    raise ModelError(
                        f"HTTP {code}" + (f", back in {back_in}" if back_in else ""),
                        again=back_in is None and (code in (408, 409, 429) or code >= 500),
                        its_own=code in (400, 413, 422),
                        back_in=back_in,
                    )
                async for line in response.aiter_lines():
                    await reader.line(line)
        except httpx.HTTPError as error:
            raise ModelError(type(error).__name__, again=True) from None
        answer = reader.answer()
        used = answer.usage
        log.info(
            "asked the model: %s, %.1f s, %s tokens in, %s out",
            purpose,
            time.monotonic() - started,
            used.get("prompt_tokens"),
            used.get("completion_tokens"),
        )
        return answer


def _back_in(response: httpx.Response) -> timedelta | None:
    said = response.headers.get("retry-after", "")
    # Also said as a date, which nobody has been seen to do here. Longer than months is no answer.
    seconds = int(said) if re.fullmatch(r"[0-9]{1,7}", said) else 0
    used_up = response.status_code == 429 and seconds > BUSY_SECONDS
    return timedelta(seconds=seconds) if used_up else None


class _Reader:
    """Puts the pieces of a streamed answer back together."""

    def __init__(self, on_text: OnPiece | None) -> None:
        self._on_text = on_text
        self._parts: dict[str, list[str]] = {"content": [], "reasoning_content": []}
        self._calls: dict[int, list[str]] = {}  # index -> [id, name, arguments]
        self._finish: str | None = None
        self._usage: dict[str, Any] = {}
        self._size = 0

    async def line(self, line: str) -> None:
        self._size += len(line)
        if self._size > MAX_BYTES:
            raise ModelError("answer too long", again=False, its_own=True)
        if not line.startswith("data:"):
            return
        data = line[5:].strip()
        if not data or data == "[DONE]":
            return
        try:
            chunk = json.loads(data)
            if chunk.get("error"):
                raise ModelError("the stream reported an error", again=True)
            self._usage = chunk.get("usage") or self._usage
            choices = chunk.get("choices") or []
            choice = choices[0] if choices else {}
            self._finish = choice.get("finish_reason") or self._finish
            delta = choice.get("delta") or {}
            for index, piece in enumerate(delta.get("tool_calls") or []):
                call = self._calls.setdefault(piece.get("index", index), ["", "", ""])
                function = piece.get("function") or {}
                call[0] = call[0] or piece.get("id") or ""
                call[1] += function.get("name") or ""
                call[2] += function.get("arguments") or ""
            pieces = [(kind, delta.get(kind)) for kind in self._parts]
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ModelError("unreadable stream", again=True) from None
        for kind, piece in pieces:
            if isinstance(piece, str) and piece:
                self._parts[kind].append(piece)
                if kind == "content" and self._on_text:
                    await self._on_text(piece)

    def answer(self) -> Answer:
        # A stream cut short never says why it finished.
        if self._finish is None:
            raise ModelError("the stream stopped early", again=True)
        text = "".join(self._parts["content"])
        thinking = "".join(self._parts["reasoning_content"])
        if thought := _THOUGHT.match(text):
            thinking, text = thinking + thought[0], text[thought.end() :].lstrip()
        calls = [
            ToolCall(call[0] or f"call_{index}", call[1], call[2])
            for index, call in sorted(self._calls.items())
            if call[1]
        ]
        if not text.strip() and not calls:
            raise ModelError("empty answer", again=True, its_own=True)
        if _INNER.search(text):
            raise ModelError("calls written as text", again=True, its_own=True)
        return Answer(text, thinking, calls, self._finish, self._usage)
