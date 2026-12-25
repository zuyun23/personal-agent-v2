"""Mem0, the open-source version, as it comes, with what it needs to have a fair chance here:

- the model, the vectors and the room are those of the other ways;
- the talks are dated as they were, where it would take the time of the computer;
- it is told to keep the language of the user, by a switch of its own that nothing turns on;
- it looks for words, too, with Chinese ones made of two characters each. As it comes it does so
  only with other packages, and those know English. `mem0-plain` goes without, by what it found
  for the other, so that the talks are not read twice.

It tells its makers of its use unless told not to, before it is loaded."""

import asyncio
import json
import os
import zlib
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from app.domains.memory.finding import pieces
from app.llm.model import Model, ModelError
from evals.compare.ways import EACH, FIRST, Embed, fitting
from evals.compare.world import Person, Question, Talk, sittings

SIZE = 512  # Of a vector.
AT_ONCE = 8  # Talks, as with the app.
MOST = 200


def words(text: str) -> str:
    return " ".join(piece for piece in pieces(text) if len(piece) > 1)


class _Words:
    """What it expects of the package that weighs words: BM25, with its usual numbers."""

    def embed(self, texts: Sequence[str]) -> list[Any]:
        import numpy

        found = []
        for text in texts:
            count = Counter(text.split())
            long = 1.2 * (0.25 + 0.75 * sum(count.values()) / 256)
            weights = {zlib.crc32(w.encode()): n * 2.2 / (n + long) for w, n in count.items()}
            found.append(
                SimpleNamespace(
                    indices=numpy.array(list(weights), dtype=numpy.int64),
                    values=numpy.array(list(weights.values()), dtype=float),
                )
            )
        return found


class _Vectors:
    def __init__(self, embed: Embed) -> None:
        self._embed = embed

    def embed(self, text: str, action: str | None = None) -> list[float]:
        return self._embed([text])[0]

    def embed_batch(self, texts: Sequence[str], action: str = "add") -> list[list[float]]:
        return self._embed(texts)


class _Asks:
    """Its questions to the model, through the one that counts what is spent."""

    def __init__(self, model: Model, loop: asyncio.AbstractEventLoop) -> None:
        self._model, self._loop = model, loop
        self.config = SimpleNamespace(model="")

    def generate_response(self, messages: Any, **more: Any) -> str:
        asked = self._model.stream(
            messages, as_json=bool(more.get("response_format")), purpose="mem0"
        )
        return asyncio.run_coroutine_threadsafe(asked, self._loop).result().text


class Mem0:
    searches = True

    def __init__(
        self, model: Model, embed: Embed, person: Person, home: Path, *, plain: bool = False
    ) -> None:
        home.mkdir(parents=True, exist_ok=True)
        os.environ["MEM0_TELEMETRY"] = "False"
        os.environ["MEM0_DIR"] = str(home)
        os.environ.pop("OPENROUTER_API_KEY", None)
        from mem0.memory import main, telemetry

        if telemetry.MEM0_TELEMETRY:
            raise RuntimeError("mem0 would tell its makers")
        self.name = "mem0-plain" if plain else "mem0"
        self._main, self._person, self._model, self._embed = main, person, model, embed
        self._home, self._plain = home, plain
        self._zone = ZoneInfo(person.timezone)
        self._made: Any = None

    def _memory(self) -> Any:
        """Opened late and closed again: only one at a time may have the files."""
        if self._made is None:
            nobody = {"api_key": "none", "openai_base_url": "http://127.0.0.1:9"}
            store = {"path": str(self._home / "store"), "embedding_model_dims": SIZE}
            self._made = self._main.Memory.from_config(
                {
                    "llm": {"provider": "openai", "config": nobody},
                    "embedder": {"provider": "openai", "config": nobody},
                    "vector_store": {"provider": "qdrant", "config": store | {"on_disk": True}},
                    "history_db_path": str(self._home / "history.db"),
                }
            )
            self._made.embedding_model = _Vectors(self._embed)
            self._made.llm = _Asks(self._model, asyncio.get_running_loop())
            self._made.vector_store._bm25_encoder = _Words()
            if self._plain:
                self._made.vector_store.keyword_search = lambda **_: None
        return self._made

    def close(self) -> None:
        if self._made is not None:
            self._made.close()
            self._made.vector_store.client.close()
            self._made = None

    async def keep(self, talks: Sequence[Talk]) -> None:
        """Goes on where it was stopped."""
        done = self._home / "read.json"
        read = json.loads(done.read_text()) if done.exists() else []
        for sitting in sittings(talks):
            for first in range(0, len(sitting), AT_ONCE):
                some = sitting[first : first + AT_ONCE]
                if some[-1].id in read:
                    continue
                if self._plain:
                    raise RuntimeError("mem0-plain goes by what mem0 has read: run that first")
                await self._read(some)
                read.append(some[-1].id)
                done.write_text(json.dumps(read))

    async def _read(self, talks: Sequence[Talk]) -> None:
        memory, day = self._memory(), talks[-1].at.date().isoformat()
        messages = [
            {"role": role, "content": text}
            for talk in talks
            for role, text in (("user", talk.user), ("assistant", talk.assistant))
        ]
        ask = _PROMPT or self._main.generate_additive_extraction_prompt
        globals()["_PROMPT"] = ask
        self._main.generate_additive_extraction_prompt = partial(
            ask, current_date=day, timestamp=day, use_input_language=True
        )
        self._main.lemmatize_for_bm25 = words
        try:
            await asyncio.to_thread(
                memory.add,
                messages,
                user_id=self._person.id,
                metadata={"created_at": talks[-1].at.isoformat()},
            )
        except Exception as error:
            # It wraps what the model said in an error of its own.
            if isinstance(error.__cause__, ModelError):
                raise error.__cause__ from None
            raise

    async def _look(self, asked: str, room: int) -> str:
        self._main.lemmatize_for_bm25 = words
        found = await asyncio.to_thread(
            self._memory().search, asked, filters={"user_id": self._person.id}, top_k=MOST
        )
        lines = [
            f"- {one['memory']}（{self._day(one['created_at'])}记的）" for one in found["results"]
        ]
        return "\n".join(fitting(lines, room))

    def _day(self, at: str) -> str:
        return f"{datetime.fromisoformat(at).astimezone(self._zone):%Y-%m-%d}"

    async def brief(self, question: Question, at: datetime) -> str:
        return await self._look(question.ask, FIRST)

    async def find(self, words: str, at: datetime) -> str:
        return await self._look(words, EACH)


_PROMPT: Any = None
