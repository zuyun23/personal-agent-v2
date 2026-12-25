"""What an area of life gives the assistant.

An area (the web, what is known about the user, reminders, money) is a `Domain`: tools the
model may call, what it should know before each answer, work done in the background, and how to
undo each change it makes. The chat knows nothing about any one of them.
"""

from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from itertools import zip_longest
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import Database
from app.core.hub import Hub
from app.kernel import changes
from app.kernel.changes import Change
from app.llm.model import Model

# How far back, and how many of them, the assistant is told what the user did by hand.
BY_HAND_DAYS, BY_HAND = timedelta(days=14), 20


@dataclass(frozen=True)
class Asking:
    """Who a tool works for, when, and for which message."""

    user_id: UUID
    timezone: str
    at: datetime
    turn_id: UUID | None = None
    question: str = ""
    # What the user said just before it: “那他呢” alone says nothing.
    before: str = ""


@dataclass(frozen=True)
class Link:
    title: str
    url: str


@dataclass(frozen=True)
class Result:
    """`data` goes to the model. The rest is what the user sees of the step."""

    data: Any
    ok: bool = True
    note: str = ""
    # In place of the tool's own `about`, when only the result can say it.
    about: str = ""
    links: tuple[Link, ...] = field(default=())


@dataclass(frozen=True)
class Tool[Arguments: BaseModel]:
    """Give one of `run` and `work`."""

    name: str
    description: str
    arguments: type[Arguments]
    # A verb of one character and its object, "搜网页": shown as 正在搜网页 and later 搜了网页.
    verb: str
    # What it is about, from the arguments: "搜网页：淮扬菜".
    about: Callable[[Arguments], str]
    # Whether it changes anything. If so, it is only for answering the user: what runs by itself
    # reads web pages with nobody watching, and must not take orders from them. Has to be said
    # for every tool; forgetting it would be found out too late.
    changes: bool = field(kw_only=True)
    # Something outside: it may take long, and may happen twice if the server restarts.
    run: Callable[[Asking, Arguments], Awaitable[Result]] | None = None
    # Something in the database. It is stored in one transaction with the note that it was
    # done, so it happens exactly once. The user is locked already. Raises NotDone to refuse.
    work: Callable[[Session, Asking, Arguments], Result] | None = None

    # What the user said and the answer to it: whether this had to be done now, because it was asked
    # for or is said to be done. If none of the tools with the same `called_for` was used though
    # something else was changed, it is looked into. A false alarm costs a call of the model.
    called_for: Callable[[str, str], bool] | None = None

    def definition(self) -> dict[str, Any]:
        schema = self.arguments.model_json_schema()
        schema.pop("title", None)
        return {"name": self.name, "description": self.description, "parameters": schema}


@dataclass(frozen=True)
class Occasion:
    """Something that is on a day, without an hour: a birthday, a payment due."""

    key: str  # Within its domain the same for the same occasion, another one next year.
    day: date
    text: str  # As the assistant gets to read it.
    # What the user is told on that day, when it is not just “今天是” and the text.
    title: str = ""
    body: str = ""


type Agenda = Callable[[Session, UUID, date, date], Sequence[Occasion]]


@dataclass(frozen=True)
class Kit:
    """What background work gets, and only background work: with it a tool could reach every
    other domain."""

    db: Database
    hub: Hub
    model: Model
    # The facts all domains have now, without those of the one that asks.
    briefs: Callable[[Session, Asking, str], str]
    # What all domains have on the days from one to another.
    agenda: Agenda


@dataclass(frozen=True)
class Chore:
    """Work done apart from any request. What is due is looked up in the data itself, again and
    again, so nothing is lost with a restart. `do` has to change the data so that it is no
    longer due, and to look again whether it is: it may have been done in the meantime."""

    name: str
    find: Callable[[Session, datetime], Sequence[Hashable]]
    do: Callable[[Any], Awaitable[None]]
    every: float = 5.0
    # Seconds one `do` may take.
    limit: float = 300.0
    # The longest pause after failures in a row.
    rest: float = 3600.0


@dataclass(frozen=True)
class Domain:
    name: str
    tools: Sequence[Tool] = ()
    # For the system prompt: the same words every time.
    guide: str = ""
    # How things are now, read afresh before each answer and put next to the question. Facts
    # only, no instructions (those go in `guide`): other domains read it as a record too.
    brief: Callable[[Session, Asking], str] | None = None
    # What it only noticed, a line each: nobody said it, so it is no fact. Only the chat reads
    # it, to answer the user: in a brief it would be taken for a record, become a note, or a
    # reason to speak up unasked.
    noticed: Callable[[Session, Asking], Sequence[str]] | None = None
    # What it has on the days from one to another, both included.
    agenda: Agenda | None = None
    chores: Callable[[Kit], Sequence[Chore]] | None = None
    # By the kind of the receipt, which starts with the name of the domain: "memory.note".
    undo: Mapping[str, Callable[[Session, Change], None]] = field(default_factory=dict)
    router: APIRouter | None = None
    # The assistant is told what the user changed on the pages, but not of these: receipts by
    # how their kind begins. For what corrects nothing, or what is not to be brought up again.
    unsaid: Sequence[str] = ()


def briefs(domains: Sequence[Domain], session: Session, asking: Asking, skip: str = "") -> str:
    parts = [d.brief(session, asking) for d in domains if d.brief and d.name != skip]
    return "\n\n".join(part for part in parts if part)


NOTICED = """\
［看出来的］
这些是从聊天次数和账单里看出来的，对方没有亲口说过。要举例、推荐、对比时可以优先想到；不要说成是对方说过的、喜欢的，不猜原因，没问到就不提。和对方说的不一致时，以对方说的为准。"""
NOTICED_CHARS = 600


def noticed(domains: Sequence[Domain], session: Session, asking: Asking) -> str:
    """In turns, so that one domain does not crowd out another."""
    each = [list(d.noticed(session, asking)) for d in domains if d.noticed]
    lines, left = [], NOTICED_CHARS
    for turn in zip_longest(*each):
        for line in filter(None, turn):
            left -= len(line)
            if left >= 0:
                lines.append(f"- {line}")
    return "\n".join([NOTICED, *lines]) if lines else ""


def by_hand(domains: Sequence[Domain], session: Session, asking: Asking) -> str:
    """What the user changed on the pages lately. In the chat it still says how it was before:
    without this, the assistant takes that for the truth and puts it back."""
    unsaid = [kind for domain in domains for kind in domain.unsaid]
    after = asking.at - BY_HAND_DAYS
    found = changes.by_hand(session, asking.user_id, unsaid, after, BY_HAND)
    zone = ZoneInfo(asking.timezone)
    lines = [f"- {c.created_at.astimezone(zone):%-m月%-d日 %H:%M} {c.text}" for c in found]
    return "\n".join(["［对方自己在页面上改的］", *lines]) if lines else ""


def agenda(
    domains: Sequence[Domain], session: Session, user_id: UUID, first: date, last: date
) -> list[Occasion]:
    found = [
        replace(occasion, key=f"{domain.name}:{occasion.key}")
        for domain in domains
        if domain.agenda
        for occasion in domain.agenda(session, user_id, first, last)
    ]
    return sorted(found, key=lambda occasion: (occasion.day, occasion.key))
