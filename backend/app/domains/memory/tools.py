"""What the assistant can do about the notes when the user asks for it. Everything else that is
worth keeping is found afterwards, see keeper.py."""

from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import dates
from app.core.dates import Yearly
from app.core.errors import NotDone
from app.domains.memory import interests, notes, people
from app.domains.memory.models import NAME, NOTE, WHAT
from app.kernel.domain import Asking, Result, Tool

GUIDE = """\
# 记忆
- ［记忆］由系统整理，都来自对方自己说的话。你之前的回复和它不一致时，以它为准；对方现在说的和它不一致时，以对方现在说的为准。
- 需要时自然地用上，不要复述，不要说“根据记忆”，也不要念出编号。标着“已经过了”的事，合适时可以问一句后来怎样；标着“可能已经变了”的，用到时先确认。标着“随口说的，没定”的只是个想法：对方问去哪、做什么、看什么时，合适就提一句；不要当成计划，也不要催、不要问办了没有。
- 对方换个词称呼同一个人（我妈、老妈；老婆、女朋友、对象），就是［记忆］里的那个人。直接当成同一个人，不要问是不是，也不要提换了称呼。
- 只有你自己在回复里提过的日子、地点、金额和人，不算定了的事：要用到时先问，或者说明是你假设的。
- 对方聊到的重要事情，系统会在聊完以后自动记下，不用你记，也不要说“我记住了”。只有对方明确要你记住、忘掉、改掉某件事，才用 update_notes；明确要你记住某个人是谁、叫什么、生日是哪天，或者说名字写错了，才用 save_person。"""


class Fact(BaseModel):
    text: str = Field(
        max_length=NOTE,
        description="一件事，省略主语的短句。写具体日期，不写“明天”“下个月”",
    )
    about: str | None = Field(None, description="说的是另外某个人时，写那个人的称呼或名字")
    until: date | None = Field(None, description="某一天的事，写那天")
    replaces: str | None = Field(None, description="改的是［记忆］里的哪一条，写编号，如 n12")


class UpdateNotes(BaseModel):
    add: list[Fact] = Field(default_factory=list, max_length=5)
    end: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="要忘掉或不再成立的，写编号，如 n12；［看出来的］里不要再留意的，写 i 开头的编号，如 i3；只是其中一样，写 i3 宁德时代",
    )


class Day(BaseModel):
    what: str = Field("生日", max_length=WHAT, description="生日、结婚纪念日等")
    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=31)
    year: int | None = Field(None, description="没说就不填")
    lunar: bool = Field(
        False,
        description="农历（阴历）。照原话的月和日填，不要换算，也不要上网查："
        "记下后会告诉你公历是哪天。到那天会自动通知，对方还要提前提醒，才用它设",
    )


class SavePerson(BaseModel):
    name: str = Field(max_length=NAME, description="名字；不知道名字时写称呼，如“妈妈”")
    relation: str | None = Field(None, max_length=NAME, description="和对方的关系，如“老婆”")
    was: str | None = Field(
        None,
        max_length=NAME,
        description="只有对方明说以前的名字错了才填，写［记忆］里那个错的名字。"
        "只是名字相像的，是另一个人，不填",
    )
    other_names: list[str] = Field(default_factory=list, max_length=5)
    days: list[Day] = Field(default_factory=list, max_length=5)
    remove_days: list[str] = Field(
        default_factory=list, max_length=5, description="不要再记的日子，如“生日”"
    )


def update_notes(session: Session, asking: Asking, wanted: UpdateNotes) -> Result:
    if not wanted.add and not wanted.end:
        raise NotDone("没有写要记什么或忘掉什么")
    done, made = [], []
    for fact in wanted.add:
        old = notes.by_ref(session, asking.user_id, fact.replaces) if fact.replaces else None
        change = notes.add(
            session,
            asking.user_id,
            asking.turn_id,
            fact.text,
            said_at=asking.at,
            quote=asking.question,
            about=fact.about,
            until=fact.until,
            idea=False,  # They had it noted themselves.
            replaces=old,
        )
        done.append(change.text if change else f"已经记着：{fact.text}")
        if change and change.kind == "memory.note" and old is None:
            made.append(change)
    changed = {notes.number(fact.replaces) for fact in wanted.add if fact.replaces}
    for ref in wanted.end:
        if notes.number(ref) in changed:
            continue  # Ended by what took its place.
        if ref.strip().lower().startswith("i"):
            area, _, thing = ref.strip().partition(" ")
            change = interests.unhear(session, asking.user_id, asking.turn_id, area, thing)
            done.append(change.text)
            continue
        note = notes.by_ref(session, asking.user_id, ref)
        change = notes.end(session, asking.user_id, asking.turn_id, note, quote=asking.question)
        done.append(change.text)
    # Only now: what was ended just above is nothing to be told of.
    new = {change.before["id"] for change in made}
    older = [text for change in made for text in notes.unseen(session, asking, change, new)]
    result: dict[str, Any] = {"done": done}
    if older:
        result["older"] = list(dict.fromkeys(older))
        result["notice"] = (
            "older 是以前记的，［记忆］里可能没有列出。多半只是相像，不用动。真有一条因为刚才这句"
            "不再成立了，就再用一次 update_notes：add 里写改过以后的内容，replaces 写它的编号；"
            "那一条里仍然成立的部分要留在 add 里"
        )
    return Result(result, note=f"{len(done)} 条")


def save_person(session: Session, asking: Asking, wanted: SavePerson) -> Result:
    user_id, turn_id = asking.user_id, asking.turn_id
    person, made = None, []
    if not (people.is_user(wanted.name) or people.is_user(wanted.relation)):
        person, change = people.introduce(
            session,
            user_id,
            turn_id,
            wanted.name,
            wanted.relation,
            tuple(wanted.other_names),
            wanted.was,
        )
        made.append(change)
    elif not wanted.days and not wanted.remove_days:
        raise NotDone("这里记身边的人。对方自己只记生日这样的日子，别的用 update_notes")
    made += [
        people.set_day(
            session,
            user_id,
            turn_id,
            person,
            day.what,
            Yearly(day.month, day.day, day.lunar, day.year),
        )
        for day in wanted.days
    ]
    # Told that a day is another one, the model sets it and asks to remove the old one as well,
    # which is the same day by now: the user lost the birthday they had just corrected.
    told = {people.day_name(session, person, day.what) for day in wanted.days}
    made += [
        people.drop_day(session, user_id, turn_id, person, what)
        for what in wanted.remove_days
        if people.day_name(session, person, what) not in told
    ]
    done = [change.text for change in made if change is not None]
    # Said at once, or the assistant looks it up on the web, once for every reminder about it.
    today = asking.at.astimezone(ZoneInfo(asking.timezone)).date()
    for day in wanted.days:
        yearly = Yearly(day.month, day.day, day.lunar)
        if day.lunar and yearly.exists:
            when = yearly.on_or_after(today)
            next_ = f"{dates.written(when)}（{dates.away(when, today)}）"
            done.append(f"{people.whose(person)}{day.what}（{yearly}）下一次是{next_}")
    result: dict[str, Any] = {"done": done or ["已经记着，没有变化"]}
    if wanted.days:
        # It used to promise a word some days ahead, which nobody gives.
        result["notice"] = "只在当天早上通知一次，不会提前"
    return Result(result, note=f"{sum(c is not None for c in made)} 处")


def tools() -> list[Tool]:
    return [
        Tool(
            "update_notes",
            "对方明确要你记住、忘掉或改掉一件事时用。",
            UpdateNotes,
            "改记忆",
            lambda w: "、".join([*(f.text for f in w.add), *w.end])[:40],
            work=update_notes,
            changes=True,
        ),
        Tool(
            "save_person",
            "对方明确要你记住某个人是谁、叫什么，或者生日、纪念日是哪天，或者更正名字时用。",
            SavePerson,
            "记人物",
            lambda w: w.name,
            work=save_person,
            changes=True,
        ),
    ]
