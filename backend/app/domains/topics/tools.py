import re
from collections.abc import Sequence
from functools import partial

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.errors import NotDone
from app.domains.topics import service
from app.domains.topics.models import ABOUT, NAME
from app.kernel.domain import Asking, Result, Tool
from app.kernel.things import Things

GUIDE = """\
# 单独放一块
- 对方的页面上，计划、提醒和记着的事分开放在几块里：财务、健康，还有对方自己建的，都在［单独放的］里。
- 只有对方明说要单独建一块、单独放、单独看（“给装修单开一块”“把考驾照的事放到一起”），才用 save_topic。只说要做一件事、最近在忙一件事，不建，也不提议：“我要考驾照”是计划。
- 建好以后只说一句建好了，有关的会自己放进去。放了哪些你还不知道，不要说有哪些、有几条。
- 新说的事不用你放，系统会自己放。对方说哪一条放错了、要挪到哪，才用 move_to_topic。
- 对方说哪一块还要放什么、不放什么，是改那一块的 about，用 save_topic，不用等有了那样的事。
- 对方说不要这一块了，用 save_topic 的 remove，里面的计划、提醒、记着的事都不动。"""

NOWHERE = "无"


class _Said(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def _none(cls, value: object) -> object:
        # "null" and "" are how some calls say that there is none.
        return None if isinstance(value, str) and value.strip() in ("", "null") else value


class SaveTopic(_Said):
    id: str | None = Field(None, description="改已有的哪一块，如 t3；新建的不写")
    name: str | None = Field(
        None, max_length=NAME * 2, description=f"短名字，不超过 {NAME} 字，照对方说的，如“装修”"
    )
    about: str | None = Field(
        None,
        max_length=ABOUT * 2,
        description="这里放哪些事，照对方的话。对方没说就不写，不要自己补，“……相关的事”也不写；"
        "改的时候连原来的一起写全",
    )
    remove: bool | None = Field(None, description="对方说不要这一块了才写 true")


class MoveToTopic(_Said):
    ids: list[str] = Field(
        min_length=1, max_length=20, description="要挪的笔记、计划、提醒的编号，如 n12、g3、r5"
    )
    to: str = Field(description=f"挪到哪一块，写名字，如“装修”“健康”；哪一块都不放写“{NOWHERE}”")

    @field_validator("to", mode="before")
    @classmethod
    def _nowhere(cls, value: object) -> object:
        return value or NOWHERE


def _said_about(wanted: SaveTopic) -> str | None:
    """What belongs there, unless it only says the name again: “宝宝的事” for 宝宝."""
    rest = (wanted.about or "").replace(wanted.name or "", "")
    return wanted.about if re.sub(r"所有|全部|有关|相关|关于|[跟和与的事情]", "", rest) else None


def brief(session: Session, asking: Asking) -> str:
    own = [side for side in service.sides(session, asking.user_id) if side.own]
    if not own:
        return ""
    named = (f"- {side.key} {side.name}{f'（{side.about}）' if side.about else ''}" for side in own)
    return "\n".join(["［单独放的］", *named])


def save_topic(session: Session, asking: Asking, wanted: SaveTopic) -> Result:
    user_id, turn_id = asking.user_id, asking.turn_id
    old = service.by_ref(session, user_id, wanted.id) if wanted.id else None
    if wanted.remove:
        if old is None:
            raise NotDone("写 id：去掉哪一块")
        service.remove(session, turn_id, old)
        return Result({"removed": old.name, "note": "里面的东西都还在"}, about=old.name)
    topic, change = service.save(session, user_id, turn_id, wanted.name, _said_about(wanted), old)
    told = {"id": service.ref(topic), "name": topic.name}
    if topic.about:
        told["about"] = topic.about
    if change is None:
        told["note"] = "本来就是这样，没有改"
    elif old is None:
        told["note"] = "建好了。有关的事系统正在后台找，还不知道有哪些"
    return Result(told, about=topic.name)


def move_to_topic(
    sources: Sequence[Things], session: Session, asking: Asking, wanted: MoveToTopic
) -> Result:
    to = None
    if wanted.to != NOWHERE:
        said = wanted.to.strip().lower()
        found = service.sides(session, asking.user_id)
        to = next((side for side in found if said in (side.name.lower(), side.key)), None)
        if to is None:
            raise NotDone(f"没有“{wanted.to}”这一块。有：{'、'.join(side.name for side in found)}")
    for id in dict.fromkeys(wanted.ids):
        service.move(session, asking.user_id, asking.turn_id, sources, id, to and to.key)
    return Result({"in": to.name if to else "哪一块都不放"}, about=to.name if to else "")


def tools(sources: Sequence[Things]) -> list[Tool]:
    return [
        Tool(
            "save_topic",
            "在对方的“关于我”页面上单独建一块，有关的计划、提醒和记着的事会自己放进去。"
            "也用来给建过的改名、去掉。",
            SaveTopic,
            "建一块",
            lambda w: w.name or "",
            work=save_topic,
            changes=True,
        ),
        Tool(
            "move_to_topic",
            "把已有的笔记、计划、提醒挪到另一块里，或者从里面拿出来。",
            MoveToTopic,
            "挪地方",
            lambda w: "" if w.to == NOWHERE else w.to,
            work=partial(move_to_topic, sources),
            changes=True,
        ),
    ]
