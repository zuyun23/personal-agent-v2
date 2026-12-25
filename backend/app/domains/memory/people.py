"""The people in the user's life, and finding the one the user means.

One person goes by several words: 我妈, 老妈 and 妈妈; 老婆, 女朋友 and a name. Which one the
user picks says nothing new, so all of them lead to the same person.
"""

from collections.abc import Collection
from dataclasses import asdict, replace
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.dates import Yearly
from app.core.errors import NotDone
from app.domains.memory import spelling
from app.domains.memory.models import NAME, WHAT, Note, OtherName, Person, PersonDay
from app.kernel.changes import Change, record
from app.kernel.domain import Occasion

# Words for the same close relative. Only words that can mean one person.
KIN = (
    ("妈妈", "妈", "老妈", "母亲", "妈咪"),
    ("爸爸", "爸", "老爸", "父亲"),
    ("老婆", "媳妇", "妻子", "太太"),
    ("老公", "丈夫"),
    ("外婆", "姥姥"),
    ("外公", "姥爷"),
    ("奶奶", "祖母"),
    ("爷爷", "祖父"),
    ("哥哥", "哥"),
    ("姐姐", "姐"),
    ("弟弟", "弟"),
    ("妹妹", "妹"),
    ("女儿", "闺女"),
)
HER = ("老婆", "媳妇", "妻子", "太太", "女朋友", "女友", "未婚妻")
HIM = ("老公", "丈夫", "男朋友", "男友", "未婚夫")
EITHER = ("对象", "爱人", "另一半", "伴侣")
SAME: dict[str, tuple[str, ...]] = {word: group for group in KIN for word in group}
for _word in HER + HIM + EITHER:
    _also = HER + EITHER if _word in HER else HIM + EITHER if _word in HIM else HER + HIM + EITHER
    SAME[_word] = tuple(dict.fromkeys((_word, *SAME.get(_word, ()), *_also)))
# How the model writes the user, whom the instructions call 对方 or 用户.
USER = {"我", "自己", "本人", "用户", "对方"}
USER |= {f"{who}{self}" for who in ("用户", "对方") for self in ("自己", "本人")}
# These name somebody, but not who: a note about them says it in its words.
SOMEBODY = {
    *("家人", "家里人", "爸妈", "父母", "孩子们", "朋友", "同事", "同学", "老板", "领导"),
    *("医生", "老师", "邻居", "房东", "客户", "亲戚"),
}
NOBODY = USER | SOMEBODY | {"他", "她", "它", "他们", "我们", "别人", "大家", "助手"}


def tidy(name: str | None) -> str:
    """The name without a leading 我 or 我的 and without a remark in brackets."""
    name = " ".join((name or "").split())
    for bracket in "（(":
        name = name.split(bracket)[0].strip()
    for lead in ("我的", "我家", "我"):
        if name.startswith(lead) and len(name) > len(lead):
            return name[len(lead) :].strip()
    return name


def is_user(name: str | None) -> bool:
    return tidy(name) in USER


def find(session: Session, user_id: UUID, name: str) -> Person | None:
    """By name or another name; then by another word for the same relative; then as the only
    one with that relation."""
    said = tidy(name)
    if not said:
        return None
    words = SAME.get(said, (said,))
    person = _named(session, user_id, (said,)) or _named(session, user_id, words)
    if person is None and said in SAME:
        related = session.scalars(
            select(Person).where(Person.user_id == user_id, Person.relation.in_(words)).limit(2)
        ).all()
        person = related[0] if len(related) == 1 else None
    return person


def _named(session: Session, user_id: UUID, names: tuple[str, ...]) -> Person | None:
    lowered = [name.lower() for name in names]
    return session.scalar(
        select(Person).where(Person.user_id == user_id, func.lower(Person.name).in_(lowered))
    ) or session.scalar(
        select(Person)
        .join(OtherName, OtherName.person_id == Person.id)
        .where(OtherName.user_id == user_id, func.lower(OtherName.name).in_(lowered))
    )


def _drop_other(session: Session, person: Person, name: str) -> bool:
    """Whether it was one of the other names; it is none any more."""
    row = session.scalar(
        select(OtherName).where(
            OtherName.person_id == person.id, func.lower(OtherName.name) == name.lower()
        )
    )
    if row is not None:
        session.delete(row)
        session.flush()
    return row is not None


def someone(session: Session, user_id: UUID, name: str | None) -> Person | None:
    """The person with this name, kept from now on if new. None when it names nobody."""
    person = find(session, user_id, name or "")
    said = tidy(name)
    if person is not None or not said or said in NOBODY or len(said) > NAME:
        return person
    person = Person(user_id=user_id, name=said)
    session.add(person)
    session.flush()
    return person


def introduce(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    name: str,
    relation: str | None = None,
    other_names: tuple[str, ...] = (),
    was: str | None = None,
) -> tuple[Person, Change | None]:
    """What the user said about who someone is. A wife kept as 老婆 gets her name this way.
    `was` is the name they were kept under by mistake: it is the same person, not another."""
    relation = tidy(relation)[:NAME] or None
    said = tidy(name)
    if not said or said in NOBODY or len(said) > NAME:
        raise NotDone(f"“{name}”不是一个具体的人")
    person = find(session, user_id, said)
    renamed, removed = None, []
    wrong = _named(session, user_id, (tidy(was),)) if was and tidy(was) != said else None
    if wrong is not None:
        if person not in (None, wrong):
            raise NotDone(
                f"{person.name}和{wrong.name}记成了两个人，合不到一起。先说清楚现在两个都记着"
            )
        person = wrong
        # The wrong name may be the main one or one of the others, and so may the right one.
        removed = [name for name in (tidy(was), said) if _drop_other(session, person, name)]
    if person is None and relation:
        kept = find(session, user_id, relation)
        if kept is not None and kept.name in SAME:
            person, renamed = kept, kept.name
    new = person is None
    if person is None:
        person = Person(user_id=user_id, name=said)
        session.add(person)
        session.flush()
    before = {"id": str(person.id), "name": person.name, "relation": person.relation, "new": new}
    main = wrong is not None and tidy(was).lower() == person.name.lower()
    if renamed or main:
        person.name = said
        session.flush()
    # 女朋友 for someone known as 老婆 is another word, not news; 老板 for a 同事 is.
    # And that 妈妈 is the 母亲 says nothing.
    if relation and relation not in (*_words(person.relation), *_words(person.name)):
        person.relation = relation
    also_called = (*other_names, renamed, None if main or wrong is None else said)
    others = {(short := tidy(name)[:NAME]).lower(): short for name in also_called}
    added = [
        other
        for other in others.values()
        if other and other != person.relation and _named(session, user_id, (other,)) is None
    ]
    session.add_all(OtherName(user_id=user_id, person_id=person.id, name=o) for o in added)
    session.flush()
    before |= {"added": added, "removed": removed}
    if wrong is not None:
        before |= spelling.put_right(session, person, tidy(was), said)
    if not (new or added or person.name != before["name"] or person.relation != before["relation"]):
        return person, None
    had = before["relation"]
    also = f"，也叫{'、'.join(added)}" if added and not renamed else ""
    text = f"{person.name}是{person.relation}{also}" if person.relation else f"{person.name}{also}"
    if wrong is not None:
        text = f"改了名字：{tidy(was)} → {said if main else text}"
        text += f"（{person.relation}）" if main and person.relation else ""
    elif had and had != person.relation:
        text = f"改了：{person.name}，{had} → {person.relation}{also}"
    else:
        text = f"记下：{text}"
    return person, record(
        session, user_id, turn_id, "memory.person", f"person:{person.id}", text, before
    )


def _words(relation: str | None) -> tuple[str | None, ...]:
    return SAME.get(relation or "", (relation,))


def undo_person(session: Session, change: Change) -> None:
    before = change.before
    person = session.get(Person, UUID(before["id"]))
    if person is None:
        raise NotDone("这个人已经不在了")
    session.execute(
        delete(OtherName).where(
            OtherName.person_id == person.id, OtherName.name.in_(before["added"])
        )
    )
    person.name, person.relation = before["name"], before["relation"]
    spelling.put_back(session, person.user_id, before)
    session.flush()
    for name in before.get("removed", ()):
        if _named(session, person.user_id, (name,)) is None:
            session.add(OtherName(user_id=person.user_id, person_id=person.id, name=name))
    # Someone nothing else is known about goes; otherwise only what this added is taken back.
    kept = select(Note.id).where(Note.person_id == person.id).exists()
    dated = select(PersonDay.id).where(PersonDay.person_id == person.id).exists()
    if before["new"] and not session.scalar(select(kept | dated)):
        session.delete(person)


def words_for(session: Session, person: Person) -> set[str]:
    """All that this person is called."""
    others = session.scalars(select(OtherName.name).where(OtherName.person_id == person.id))
    return {person.name, *_words(person.name), *_words(person.relation), *others} - {None}


def day_name(session: Session, person: Person | None, what: str | None) -> str:
    """What a day of someone is called: “生日”, also when told as “妈妈的 生日” of 老妈."""
    what = "".join((what or "").split())[:WHAT] or "生日"
    name = person.name if person else None
    for word in sorted(words_for(session, person) if person else USER, key=len, reverse=True):
        # 哥 is in 哥伦布日 as well.
        for lead in (f"{word}的", word) if len(word) > 1 or word == name else (f"{word}的",):
            if what.startswith(lead) and len(what) > len(lead):
                return what[len(lead) :]
    return what


def _day_of(session: Session, user_id: UUID, person: Person | None, what: str) -> PersonDay | None:
    return session.scalar(
        select(PersonDay).where(
            PersonDay.user_id == user_id,
            PersonDay.person_id == (person.id if person else None),
            PersonDay.what == what,
        )
    )


def whose(person: Person | None) -> str:
    """In a receipt, which the user reads."""
    return f"{person.name}的" if person else "你的"


def set_day(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    person: Person | None,
    what: str,
    day: Yearly,
) -> Change | None:
    """Keep a yearly day of someone, or of the user, who is no person here. None when it is kept
    already."""
    what = day_name(session, person, what)
    if not day.exists:
        raise NotDone(f"没有{day.month}月{day.day}日这一天")
    if day.year is not None and not 1900 <= day.year <= now().year:
        day = replace(day, year=None)
    row = _day_of(session, user_id, person, what)
    old, ended_at = (row.yearly, row.ended_at) if row else (None, None)
    told = row is not None and ended_at is None
    if told and day in (old, replace(old, year=None)):
        return None
    if row is None:
        row = PersonDay(user_id=user_id, person_id=person.id if person else None, what=what)
        session.add(row)
    row.yearly, row.ended_at = day, None
    session.flush()
    name = f"{whose(person)}{what}"
    return record(
        session,
        user_id,
        turn_id,
        "memory.day",
        f"day:{row.id}",
        f"改了：{name}，{old} → {day}" if told else f"记下：{name}是{day}",
        {
            "id": str(row.id),
            "old": asdict(old) if old else None,
            "ended_at": ended_at.isoformat() if ended_at else None,
        },
    )


def drop_day(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    person: Person | None,
    what: str,
    how: str = "删了",
) -> Change:
    what = day_name(session, person, what)
    row = _day_of(session, user_id, person, what)
    if row is None or row.ended_at is not None:
        raise NotDone(f"没有记过{whose(person)}{what}")
    row.ended_at = now()
    return record(
        session,
        user_id,
        turn_id,
        "memory.day_dropped",
        f"day:{row.id}",
        f"{how}：{whose(person)}{what}（{row.yearly}）",
        {"id": str(row.id)},
    )


def undo_day(session: Session, change: Change) -> None:
    row, before = _day(session, change), change.before
    if before["old"] is None:
        row.ended_at = now()
        return
    row.yearly = Yearly(**before["old"])
    row.ended_at = datetime.fromisoformat(before["ended_at"]) if before["ended_at"] else None


def undo_drop_day(session: Session, change: Change) -> None:
    _day(session, change).ended_at = None


def _day(session: Session, change: Change) -> PersonDay:
    row = session.get(PersonDay, UUID(change.before["id"]))
    if row is None:
        raise NotDone("这个日子已经不在了")
    return row


def called(session: Session, person: Person) -> str:
    """阿青（老婆，也叫青青）."""
    others = session.scalars(select(OtherName.name).where(OtherName.person_id == person.id)).all()
    more = [person.relation] if person.relation else []
    if others:
        more.append("也叫" + "、".join(others))
    return f"{person.name}（{'，'.join(more)}）" if more else person.name


def coming(
    session: Session, user_id: UUID, today: date
) -> list[tuple[date, PersonDay, Person | None]]:
    """Everyone's yearly days, the user's own too, each with its next date, soonest first."""
    rows = session.execute(
        select(PersonDay, Person)
        .outerjoin(Person, Person.id == PersonDay.person_id)
        .where(PersonDay.user_id == user_id, PersonDay.ended_at.is_(None))
    )
    found = [(day.yearly.on_or_after(today), day, person) for day, person in rows]
    return sorted(found, key=lambda item: (item[0], item[2].name if item[2] else ""))


def agenda(session: Session, user_id: UUID, first: date, last: date) -> list[Occasion]:
    return [
        _occasion(f"day:{day.id}:{when}", when, day.what, person)
        for when, day, person in coming(session, user_id, first)
        if when <= last
    ]


def _occasion(key: str, when: date, what: str, person: Person | None) -> Occasion:
    if person is not None:
        return Occasion(key, when, f"{person.name}的{what}")
    wish = "生日快乐！" if what == "生日" else ""
    return Occasion(key, when, f"对方的{what}", title=f"今天是你的{what}", body=wish)


def known(session: Session, user_id: UUID, today: date, noted: Collection[UUID]) -> list[str]:
    """小禾（老婆，也叫媳妇）生日1月1日. Only people something is known about; `noted` are those
    with notes. The user is among them if they have days of their own."""
    dated: dict[UUID | None, list[str]] = {}
    for _, day, person in coming(session, user_id, today):
        whose = person.id if person else None
        dated.setdefault(whose, []).append(f"{day.what}{day.yearly}")
    everyone = session.scalars(
        select(Person).where(Person.user_id == user_id).order_by(Person.created_at)
    )
    own = ["我（用户自己）" + "，".join(dated[None])] if None in dated else []
    return own + [
        called(session, person) + "，".join(dated.get(person.id, []))
        for person in everyone
        if person.relation or person.id in dated or person.id in noted
    ]
