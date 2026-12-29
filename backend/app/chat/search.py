"""Finding something in the chat that is too long ago to be read along."""

from collections.abc import Collection, Sequence
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Row, Select, case, or_, select
from sqlalchemy.orm import Session

from app.chat import meant
from app.chat.context import PAUSE
from app.chat.models import Message, Picture, Turn
from app.kernel import changes
from app.kernel.domain import Asking, Result, Tool
from app.llm.meanings import Meanings

MOST, MOST_PICTURES, MOST_CLOSE = 12, 4, 6
AROUND = 160


class Search(BaseModel):
    words: list[str] = Field(
        min_length=1,
        max_length=6,
        description="可能出现在原话里的词，每个尽量短；同一个意思可以写几种说法",
    )
    after: date | None = Field(None, description="从哪天开始")
    before: date | None = Field(None, description="到哪天为止")


def search(
    session: Session, asking: Asking, wanted: Search, meanings: Meanings | None = None
) -> Result:
    zone = ZoneInfo(asking.timezone)
    words = [word.strip() for word in wanted.words if word.strip()]
    if not words:
        return Result({"error": "要写至少一个词"}, ok=False)

    # The question itself holds the words too.
    when = [Message.created_at < asking.at]
    if wanted.after:
        when.append(Message.created_at >= _start(wanted.after, zone))
    if wanted.before:
        when.append(Message.created_at < _start(wanted.before + timedelta(days=1), zone))

    def best(query: Select, text: ColumnElement[str], most: int) -> Sequence[Row]:
        """Those with the most of the words in them, the latest first."""
        has = [case((text.icontains(word, autoescape=True), 1), else_=0) for word in words]
        score = sum(has[1:], has[0])
        query = query.where(Message.user_id == asking.user_id, score > 0, *when)
        return session.execute(query.order_by(score.desc(), Message.seq.desc()).limit(most)).all()

    said = best(select(Message), Message.text, MOST)
    on_pictures = best(
        select(Message, Picture).join(Picture, Picture.message_id == Message.id),
        Picture.text,
        MOST_PICTURES,
    )
    found = [(m, "对方" if m.role == "user" else "你", m.text) for (m,) in said]
    found += [(m, f"对方发的图片 p{p.number} 上", p.text) for m, p in on_pictures]
    close = []
    if meanings:
        # What was said just now is read along anyway, and would leave no room for what is old.
        old = [*when, Message.created_at < asking.at - PAUSE]
        has = {message.id for (message,) in said}
        most = MOST_CLOSE + len(has)
        talks = meant.closest(session, meanings, asking.user_id, " ".join(words), old, most)
        new = [talk for talk in talks if not has.issuperset(one.id for one in talk)]
        # Whole talks: a question says little without its answer.
        close = [
            (message, "对方" if message.role == "user" else "你", message.text)
            for talk in new[:MOST_CLOSE]
            for message in talk
        ]
    later = _later(session, {message.id for message, _, _ in [*found, *close]}, zone)

    def lines(some: Sequence[tuple[Message, str, str]]) -> list[dict[str, Any]]:
        return [
            {
                "who": who,
                "at": f"{message.created_at.astimezone(zone):%Y-%m-%d %H:%M}",
                "text": _around(text, words),
            }
            | later.get(message.id, {})
            for message, who, text in sorted(some, key=lambda one: one[0].seq)
        ]

    data = {"found": lines(found)} | ({"close": lines(close)} if close else {})
    # What is only close is always there, also for what was never said: no success to show.
    return Result(data, note=f"{len(found)} 条" if found else "没有找到原话")


CLOSE = (
    "found 是带着这些词的。close 只是意思最近的几段，每次都有，也可能毫不相干："
    "说的是同一件事才用，不是就当没有提过。前后说法不一样时，以后来的为准。"
)


def _later(
    session: Session, messages: Collection[UUID], zone: ZoneInfo
) -> dict[UUID, dict[str, list[str]]]:
    """What became of the things that were done then: taken back by the user, or changed again.
    The talk itself does not show it, it still says how it was."""
    turns = {
        message: turn.id
        for turn in session.scalars(
            select(Turn).where(or_(Turn.question_id.in_(messages), Turn.answer_id.in_(messages)))
        )
        for message in (turn.question_id, turn.answer_id)
        if message in messages
    }
    ids = list(set(turns.values()))
    receipts, again = changes.of_turns(session, ids), changes.changed_since(session, ids)
    told = {
        turn: {
            "undone_later": [r["text"] for r in receipts.get(turn, ()) if r["undone"]],
            "changed_later": [
                f"{c.created_at.astimezone(zone):%Y-%m-%d} {c.text}" for c in again.get(turn, ())
            ],
        }
        for turn in ids
    }
    return {
        message: {name: texts for name, texts in told[turn].items() if texts}
        for message, turn in turns.items()
    }


def _start(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), zone)


def _around(text: str, words: list[str]) -> str:
    lowered = text.lower()
    places = [place for word in words if (place := lowered.find(word.lower())) >= 0]
    first = max(0, min(places, default=0) - AROUND // 2)
    piece = text[first : first + 2 * AROUND]
    return ("……" if first else "") + piece + ("……" if first + len(piece) < len(text) else "")


def tool(meanings: Meanings | None = None) -> Tool:
    return Tool(
        "search_chat",
        "在你们以前的对话里找原话，也找对方发过的图里的字。最近的对话你已经看得到，不用查。"
        + (CLOSE if meanings else "")
        + "undone_later 是当时改了、后来被对方撤销的：那次改动不算数，之前是怎样就是怎样。"
        "changed_later 是当时那件事后来又改过：以它为准，不要照原话说。",
        Search,
        "查对话",
        lambda wanted: "、".join(wanted.words),
        changes=False,
        work=partial(search, meanings=meanings),
    )
