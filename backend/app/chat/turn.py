"""One turn: what the model gets to read, and where everything it does is stored and shown.

What the user sees along the way comes from here, from what was actually done, never from
what the model says it did.
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.chat import context, engine, pictures, store
from app.chat.claims import Checker
from app.chat.events import Teller
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.hub import Hub
from app.kernel import changes
from app.kernel.domain import Asking, Domain, Result, Tool, briefs, by_hand
from app.llm.model import Answer, Model, ModelError, ToolCall

log = logging.getLogger(__name__)

# Before trying again to store that a turn failed.
STORE_PAUSE = 5.0


class Turn:
    def __init__(
        self, db: Database, hub: Hub, model: Model, domains: Sequence[Domain], work: store.Work
    ) -> None:
        self._db, self._model, self._work, self._domains = db, model, work, domains
        self._tools = [tool for domain in domains for tool in domain.tools]
        self._tools.append(pictures.tool(db, model))
        self._asking = Asking(
            work.user_id, work.timezone, work.question.at, work.turn_id, work.question.text
        )
        self._tell = Teller(db, hub, work.turn_id, work.last_event)
        self._transcript = list(work.transcript)
        self._steps = list(work.steps)
        self._usage = list(work.usage)

    async def run(self) -> None:
        """Always ends the turn, as done or as failed, unless the server is stopping or another
        one has taken it over."""
        try:
            await self._answer()
        except store.TakenOver:
            log.warning("turn %s goes on elsewhere", self._work.turn_id)
        except ModelError as error:
            log.warning("turn %s failed: %s", self._work.turn_id, error)
            away = error.again or error.back_in is not None
            await self._fail(
                "model" if away else "refused", start_over=not away, back_in=error.back_in
            )
        except Exception:
            log.exception("turn %s failed", self._work.turn_id)
            await self._fail("internal", start_over=False)

    async def _answer(self) -> None:
        await self._tell.status("preparing", "正在看之前的对话")
        if self._work.last_event:
            # Cut off by a restart: what was shown of an unfinished piece is written anew.
            await self._tell.text_is(engine.said(self._transcript))
        if self._work.with_pictures:
            await self._tell.status("pictures", "正在看图片")
            sent = await pictures.read_in_time(self._db, self._work.with_pictures)
            question = replace(self._work.question, pictures=tuple(map(pictures.words, sent)))
            self._work = replace(self._work, question=question)
        # Refused the last time, with some of it done: nothing is done twice, only told.
        tools = [] if self._work.already_done else self._tools
        if self._work.unasked:
            tools = [tool for tool in tools if not tool.changes]
        known = await self._db.run(self._known)
        question = self._work.question
        said = "\n".join((question.text, *question.pictures))
        before = [line.text for line in self._work.earlier if line.role == "assistant"][-1:]
        checker = Checker(self._model, said, "".join(before), known)
        opening = context.messages(
            self._work,
            [tool.verb for tool in tools],
            [domain.guide for domain in self._domains if domain.guide],
            known,
        )
        try:
            answer = await engine.run(
                self._model,
                tools,
                self._asking,
                opening,
                self._transcript,
                self._tell,
                self,
                checker.undone,
            )
        except ModelError:
            if not self._work.already_done:
                raise
            answer = _only_done(self._work.already_done)
        await self._done(answer)

    def _known(self, session: Session) -> str:
        parts = (briefs, by_hand)
        return "\n\n".join(filter(None, (p(self._domains, session, self._asking) for p in parts)))

    async def answered(self, answer: Answer, transcript: list[dict[str, Any]]) -> None:
        self._usage.append(answer.usage)
        await self._db.run(lambda s: self._save(s, transcript, self._steps))

    async def settle(
        self,
        call: ToolCall,
        tool: Tool | None,
        arguments: BaseModel | None,
        result: Result | None,
        transcript: list[dict[str, Any]],
    ) -> dict[str, Any]:
        def store_it(session: Session, result: Result | None):
            if result is None:
                lock_user(session, self._work.user_id)
                result = tool.work(session, self._asking, arguments)
            message = engine.tool_message(call, result)
            step = None if tool is None else _step(call.id, tool, arguments, result)
            if step is not None:
                step["receipts"] = changes.made_in(session)
            steps = self._steps if step is None else [*self._steps, step]
            self._save(session, [*transcript, message], steps)
            return message, steps, step

        try:
            stored = await self._db.run(lambda s: store_it(s, result))
        except Exception as error:
            if result is not None or isinstance(error, store.TakenOver):
                raise
            if isinstance(error, NotDone):
                failure = Result({"error": f"没有做成：{error}"}, ok=False, note=str(error))
            else:
                log.exception("tool %s failed", tool.name)
                failure = Result({"error": "没有成功，原因不明"}, ok=False, note="没有成功")
            stored = await self._db.run(lambda s: store_it(s, failure))
        message, self._steps, step = stored
        if step is not None:
            await self._tell.step(step)
        return message

    def _save(self, session: Session, transcript: list[dict], steps: list[dict]) -> None:
        store.save_progress(session, self._work, transcript, steps, self._usage)

    async def _done(self, text: str) -> None:
        seq = self._tell.next_seq()
        await self._db.run(lambda s: store.finish(s, self._work, seq, text))
        self._tell.tell()

    async def _fail(
        self, error: str, *, start_over: bool, back_in: timedelta | None = None
    ) -> None:
        seq = self._tell.next_seq()
        while True:
            try:
                await self._db.run(
                    lambda s: store.fail(
                        s, self._work, seq, error, start_over=start_over, back_in=back_in
                    )
                )
                break
            except Exception:
                # Left as it is, the turn would look as if it were still going on.
                log.exception("could not store that turn %s failed", self._work.turn_id)
                await asyncio.sleep(STORE_PAUSE)
        self._tell.tell()


def _step(id: str, tool: Tool, arguments: BaseModel, result: Result) -> dict[str, Any]:
    return {
        "id": id,
        "verb": tool.verb,
        "about": result.about or tool.about(arguments),
        "ok": result.ok,
        "note": result.note,
        "links": [{"title": link.title, "url": link.url} for link in result.links],
    }


def _only_done(done: Sequence[str]) -> str:
    return "\n".join(["这些已经做好了：", *(f"- {text}" for text in done), "", "其余的没有做成。"])
