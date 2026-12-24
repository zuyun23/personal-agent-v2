"""Finding something in the chat that is too long ago to be read along."""

from collections.abc import Collection, Sequence
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Row, Select, case, or_, select
from sqlalchemy.orm import Session

from app.chat.models import Message, Picture, Turn
from app.kernel import changes
from app.kernel.domain import Asking, Result, Tool

MOST, MOST_PICTURES = 12, 4
AROUND = 160


class Search(BaseModel):
    words: list[str] = Field(
        min_length=1,
        max_length=6,
        description="可能出现在原话里的词，每个尽量短；同一个意思可以写几种说法",
    )
    after: date | None = Field(None, description="从哪天开始")
    before: date | None = Field(None, description="到哪天为止")


def search(session: Session, asking: Asking, wanted: Search) -> Result:
    zone = ZoneInfo(asking.timezone)
    words = [word.strip() for word in wanted.words if word.strip()]
    if not words:
        return Result({"error": "要写至少一个词"}, ok=False)

    def best(query: Select, text: ColumnElement[str], most: int) -> Sequence[Row]:
        """Those with the most of the words in them, the latest first."""
        has = [case((text.icontains(word, autoescape=True), 1), else_=0) for word in words]
        score = sum(has[1:], has[0])
        query = query.where(Message.user_id == asking.user_id, score > 0)
        if wanted.after:
            query = query.where(Message.created_at >= _start(wanted.after, zone))
        if wanted.before:
            end = _start(wanted.before + timedelta(days=1), zone)
            query = query.where(Message.created_at < end)
        # The question itself holds the words too.
        query = query.where(Message.created_at < asking.at)
        return session.execute(query.order_by(score.desc(), Message.seq.desc()).limit(most)).all()

    said = best(select(Message), Message.text, MOST)
    on_pictures = best(
        select(Message, Picture).join(Picture, Picture.message_id == Message.id),
        Picture.text,
        MOST_PICTURES,
    )
    found = [(m, "对方" if m.role == "user" else "你", m.text) for (m,) in said]
    found += [(m, f"对方发的图片 p{p.number} 上", p.text) for m, p in on_pictures]
    undone = _undone(session, {message.id for message, _, _ in found})
    lines = [
        {
            "who": who,
            "at": f"{message.created_at.astimezone(zone):%Y-%m-%d %H:%M}",
            "text": _around(text, words),
        }
        | ({"undone_later": gone} if (gone := undone.get(message.id)) else {})
        for message, who, text in sorted(found, key=lambda one: one[0].seq)
    ]
    return Result({"found": lines}, note=f"{len(lines)} 条" if lines else "没有找到")


def _undone(session: Session, messages: Collection[UUID]) -> dict[UUID, list[str]]:
    """What was done then and taken back by the user since. The talk itself does not show it:
    it still says that the time was changed."""
    turns = {
        message: turn.id
        for turn in session.scalars(
            select(Turn).where(or_(Turn.question_id.in_(messages), Turn.answer_id.in_(messages)))
        )
        for message in (turn.question_id, turn.answer_id)
        if message in messages
    }
    receipts = changes.of_turns(session, list(set(turns.values())))
    return {
        message: gone
        for message, turn in turns.items()
        if (gone := [r["text"] for r in receipts.get(turn, ()) if r["undone"]])
    }


def _start(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), zone)


def _around(text: str, words: list[str]) -> str:
    lowered = text.lower()
    places = [place for word in words if (place := lowered.find(word.lower())) >= 0]
    first = max(0, min(places, default=0) - AROUND // 2)
    piece = text[first : first + 2 * AROUND]
    return ("……" if first else "") + piece + ("……" if first + len(piece) < len(text) else "")


def tool() -> Tool:
    return Tool(
        "search_chat",
        "在你们以前的对话里找原话，也找对方发过的图里的字。最近的对话你已经看得到，不用查。"
        "undone_later 是当时改了、后来被对方撤销的：那次改动不算数，之前是怎样就是怎样。",
        Search,
        "查对话",
        lambda wanted: "、".join(wanted.words),
        changes=False,
        work=search,
    )
