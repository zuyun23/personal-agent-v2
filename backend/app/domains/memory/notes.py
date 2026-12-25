"""The notes themselves: keeping, changing and ending them, each with a receipt."""

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.core import dates
from app.core.clock import now
from app.core.errors import NotDone
from app.domains.memory import people
from app.domains.memory.finding import Finder, Index, alike, by_words, speaks_of, weight
from app.domains.memory.models import (
    MERGED,
    NOTE,
    QUOTE,
    UNDONE,
    Note,
    Person,
)
from app.kernel.changes import Change, record
from app.kernel.domain import Asking
from app.kernel.things import Thing

# After its last day a note that does not stay is still shown, as something to ask about, for as
# long as it was about the future, within these limits.
AFTER_AT_LEAST, AFTER_AT_MOST = timedelta(days=30), timedelta(days=180)
# How long something said in passing is kept, from the last time it came up.
IDEA_LASTS = timedelta(days=90)
# Some 430 notes, which is years.
BRIEF_CHARS = 16_000
# When not all fit: at most this much for what does harm when forgotten, and for what the
# message seems to be about. The newest get the rest.
VITAL_CHARS, FOUND_CHARS = 3000, 3000


def ref(note: Note) -> str:
    return f"n{note.id}"


def number(text: str) -> int | None:
    """Of n12, which is written 12 or N12 now and then."""
    digits = text.strip().lower().removeprefix("n")
    return int(digits) if digits.isdecimal() and len(digits) < 18 else None


def by_ref(session: Session, user_id: UUID, text: str) -> Note:
    id = number(text)
    note = session.get(Note, id) if id is not None else None
    if note is None or note.user_id != user_id or note.ended_at is not None:
        raise NotDone(f"没有编号是 {text} 的笔记")
    return note


def current(session: Session, user_id: UUID, today: date) -> list[Note]:
    """What is known now, oldest first."""
    zone = _zone(session, user_id)
    rows = session.scalars(
        select(Note).where(Note.user_id == user_id, Note.ended_at.is_(None)).order_by(Note.id)
    )
    return [note for note in rows if _lasts(note, zone, today)]


def _lasts(note: Note, zone: ZoneInfo, today: date) -> bool:
    if note.idea:
        return today <= _heard(note).astimezone(zone).date() + IDEA_LASTS
    return note.until is None or note.stays or today <= _last_shown(note, zone)


def _zone(session: Session, user_id: UUID) -> ZoneInfo:
    return ZoneInfo(session.get_one(User, user_id).timezone)


def _today(session: Session, user_id: UUID) -> date:
    return now().astimezone(_zone(session, user_id)).date()


def holding(session: Session, user_id: UUID, today: date) -> list[Note]:
    """Those of them there is no question about: that hold, and are settled."""
    return [
        note
        for note in current(session, user_id, today)
        if note.doubted_at is None and not note.idea and (note.until is None or today <= note.until)
    ]


def things(session: Session, user_id: UUID) -> list[Thing]:
    """All that is known, the newest first."""
    rows = current(session, user_id, _today(session, user_id))
    whose = select(Person.id, Person.name).where(Person.user_id == user_id)
    names = {id: name for id, name in session.execute(whose)}

    def words(note: Note) -> str:
        name = names.get(note.person_id, "")
        return note.text if name in note.text else f"{name}：{note.text}"

    return [
        Thing(f"n{root(note)}", ref(note), words(note), others=note.person_id is not None)
        for note in reversed(rows)
    ]


def _last_shown(note: Note, zone: ZoneInfo) -> date:
    said = note.said_at.astimezone(zone).date()
    # What was over when it was told is shown for a while, too.
    after = min(max(note.until - said, AFTER_AT_LEAST), AFTER_AT_MOST)
    return max(note.until, said) + after


def same(text: str) -> str:
    # Not what stands between two digits: 1.5万 is not 15万.
    return re.sub(r"(?<!\d)[\W_]+|[\W_]+(?!\d)", "", text).lower()


def add(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    text: str,
    *,
    said_at: datetime,
    quote: str = "",
    about: str | None = None,
    until: date | None = None,
    stays: bool | None = None,
    idea: bool | None = None,
    replaces: Note | None = None,
    end_quote: str | None = None,
) -> Change | None:
    """Keep a note, in place of another one if it changes that. None when it is kept already
    and stays as it is. `stays`: whether it is kept after its day; not said, it is as with the
    one it replaces. `idea`: nothing is settled; not said, it is one as long as the one it
    replaces is and it has no day. `end_quote`: the words that ended that one, when they are not `quote`."""
    end_quote = quote if end_quote is None else end_quote
    text = " ".join(text.split()).rstrip("。")
    if not text or len(text) > NOTE:
        raise NotDone("一条笔记要在 200 字以内")
    if stays and until and until < said_at.astimezone(_zone(session, user_id)).date():
        until = None  # When it happened, and nothing is due any more.
    who = people.tidy(about) or (whom(session, replaces) if replaces else "")
    if who in people.SOMEBODY and who not in text and len(f"{who}：{text}") <= NOTE:
        text = f"{who}：{text}"
    person = people.find(session, user_id, who)
    if replaces is not None and stays is None:
        stays = replaces.stays
    if idea is None:
        idea = replaces is not None and replaces.idea
    if replaces is not None and not replaces.idea and replaces.until is None:
        idea = False  # What was kept for good is, though they speak of it lightly for once.
    idea = idea and until is None
    says = _says(session, user_id)
    this = says(text if person or who in text or who in people.NOBODY else who + text, person)
    for other in current(session, user_id, _today(session, user_id)):
        if says(other.text, other.person_id) != this:
            continue
        other.last_said_at = max(said_at, _heard(other))
        if other is not replaces:
            confirmed = _confirm(session, turn_id, other, until, stays, idea)
            if replaces is None:
                return confirmed
            alike = says(replaces.text, replaces.person_id) == this
            return end(
                session,
                user_id,
                turn_id,
                replaces,
                quote=end_quote,
                how=MERGED if alike else None,
                by=other,
            )
        if until == other.until:
            return _confirm(session, turn_id, other, until, stays, idea)
    person = person or people.someone(session, user_id, about)
    note = Note(
        user_id=user_id,
        person_id=person.id if person else None,
        text=text,
        quote=quote[:QUOTE],
        said_at=said_at,
        until=until,
        stays=bool(stays and until),
        idea=idea,
    )
    session.add(note)
    session.flush()
    note.root = root(replaces) if replaces else note.id
    whose = f"{person.name}：" if person and person.name not in text else ""
    if replaces is None:
        words, before = f"记下：{whose}{text}", {"id": note.id}
    else:
        _close(replaces, quote=end_quote, by=note)
        words = f"改了：{replaces.text} → {text}"
        if replaces.text == text and replaces.person_id != note.person_id:
            was = session.get(Person, replaces.person_id) if replaces.person_id else None
            words = f"改了：{text}，说的不是{_name(was)}，是{_name(person)}"
        elif replaces.text == text:
            words = f"改了：{text}，{_by_when(replaces.until)} → {_by_when(until)}"
        before = {"id": note.id, "replaced": replaces.id}
    if idea:
        words += f"（{IDEA_LASTS.days} 天里没再提起，就不再记着）"
    return record(session, user_id, turn_id, "memory.note", _subject(note), words, before)


def whom(session: Session, note: Note) -> str:
    """Whom it is about, as `about` says it: nothing if it is the user."""
    if note.person_id:
        return session.get_one(Person, note.person_id).name
    # “老板：周一要汇报” is still about 老板 when it is Tuesday.
    lead, _, _ = note.text.partition("：")
    return lead if lead in people.SOMEBODY else ""


def cut(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    note: Note,
    left: str,
    *,
    quote: str = "",
) -> Change | None:
    """Of all it said only this still holds. `quote`: the words that ended the rest."""
    # 1月 is in 11月 as well.
    named = note.until and re.search(rf"(?<!\d){note.until.month}月", left)
    until = note.until if named else None
    change = add(
        session,
        user_id,
        turn_id,
        left,
        said_at=note.said_at,
        quote=note.quote,
        until=until,
        replaces=note,
        end_quote=quote,
    )
    if change is not None and change.kind == "memory.note":
        session.get_one(Note, change.before["id"]).last_said_at = note.last_said_at
    return change


def _says(session: Session, user_id: UUID) -> Callable[[str, Person | UUID | None], tuple]:
    """For telling whether two notes say the same of the same person: “妈妈对花生过敏” with nobody
    beside it is “对花生过敏” of 妈妈, and neither is “对花生过敏” of the user."""
    everyone = session.scalars(select(Person).where(Person.user_id == user_id)).all()
    # 朋友 is what 小高 is, and may be another one all the same.
    words = {person.id: people.words_for(session, person) - people.SOMEBODY for person in everyone}

    def says(text: str, person: Person | UUID | None) -> tuple[UUID | None, str]:
        id = person.id if isinstance(person, Person) else person
        text = re.sub(r"^我[的家]?(?=\w)", "", text)
        # A single character is the beginning of too many other words.
        named = [
            (len(word), whose, word)
            for whose, all_ in words.items()
            for word in all_
            if text.startswith(word) and (whose == id or (id is None and len(word) > 1))
        ]
        if named:
            length, id, _ = max(named, key=lambda one: one[0])
            text = text[length:].removeprefix("的")
        return id, same(text)

    return says


def _name(person: Person | None) -> str:
    return person.name if person else "你"


def _by_when(until: date | None) -> str:
    return f"到{dates.written(until)}" if until else "没有期限"


def root(note: Note) -> int:
    return note.root or note.id


def _subject(note: Note) -> str:
    """The same through all changes of a note: undoing goes back in order."""
    return f"note:{root(note)}"


def _confirm(
    session: Session,
    turn_id: UUID | None,
    note: Note,
    until: date | None = None,
    stays: bool | None = None,
    idea: bool | None = None,
) -> Change | None:
    until = until or note.until
    stays = bool(until) and (note.stays or bool(stays))
    idea = note.idea and idea is not False
    if note.doubted_at is None and (until, stays, idea) == (note.until, note.stays, note.idea):
        return None
    before = {
        "id": note.id,
        "doubted_at": note.doubted_at.isoformat() if note.doubted_at else None,
        "until": note.until.isoformat() if note.until else None,
        "stays": note.stays,
        "idea": note.idea,
    }
    note.doubted_at, note.until, note.stays, note.idea = None, until, stays, idea
    on = f"（{_by_when(until)}）" if until else ""
    return record(
        session,
        note.user_id,
        turn_id,
        "memory.note_confirmed",
        _subject(note),
        f"还是这样：{note.text}{on}",
        before,
    )


def still(session: Session, turn_id: UUID | None, note: Note) -> Change:
    """The user says that what was in doubt is as it was."""
    if note.doubted_at is None or (change := _confirm(session, turn_id, note)) is None:
        raise NotDone("这条没有标着“可能已经变了”")
    note.last_said_at = now()
    return change


def _close(note: Note, how: str | None = None, quote: str = "", by: Note | None = None) -> None:
    note.ended_at = now()
    note.ended_as, note.end_quote = how, quote[:QUOTE]
    note.replaced_by = by.id if by else None


def _reopen(note: Note) -> None:
    note.ended_at = note.ended_as = note.replaced_by = None
    if note.idea:  # It may be long ago by now, and they want it back.
        came_up(note, now())
    note.end_quote = ""


def end(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    note: Note,
    *,
    quote: str = "",
    how: str | None = None,
    by: Note | None = None,
) -> Change:
    _close(note, how, quote, by)
    return record(
        session,
        user_id,
        turn_id,
        "memory.note_ended",
        _subject(note),
        f"不再记着：{note.text}",
        {"id": note.id},
    )


def forgotten(
    session: Session, user_id: UUID, turns: Mapping[UUID, datetime]
) -> Callable[[str, str | None, date | None, datetime], bool]:
    """For telling whether something was said no later than the turn, of these, in which the same
    was ended with nothing in its place."""
    rows = session.execute(
        select(Change.turn_id, Note)
        .join(Note, Note.id == Change.before["id"].as_integer())
        .where(Change.user_id == user_id, Change.turn_id.in_(turns))
        .where(Change.kind == "memory.note_ended", Change.undone_at.is_(None))
        .where(Note.replaced_by.is_(None))
    ).all()
    says = _says(session, user_id)
    ended = [(says(note.text, note.person_id), note.until, turns[id]) for id, note in rows]

    def asked(text: str, about: str | None, until: date | None, said_at: datetime) -> bool:
        who = people.tidy(about)
        person = people.find(session, user_id, who)
        known = person or not who or who in text or who in people.NOBODY
        this = says(text if known else who + text, person)
        # With another day it is another appointment.
        return any(
            this == what and said_at <= at and (until is None or until == day)
            for what, day, at in ended
        )

    return asked


def doubt(session: Session, user_id: UUID, turn_id: UUID | None, note: Note) -> Change | None:
    if note.doubted_at is not None:
        return None
    note.doubted_at = now()
    return record(
        session,
        user_id,
        turn_id,
        "memory.note_doubted",
        _subject(note),
        f"可能已经变了：{note.text}",
        {"id": note.id},
    )


def undo_add(session: Session, change: Change) -> None:
    note = _noted(session, change, "id")
    if note.ended_at is None:
        _close(note, UNDONE)
    if "replaced" in change.before:
        _reopen(_noted(session, change, "replaced"))


def undo_end(session: Session, change: Change) -> None:
    _reopen(_noted(session, change, "id"))


def undo_doubt(session: Session, change: Change) -> None:
    _noted(session, change, "id").doubted_at = None


def undo_confirm(session: Session, change: Change) -> None:
    note, before = _noted(session, change, "id"), change.before
    note.doubted_at = datetime.fromisoformat(before["doubted_at"]) if before["doubted_at"] else None
    note.until = date.fromisoformat(before["until"]) if before["until"] else None
    note.stays = before.get("stays", note.stays)
    note.idea = before.get("idea", note.idea)


def _noted(session: Session, change: Change, which: str) -> Note:
    note = session.get(Note, change.before[which])
    if note is None:
        raise NotDone("这条笔记已经不在了")
    return note


def line(note: Note, zone: ZoneInfo, today: date) -> str:
    said = dates.written(note.said_at.astimezone(zone).date())
    more = f"{said}随口说的，没定" if note.idea else f"{said}说的"
    if note.until is not None and today > note.until:
        more += f"；{dates.written(note.until)}已经过了，后来怎样不知道"
    if note.doubted_at is not None:
        more += "；可能已经变了"
    return f"{ref(note)} {note.text}（{more}）"


def _heard(note: Note) -> datetime:
    return note.last_said_at or note.said_at


def heard_again(rows: Sequence[Note], said: str, at: datetime) -> None:
    """The user came back to some of these by themselves, so they count as new. Only the user's
    words do that: going by what the assistant uses, what is shown would be shown ever more."""
    for i in speaks_of(said, [note.text for note in rows]):
        came_up(rows[i], at)


def came_up(note: Note, at: datetime) -> None:
    note.last_said_at = max(at, _heard(note))


def shown(
    session: Session, asking: Asking, rows: Sequence[Note], find: Finder = by_words
) -> list[Note]:
    """Of these what the model gets to see, in the same order. All of it as long as it fits."""
    zone = ZoneInfo(asking.timezone)
    today = asking.at.astimezone(zone).date()
    size = _sizes(rows, zone, today)
    if sum(size.values()) <= BRIEF_CHARS:
        return list(rows)
    newest = sorted(rows, key=lambda note: (_heard(note), note.id), reverse=True)
    texts = _with_names(session, asking.user_id, newest)
    found = find(texts, asking.question, asking.before)
    heavy = [weight(text) for text in texts]
    vital = [newest[i] for level in (2, 1) for i in range(len(newest)) if heavy[i] == level]
    kept: set[int] = set()
    room = BRIEF_CHARS
    for some, most in (
        ([newest[i] for i in found], FOUND_CHARS),
        (vital, VITAL_CHARS),
        (newest, BRIEF_CHARS),
    ):
        for note in some:
            if note.id in kept:
                continue
            if size[note.id] > min(most, room):
                break
            most -= size[note.id]
            room -= size[note.id]
            kept.add(note.id)
    return [note for note in rows if note.id in kept]


def _sizes(rows: Sequence[Note], zone: ZoneInfo, today: date) -> dict[int, int]:
    return {note.id: len(line(note, zone, today)) for note in rows}


def _with_names(session: Session, user_id: UUID, rows: Sequence[Note]) -> list[str]:
    everyone = session.scalars(select(Person).where(Person.user_id == user_id)).all()
    called = {person.id: " ".join(sorted(people.words_for(session, person))) for person in everyone}
    return [f"{called.get(note.person_id, '')} {note.text}".strip() for note in rows]


def unseen(session: Session, asking: Asking, change: Change, new: set[int]) -> list[str]:
    """Older notes that may be about the same as the one just made, when the model was not shown
    all: without this the two would stand side by side, saying opposite things. Which ones it was
    shown is not worked out again, for that may come out differently by now. `new` are all made
    along with it, itself too."""
    note = session.get_one(Note, change.before["id"])
    zone = ZoneInfo(asking.timezone)
    today = asking.at.astimezone(zone).date()
    rows = [n for n in current(session, asking.user_id, today) if n.id not in new]
    if sum(_sizes(rows, zone, today).values()) <= BRIEF_CHARS:
        return []
    rest = [n for n in rows if n.person_id == note.person_id and alike(n.text, note.text)]
    best = Index([n.text for n in rest]).closest(note.text, 3)
    return [line(rest[i], zone, today) for i in best]


def brief(session: Session, asking: Asking, find: Finder = by_words) -> str:
    """Everything known about the user and the people around them."""
    zone = ZoneInfo(asking.timezone)
    today = asking.at.astimezone(zone).date()
    about: dict[UUID | None, list[str]] = {}
    rows = current(session, asking.user_id, today)
    fit = shown(session, asking, rows, find)
    left_out = len(rows) - len(fit)
    for note in fit:
        about.setdefault(note.person_id, []).append(line(note, zone, today))
    lines = ["［记忆］"]
    dated: dict[UUID | None, list[str]] = {}
    for when, day, _ in people.coming(session, asking.user_id, today):
        on = f"下次{dates.written(when)}，" if day.lunar else ""
        dated.setdefault(day.person_id, []).append(
            f"{day.what}{day.yearly}（{on}{dates.away(when, today)}）"
        )
    everyone = session.scalars(
        select(Person).where(Person.user_id == asking.user_id).order_by(Person.created_at)
    ).all()
    known = [p for p in everyone if p.relation or p.id in dated or p.id in about]
    if known:
        lines.append("身边的人：")
    for person in known:
        days_ = "；".join(dated.get(person.id, []))
        lines.append(f"- {people.called(session, person)}{'：' + days_ if days_ else ''}")
        lines += [f"  - {text}" for text in about.get(person.id, [])]
    if own := [*filter(None, ["；".join(dated.get(None, []))]), *about.get(None, [])]:
        lines += ["关于对方：", *(f"- {text}" for text in own)]
    if not known and not own:
        lines.append("还没有记下什么。")
    if left_out:
        lines.append(
            f"还有 {left_out} 条没有列出。对方问起、这里又没有的，先查以前的对话，不要说没提过。"
        )
    return "\n".join(lines)
