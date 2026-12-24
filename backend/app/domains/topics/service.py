"""The sides of the user's life: which there are, and what is where."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import md5
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.db import lock_user
from app.core.errors import NotDone
from app.core.text import one_line
from app.domains.topics.models import ABOUT, NAME, Placement, Topic
from app.kernel.changes import Change, record
from app.kernel.things import Thing, Things

MOST = 20
BEFORE_ALL = datetime(2000, 1, 1, tzinfo=UTC)
# So much of a thing is said in a receipt.
WORDS = 30


@dataclass(frozen=True)
class Side:
    key: str
    name: str
    # What belongs to it, for the model.
    about: str = ""
    since: datetime = BEFORE_ALL
    # Made by the user, as the how-manyth. None for those that everyone has.
    number: int | None = None

    @property
    def own(self) -> bool:
        return self.number is not None


COME_WITH_IT = (
    Side("money", "财务", "收入、开支、欠款、还钱、存钱，或者打算为什么花多少钱"),
    Side("health", "健康", "身体、伤病、用药、忌口、饮食上的讲究、睡眠、运动、体重"),
)
# "身边的人" is shown like a side, but what is there is known by whom it is about.
TAKEN = (*(side.name for side in COME_WITH_IT), "身边的人")


def ref(topic: Topic) -> str:
    return f"t{topic.id}"


def by_ref(session: Session, user_id: UUID, text: str) -> Topic:
    number = text.strip().lower().removeprefix("t")
    known = number.isdecimal() and len(number) < 18
    topic = session.get(Topic, int(number)) if known else None
    if topic is None or topic.user_id != user_id or topic.ended_at is not None:
        raise NotDone(f"没有编号是 {text} 的一块")
    return topic


def sides(session: Session, user_id: UUID) -> list[Side]:
    """Those the user made come first, the newest before the others."""
    rows = session.scalars(select(Topic).where(Topic.user_id == user_id).order_by(Topic.id))
    own = [
        Side(ref(topic), topic.name, topic.about, topic.since, number)
        for number, topic in enumerate(rows)
        if topic.ended_at is None
    ]
    return [*reversed(own), *COME_WITH_IT]


def _things(session: Session, user_id: UUID, sources: Sequence[Things]) -> list[Thing]:
    all_ = [thing for read in sources for thing in read(session, user_id)]
    if len({thing.key for thing in all_}) < len(all_):
        raise ValueError("two domains call their things by the same letter")
    return all_


def _placements(session: Session, user_id: UUID) -> dict[str, Placement]:
    rows = session.scalars(select(Placement).where(Placement.user_id == user_id))
    return {row.key: row for row in rows}


def _digest(text: str) -> str:
    return md5(text.encode(), usedforsecurity=False).hexdigest()


# --- what is where ---


@dataclass(frozen=True)
class Waiting:
    """A thing, and the sides it is still to be compared with."""

    thing: Thing
    among: tuple[Side, ...]
    # Whether it may also come out that it belongs to none. If not, it is only asked whether
    # one of the new ones takes it from where it is.
    anew: bool
    placed: bool
    # The `since` of the newest side there was. One that was made or changed later is new to it.
    seen: datetime


def _wait(thing: Thing, placed: Placement | None, there: Sequence[Side]) -> Waiting:
    # 财务 and 健康 are the user's own money and health.
    open_ = tuple(side for side in there if side.own or not thing.others)
    seen = newest(there)
    if placed is None:
        return Waiting(thing, open_, True, False, seen)
    now_at = next((side for side in there if side.key == placed.topic), None)
    gone = placed.topic is not None and now_at is None
    if placed.by == "user" and not gone:
        return Waiting(thing, (), False, True, seen)
    if gone or placed.text != _digest(thing.text) or (now_at and now_at.since > placed.seen):
        return Waiting(thing, open_, True, True, seen)
    newer = tuple(side for side in open_ if side.since > placed.seen)
    return Waiting(thing, newer, False, True, seen)


def waiting(session: Session, user_id: UUID, sources: Sequence[Things]) -> list[Waiting]:
    """Never looked at first, so that what was just said does not wait behind the old."""
    there, placed = sides(session, user_id), _placements(session, user_id)
    all_ = (
        _wait(thing, placed.get(thing.key), there) for thing in _things(session, user_id, sources)
    )
    return sorted((one for one in all_ if one.among), key=lambda one: one.placed)


@dataclass(frozen=True)
class Shown:
    sides: list[Side]
    # From the ref of a thing to the key of its side, for those that have one.
    places: dict[str, str]
    # The user's own that things from before are still being looked through for.
    looking: set[str]


def look(session: Session, user_id: UUID, sources: Sequence[Things]) -> Shown:
    there, placed = sides(session, user_id), _placements(session, user_id)
    keys = {side.key for side in there}
    places, looking = {}, set()
    for thing in _things(session, user_id, sources):
        row = placed.get(thing.key)
        if row and row.topic in keys:
            places[thing.ref] = row.topic
        if row or thing.others:
            looking |= {side.key for side in _wait(thing, row, there).among if side.own}
    return Shown(there, places, looking)


def put(
    session: Session,
    user_id: UUID,
    sources: Sequence[Things],
    asked: Sequence[Waiting],
    found: Mapping[str, str | None],
) -> None:
    """What the model said, by the keys of the things. What has changed since it was asked is
    left as it is, and waits on, and so is what is now to be compared with all there are when
    it was only asked about the new ones."""
    lock_user(session, user_id)
    now_ = {one.thing: one for one in waiting(session, user_id, sources)}
    keys = {side.key for side in sides(session, user_id)}
    for was in asked:
        thing = was.thing
        if thing not in now_ or (now_[thing].anew and not was.anew):
            continue
        row = session.get(Placement, (user_id, thing.key))
        there = row.topic if row and row.topic in keys else None
        # Without an answer it stays, and is not asked about again: it can be moved.
        topic = found.get(thing.key, there)
        if topic is None and not was.anew:
            topic = there
        _place(session, user_id, row, thing, topic, "model", was.seen)


def _place(
    session: Session,
    user_id: UUID,
    row: Placement | None,
    thing: Thing,
    topic: str | None,
    by: str,
    seen: datetime,
) -> None:
    if row is None:
        row = Placement(user_id=user_id, key=thing.key)
        session.add(row)
    row.topic, row.by, row.seen, row.text = topic, by, seen, _digest(thing.text)


def newest(there: Sequence[Side]) -> datetime:
    return max(side.since for side in there)


def move(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    sources: Sequence[Things],
    text: str,
    to: str | None,
) -> Change | None:
    """The user says where a thing is, by its ref, or that it is nowhere. No change when they
    have said so before; where the model put it, it is theirs from now on."""
    wanted = text.strip().lower()
    thing = next((one for one in _things(session, user_id, sources) if one.ref == wanted), None)
    if thing is None:
        raise NotDone(f"没有编号是 {text} 的笔记、计划或提醒")
    there = {side.key: side for side in sides(session, user_id)}
    if to is not None and to not in there:
        raise NotDone("没有这一块")
    if thing.others and to and not there[to].own:
        raise NotDone("关于别人的事，不放在财务和健康里")
    row = session.get(Placement, (user_id, thing.key))
    was = there.get(row.topic) if row else None
    same = to == (was.key if was else None)
    if same and row and row.by == "user":
        return None
    before = {"key": thing.key, "was": row and _as_data(row)}
    _place(session, user_id, row, thing, to, "user", newest(list(there.values())))
    words = thing.text if len(thing.text) <= WORDS else thing.text[:WORDS] + "…"
    if to:
        said = f"“{words}”{'就放在' if same else '放到了'}“{there[to].name}”"
    else:
        said = f"“{words}”哪儿也不放" if same else f"“{words}”不再放在“{was.name}”"
    subject = f"place:{thing.key}"
    return record(session, user_id, turn_id, "topics.moved", subject, said, before, news=False)


def _as_data(row: Placement) -> dict[str, Any]:
    return {"topic": row.topic, "by": row.by, "seen": row.seen.isoformat(), "text": row.text}


def undo_moved(session: Session, change: Change) -> None:
    row = session.get_one(Placement, (change.user_id, change.before["key"]))
    if (was := change.before["was"]) is None:
        session.delete(row)
        return
    row.topic, row.by, row.text = was["topic"], was["by"], was["text"]
    row.seen = datetime.fromisoformat(was["seen"])


# --- which there are ---


def _free(session: Session, user_id: UUID, name: str, but: Topic | None = None) -> None:
    if name in TAKEN:
        raise NotDone(f"“{name}”本来就有，有关的事会自己放进去")
    own = select(Topic).where(Topic.user_id == user_id, Topic.ended_at.is_(None))
    for other in session.scalars(own):
        if other is not but and other.name.lower() == name.lower():
            raise NotDone(f"已经有“{other.name}”了，是 {ref(other)}")


def save(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    name: str | None = None,
    about: str | None = None,
    topic: Topic | None = None,
) -> tuple[Topic, Change | None]:
    """A new one, or another name for one there is. No change when it is like that already."""
    name = topic.name if topic and name is None else one_line(name, NAME)
    about = topic.about if topic and about is None else one_line(about, ABOUT)
    if not name:
        raise NotDone("要给它起个名字")
    _free(session, user_id, name, topic)
    old = topic and {"name": topic.name, "about": topic.about}
    if topic is None:
        if sum(side.own for side in sides(session, user_id)) >= MOST:
            raise NotDone(f"最多 {MOST} 块，先去掉不用的")
        topic = Topic(user_id=user_id, name=name, about=about)
        session.add(topic)
        session.flush()
        said = f"新建了“{name}”"
    elif old == {"name": name, "about": about}:
        return topic, None
    else:
        said = f"“{topic.name}”改名为“{name}”" if name != topic.name else f"改了“{name}”里放什么"
        if about != topic.about and about:
            said += f"：{about}"
        topic.name, topic.about, topic.since = name, about, now()
    return topic, _receipt(session, topic, turn_id, "saved", said, {"old": old})


def remove(session: Session, turn_id: UUID | None, topic: Topic) -> Change:
    """What is there stays what it is, and is looked at again: it may belong somewhere else."""
    held = select(Placement.key, Placement.by).where(
        Placement.user_id == topic.user_id, Placement.topic == ref(topic)
    )
    before = {"held": {key: by for key, by in session.execute(held)}}
    topic.ended_at = now()
    said = f"去掉了“{topic.name}”，里面的东西都还在"
    return _receipt(session, topic, turn_id, "removed", said, before)


def _receipt(
    session: Session,
    topic: Topic,
    turn_id: UUID | None,
    kind: str,
    said: str,
    before: dict[str, Any],
) -> Change:
    subject = f"topic:{topic.id}"
    args = (session, topic.user_id, turn_id, f"topics.{kind}", subject, said, before)
    return record(*args, news=False)


def _of(session: Session, change: Change) -> Topic:
    return session.get_one(Topic, int(change.subject.partition(":")[2]))


def undo_saved(session: Session, change: Change) -> None:
    topic, old = _of(session, change), change.before["old"]
    if old is None:
        topic.ended_at = now()
        return
    _free(session, topic.user_id, old["name"], topic)
    topic.name, topic.about, topic.since = old["name"], old["about"], now()


def undo_removed(session: Session, change: Change) -> None:
    topic = _of(session, change)
    _free(session, topic.user_id, topic.name, topic)
    others = [side.since for side in sides(session, topic.user_id)]
    topic.ended_at, topic.since = None, now()
    for key, by in change.before["held"].items():
        row = session.get(Placement, (topic.user_id, key))
        # Unless the user has put it somewhere since.
        if row and (row.by == "model" or row.topic == ref(topic)):
            row.topic, row.by = ref(topic), by
            # Nothing to ask, unless there is one it was not compared with.
            if max(others) <= row.seen:
                row.seen = topic.since
