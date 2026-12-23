"""Finding something in the chat that is too long ago to be read along."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.chat.models import Message
from app.kernel.domain import Asking, Domain, Result, Tool

MOST = 12
AROUND = 160

GUIDE = """\
# 以前的对话
- 你只看得到最近的对话。对方提到更早说过的事而你看不到时，用 search_chat 查，不要猜。"""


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
    has = [Message.text.icontains(word, autoescape=True) for word in words]
    score = sum((case((one, 1), else_=0) for one in has[1:]), case((has[0], 1), else_=0))
    query = select(Message).where(Message.user_id == asking.user_id, score > 0)
    if wanted.after:
        query = query.where(Message.created_at >= _start(wanted.after, zone))
    if wanted.before:
        query = query.where(Message.created_at < _start(wanted.before + timedelta(days=1), zone))
    # The question itself holds the words too.
    query = query.where(Message.created_at < asking.at)
    found = session.scalars(query.order_by(score.desc(), Message.seq.desc()).limit(MOST)).all()
    lines = [
        {
            "who": "对方" if message.role == "user" else "你",
            "at": f"{message.created_at.astimezone(zone):%Y-%m-%d %H:%M}",
            "text": _around(message.text, words),
        }
        for message in sorted(found, key=lambda message: message.seq)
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


def domain() -> Domain:
    return Domain(
        "chat",
        tools=[
            Tool(
                "search_chat",
                "在你们以前的对话里找原话。最近的对话你已经看得到，不用查。",
                Search,
                "查对话",
                lambda wanted: "、".join(wanted.words),
                changes=False,
                work=search,
            )
        ],
        guide=GUIDE,
    )
