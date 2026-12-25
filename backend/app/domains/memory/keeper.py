"""Reads the chat in the background and keeps the notes up to date.

    new exchanges + what was done in the app -> reader (asks the model) -> notes, receipts

The model is asked without holding anything in the database. What it found is then written in
one transaction together with how far was read, so nothing is read twice or left out.
"""

import asyncio
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat import public as chat
from app.core.clock import now
from app.core.db import lock_user
from app.core.errors import NotDone
from app.domains.memory import notes, people
from app.domains.memory.models import Person, Reading
from app.domains.memory.reader import (
    Kept,
    Material,
    NewNote,
    NewPerson,
    Outcome,
    Passage,
    read,
    settled,
)
from app.kernel import changes
from app.kernel.domain import Asking, Chore, Kit
from app.llm.model import ModelError

log = logging.getLogger(__name__)

# Read when the user has been quiet for a while, or at once when this much is waiting.
QUIET, MANY = timedelta(seconds=60), 8
AT_ONCE, BEFORE = 20, 4
PASSAGE = 2000
# Tries of one piece before it is passed over: it may be the piece that is the trouble.
TRIES = 5
READ_SECONDS = 240


@dataclass(frozen=True)
class _Unread:
    user_id: UUID
    material: Material
    began: tuple[int, int]  # The numbers of the last exchange and change read before,
    ends: tuple[int, int]  # and of the last ones in here.
    # The passages of the user: which turn, and when it was said.
    said: dict[str, tuple[UUID, datetime]]
    # The notes as the model gets to see them.
    seen: dict[str, str]

    def source(self, ref: str) -> tuple[UUID | None, datetime]:
        return self.said.get(ref, (None, now()))


def chores(kit: Kit) -> Sequence[Chore]:
    async def do(user_id: UUID) -> None:
        unread = await kit.db.run(lambda s: _gather(s, kit, user_id))
        if unread is None:
            return
        try:
            outcome = Outcome()
            if unread.material.done or any(p.by_user for p in unread.material.passages):
                async with asyncio.timeout(READ_SECONDS):
                    outcome = await read(kit.model, unread.material)
            await kit.db.run(lambda s: write(s, unread, outcome))
        except ModelError as error:
            # No answer, no credit, no connection: the piece is not to blame and can wait.
            if not error.its_own or not await kit.db.run(lambda s: _failed(s, unread)):
                raise
        except Exception:
            if not await kit.db.run(lambda s: _failed(s, unread)):
                raise
            log.exception("passed over a piece of the chat of %s", user_id)
        kit.hub.tell(user_id)

    return [Chore("keep notes", due, do)]


def due(session: Session, at: datetime) -> list[UUID]:
    found = []
    for user_id in session.scalars(select(User.id)):
        reading = session.get(Reading, user_id)
        exchange, change = (reading.exchange, reading.change) if reading else (0, 0)
        waiting = chat.exchanges(session, user_id, after=exchange, limit=MANY)
        done = changes.since(session, user_id, change, skip="memory")
        times = [e.at for e in waiting] + [c.created_at for c in done]
        if times and (len(waiting) >= MANY or at - max(times) >= QUIET):
            found.append(user_id)
    return found


def _gather(session: Session, kit: Kit, user_id: UUID) -> _Unread | None:
    user = session.get(User, user_id)
    if user is None:
        return None
    zone = ZoneInfo(user.timezone)
    reading = session.get(Reading, user_id)
    began = (reading.exchange, reading.change) if reading else (0, 0)
    fresh = chat.exchanges(session, user_id, after=began[0], limit=AT_ONCE)
    done = changes.since(session, user_id, began[1], skip="memory")
    if not fresh and not done:
        return None
    at = now()
    today = at.astimezone(zone).date()
    known = notes.current(session, user_id, today)
    names = {p.id: p for p in session.scalars(select(Person).where(Person.user_id == user_id))}
    earlier = chat.exchanges(session, user_id, up_to=began[0], limit=BEFORE)
    asking = Asking(user_id, user.timezone, at)
    material = Material(
        today=today,
        before=_passages(earlier, zone, 1),
        passages=_passages(fresh, zone, len(earlier) + 1),
        notes=tuple(
            Kept(
                notes.ref(note),
                note.text,
                note.said_at.astimezone(zone).date(),
                names[note.person_id].name if note.person_id in names else None,
                note.until,
                note.doubted_at is not None,
                bool(fresh and note.until and not note.stays and note.said_at >= fresh[0].at),
                note.idea,
            )
            for note in known
        ),
        people=tuple(people.known(session, user_id, today, {note.person_id for note in known})),
        done=tuple(change.text for change in done),
        record=tuple(filter(None, kit.briefs(session, asking, "memory").splitlines())),
        taken_back=tuple(changes.taken_back(session, [e.turn_id for e in fresh])),
    )
    return _Unread(
        user_id,
        material,
        began,
        # Not further than was looked at: more may be done while the model is thinking.
        (fresh[-1].number if fresh else began[0], done[-1].id if done else began[1]),
        {f"u{n}": (e.turn_id, e.at) for n, e in enumerate(fresh, len(earlier) + 1)},
        {notes.ref(note): note.text for note in known},
    )


def _passages(found: Sequence[chat.Exchange], zone: ZoneInfo, first: int) -> tuple[Passage, ...]:
    passages = []
    for number, exchange in enumerate(found, first):
        said = exchange.at.astimezone(zone).date()
        for who, text in (("u", exchange.question), ("a", exchange.answer)):
            if text:
                passages.append(Passage(f"{who}{number}", _shortened(text), said))
    return tuple(passages)


def _shortened(text: str) -> str:
    return text if len(text) <= PASSAGE else text[:PASSAGE] + "……"


def _failed(session: Session, unread: _Unread) -> bool:
    """Count a failure. True when this piece is given up."""
    lock_user(session, unread.user_id)
    reading = _reading(session, unread.user_id)
    reading.failures += 1
    if reading.failures < TRIES:
        return False
    _read_up_to(reading, unread)
    return True


def _reading(session: Session, user_id: UUID) -> Reading:
    reading = session.get(Reading, user_id)
    if reading is None:
        reading = Reading(user_id=user_id, exchange=0, change=0, failures=0)
        session.add(reading)
        session.flush()
    return reading


def _read_up_to(reading: Reading, unread: _Unread) -> None:
    reading.exchange, reading.change = unread.ends
    reading.failures = 0


def write(session: Session, unread: _Unread, outcome: Outcome) -> None:
    """Store what was found, with a receipt for each under the exchange it comes from."""
    lock_user(session, unread.user_id)
    reading = _reading(session, unread.user_id)
    if (reading.exchange, reading.change) != unread.began:
        return  # Read by someone else in the meantime.
    _read_up_to(reading, unread)
    # Asked not to, the model may still do again what the user has just undone.
    undone = [notes.same(text) for text in unread.material.taken_back]

    def refused(text: str) -> bool:
        return any(notes.same(text) in what for what in undone)

    # “忘掉我对花生过敏” says that they are allergic, too: it must not be noted from there again.
    # Said once more after that, it is.
    asked = notes.forgotten(session, unread.user_id, dict(unread.said.values()))

    def forgotten(new: NewNote) -> bool:
        return asked(new.text, new.about, new.until, unread.source(new.ref)[1])

    # Only notes that still say what the model saw.
    known = {
        ref: note
        for note in notes.current(session, unread.user_id, unread.material.today)
        if unread.seen.get(ref := notes.ref(note)) == note.text and not refused(note.text)
    }
    for person in outcome.people:
        with _refusals():
            _keep_person(session, unread, person)
    for over in outcome.over:
        person = people.find(session, unread.user_id, over.name)
        if person is not None or people.is_user(over.name):
            with _refusals():
                turn_id, _ = unread.source(over.ref)
                people.drop_day(session, unread.user_id, turn_id, person, over.what, "以后不再提起")

    for ref in outcome.stays:
        if ref in known:
            known[ref].stays = known[ref].until is not None
    for still in outcome.still:
        note = known.get(still.note)
        if note is None:
            continue
        turn_id, at = unread.source(still.ref)
        if note.doubted_at is not None:
            notes.still(session, turn_id, note)
        elif note.idea:
            notes.came_up(note, at)

    # A note ends only by words said after it was made. Once "do not keep asking me about it" was
    # noted at the user's word, and the same words then ended the note.
    fresh = [new for new in outcome.add if not refused(new.text) and not forgotten(new)]
    # Nothing says of these that they changed, but a new note that is not to be.
    dropped = {new.replaces for new in outcome.add if forgotten(new)}
    ending = [
        e
        for e in settled(outcome.end, fresh)
        if not (e.implied and e.note in dropped)
        and e.note in known
        and unread.source(e.ref)[1] > known[e.note].said_at
    ]
    ended = {e.note: e for e in ending if e.state == "ended"}
    for new in fresh:
        turn_id, at = unread.source(new.ref)
        # What is replaced has passed the check on endings; if not, both stay.
        old = known.pop(new.replaces, None) if new.replaces in ended else None
        about = new.about
        if old is not None and (left := ended[new.replaces].left):
            # A part of it goes on, and the new one is another note.
            about = about or notes.whom(session, old)
            with _refusals():
                words = ended[new.replaces].quote or ""
                notes.cut(session, unread.user_id, turn_id, old, left, quote=words)
            old = None
        with _refusals():
            notes.add(
                session,
                unread.user_id,
                turn_id,
                new.text,
                said_at=at,
                quote=new.quote,
                about=about,
                until=new.until,
                stays=new.stays,
                idea=new.idea,
                replaces=old,
                end_quote=(ended[new.replaces].quote or None) if old else None,
            )
    for e in ending:
        note, turn_id = known.pop(e.note, None), unread.source(e.ref)[0]
        if note is None:
            continue
        if e.state == "ended" and e.left:
            notes.cut(session, unread.user_id, turn_id, note, e.left, quote=e.quote or "")
        elif e.state == "ended":
            notes.end(session, unread.user_id, turn_id, note, quote=e.quote or "")
        else:
            notes.doubt(session, unread.user_id, turn_id, note)
    # What is left of them still holds.
    for passage in unread.material.passages:
        if passage.by_user:
            notes.heard_again(list(known.values()), passage.text, unread.source(passage.ref)[1])


def _keep_person(session: Session, unread: _Unread, new: NewPerson) -> None:
    turn_id, _ = unread.source(new.ref)
    person = None
    if not (people.is_user(new.name) or people.is_user(new.relation)):
        person, _ = people.introduce(session, unread.user_id, turn_id, new.name, new.relation)
    for day in new.days:
        people.set_day(session, unread.user_id, turn_id, person, day.what, day.yearly)


@contextmanager
def _refusals() -> Iterator[None]:
    """One thing that cannot be stored keeps none of the others from it."""
    try:
        yield
    except NotDone as reason:
        log.info("not kept: %s", reason)
