"""Finding something in the chat that is too long ago to be read along."""

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Row, Select, case, select
from sqlalchemy.orm import Session

from app.chat.models import Message, Picture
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
    lines = [
        {
            "who": who,
            "at": f"{message.created_at.astimezone(zone):%Y-%m-%d %H:%M}",
            "text": _around(text, words),
        }
        for message, who, text in sorted(found, key=lambda one: one[0].seq)
    ]
    return Result({"found": lines}, note=f"{len(lines)} 条" if lines else "没有找到")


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
        "在你们以前的对话里找原话，也找对方发过的图里的字。最近的对话你已经看得到，不用查。",
        Search,
        "查对话",
        lambda wanted: "、".join(wanted.words),
        changes=False,
        work=search,
    )
