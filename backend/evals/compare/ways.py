"""The ways to remember. Each gets the same talks and brings up something for a question."""

import json
import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from functools import partial
from typing import Protocol, runtime_checkable
from uuid import NAMESPACE_OID, UUID, uuid4, uuid5

from sqlalchemy import select

from app import areas
from app.accounts import service
from app.chat import meant
from app.chat.models import MESSAGE_SEQ, Message, Turn
from app.chat.search import Search, search
from app.core import clock
from app.core.config import Settings
from app.core.db import Database
from app.core.hub import Hub
from app.domains.memory import keeper, notes
from app.domains.memory.finding import Finder, by_words
from app.domains.memory.models import Reading
from app.kernel.domain import Asking, Chore, Kit, agenda, briefs
from app.llm.meanings import Meanings
from app.llm.model import Model, ModelError
from evals.compare.world import Person, Question, Talk, sittings

# Characters. What is put next to the question, what one search brings, and how many of those:
# the same for all. It is what the app takes when its notes are full and twelve old messages are
# found. The app cuts neither, so neither is cut here; `score` shows how much each really took.
FIRST, EACH, SEARCHES = 7200, 4500, 2
# What the notes say of the search, which is left out where there is none.
LOOK = "对方问起、这里又没有的，先查以前的对话，不要说没提过。"

AT_MOST = 12  # Tries to read one piece. The app gives up sooner by itself.
log = logging.getLogger(__name__)

type Embed = Callable[[Sequence[str]], list[list[float]]]


class Way(Protocol):
    name: str
    # Whether the model may look for more.
    searches: bool

    async def keep(self, talks: Sequence[Talk]) -> None: ...

    async def brief(self, question: Question, at: datetime) -> str: ...

    async def find(self, words: str, at: datetime) -> str: ...


@runtime_checkable
class Closes(Protocol):
    def close(self) -> None: ...


def fitting(pieces: Sequence[str], room: int) -> list[str]:
    found = []
    for piece in pieces:
        room -= len(piece) + 1
        if room < 0:
            break
        found.append(piece)
    return found


class _Plain:
    searches = False

    async def find(self, words: str, at: datetime) -> str:
        raise AssertionError("has no search")


class Recent(_Plain):
    """The end of the talks, with the room the others get with all their searches."""

    name = "recent"

    async def keep(self, talks: Sequence[Talk]) -> None:
        self._talks = [talk.text for talk in talks]

    async def brief(self, question: Question, at: datetime) -> str:
        return "\n\n".join(fitting(self._talks[::-1], FIRST + SEARCHES * EACH)[::-1])


class Everything(_Plain):
    """All of the talks. Not a rival, only to see what can be reached that way."""

    name = "all"

    async def keep(self, talks: Sequence[Talk]) -> None:
        self._talks = "\n\n".join(talk.text for talk in talks)

    async def brief(self, question: Question, at: datetime) -> str:
        return self._talks


class Told(_Plain):
    """The facts themselves. Who is wrong here was asked a bad question."""

    name = "told"

    def __init__(self, person: Person) -> None:
        self._person = person

    async def keep(self, talks: Sequence[Talk]) -> None: ...

    async def brief(self, question: Question, at: datetime) -> str:
        return "\n".join(self._person.known(question)) or "没有找到有关的内容。"


class Pieces:
    """Plain retrieval: each question with its answer is a piece, found by what it means."""

    name, searches = "pieces", True
    LONGEST = 500  # What is longer is cut, with a little of the one before in each.
    AGAIN = 80

    def __init__(self, embed: Embed) -> None:
        self._embed = embed

    async def keep(self, talks: Sequence[Talk]) -> None:
        self._texts = []
        for talk in talks:
            step = self.LONGEST - self.AGAIN
            text = talk.text
            self._texts.append(text[: self.LONGEST])
            for start in range(step, len(text) - self.AGAIN, step):
                self._texts.append(f"［{talk.at:%Y-%m-%d}］……{text[start : start + self.LONGEST]}")
        self._vectors = self._embed(self._texts)

    def _closest(self, words: str, room: int) -> str:
        [asked] = self._embed([words])
        near = [sum(a * b for a, b in zip(asked, v, strict=True)) for v in self._vectors]
        order = sorted(range(len(near)), key=lambda i: near[i], reverse=True)
        return "\n\n".join(fitting([self._texts[i] for i in order], room))

    async def brief(self, question: Question, at: datetime) -> str:
        return self._closest(question.ask, FIRST)

    async def find(self, words: str, at: datetime) -> str:
        return self._closest(words, EACH)


class Ours:
    """The app's own code: its background work reads the talks as if they had been in the app.
    Only the talks themselves are given, so that all ways remember the same ones."""

    def __init__(
        self,
        db: Database,
        model: Model,
        settings: Settings,
        person: Person,
        chat: bool,
        find: Finder = by_words,
        meanings: Meanings | None = None,
    ) -> None:
        # With the search in old talks, as in the app, or by words only, as it was before; or the
        # notes alone, to see what they do.
        self.name = ("ours" if meanings else "ours-words") if chat else "notes"
        self.searches, self._meanings = chat, meanings
        self._db, self._person, self._find = db, person, find
        domains = areas.everything(settings)
        kit = Kit(db, Hub(), model, partial(briefs, domains), partial(agenda, domains))
        self._keep_notes = keeper.chores(kit)[0]
        self._means = meant.chores(kit, meanings)[0] if meanings else None

    async def keep(self, talks: Sequence[Talk]) -> None:
        """Goes on where it was stopped."""
        with self._db.begin() as session:
            name = self._person.id
            user = service.find(session, name) or service.add_user(
                session, name, self._person.timezone
            )
            self._user = user.id
        for sitting in sittings(talks):
            for first in range(0, len(sitting), keeper.MANY):
                some = sitting[first : first + keeper.MANY]
                self._store(some)
                # After a stop: what was read then is not read again, least of all at another time.
                if not self._unread(some[-1]):
                    continue
                with clock.moved_to(some[-1].at + timedelta(minutes=5)):
                    await self._read()
        # As after some minutes in the app.
        while self._means and self._due(self._means):
            await self._means.do("talks")

    def _due(self, chore: Chore) -> bool:
        with self._db.begin() as session:
            return bool(chore.find(session, clock.now()))

    async def _read(self) -> None:
        """Like the loop of the app: what fails is tried again, until the app passes it over."""
        for _ in range(AT_MOST):
            if not self._waits():
                return
            try:
                await self._keep_notes.do(self._user)
            except ModelError as error:
                if not error.its_own:
                    raise
            except Exception as error:
                log.warning("reading failed: %s", type(error).__name__)
        raise RuntimeError("the talks are not read, and not passed over either")

    def _unread(self, talk: Talk) -> bool:
        with self._db.begin() as session:
            asked = select(Message.id).where(Message.client_id == self._name(talk))
            number = session.scalar(
                select(Turn.closed_seq).where(Turn.question_id == asked.scalar_subquery())
            )
            reading = session.get(Reading, self._user)
            return reading is None or number > reading.exchange

    def _name(self, talk: Talk) -> UUID:
        return uuid5(NAMESPACE_OID, f"{self._user} {talk.id}")

    def _waits(self) -> bool:
        with self._db.begin() as session:
            return self._user in self._keep_notes.find(session, clock.now())

    def _store(self, talks: Sequence[Talk]) -> None:
        with self._db.begin() as session:
            for talk in talks:
                same = self._name(talk)
                if session.scalar(select(Message.id).where(Message.client_id == same)):
                    continue
                draw = lambda: session.scalar(select(MESSAGE_SEQ.next_value()))  # noqa: E731
                place = draw()
                both = []
                for role, text in (("user", talk.user), ("assistant", talk.assistant)):
                    both.append(
                        Message(
                            id=uuid4(),
                            seq=place if role == "user" else draw(),
                            place=place,
                            user_id=self._user,
                            role=role,
                            text=text,
                            client_id=same if role == "user" else None,
                            created_at=talk.at,
                        )
                    )
                session.add_all(both)
                session.flush()
                session.add(
                    Turn(
                        user_id=self._user,
                        question_id=both[0].id,
                        answer_id=both[1].id,
                        status="done",
                        closed_seq=draw(),
                        created_at=talk.at,
                        finished_at=talk.at,
                    )
                )

    def _asking(self, at: datetime, question: str = "") -> Asking:
        return Asking(self._user, self._person.timezone, at, question=question)

    async def brief(self, question: Question, at: datetime) -> str:
        with self._db.begin() as session, clock.moved_to(at):
            text = notes.brief(session, self._asking(at, question.ask), self._find)
        return text if self.searches else text.replace(LOOK, "")

    async def find(self, words: str, at: datetime) -> str:
        wanted = [word for word in words.replace("，", " ").replace("、", " ").split() if word][:6]
        if not wanted:
            return "要写至少一个词。"
        with self._db.begin() as session, clock.moved_to(at):
            data = search(session, self._asking(at), Search(words=wanted), self._meanings).data
        said = [json.dumps(one, ensure_ascii=False) for one in data["found"]]
        if close := data.get("close"):
            said.append("［没有对上词，只是意思最近的，也可能毫不相干］")
            said += [json.dumps(one, ensure_ascii=False) for one in close]
        return "\n".join(said)
