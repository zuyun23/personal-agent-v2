"""Does the assistant get to see the note a message needs, when somebody has some 300 of them?
Costs nothing: no model is asked, so this is not about what it answers. From backend/, with a
database of its own:

    export AGENT_TEST_DATABASE=agent_recall_test
    uv run python -m evals.finding ../data/old/tuning --missed
    OPENBLAS_NUM_THREADS=1 uv run python -m evals.finding ../data/old/tuning --meanings
    ... ../data/old/final      once, when nothing is tuned any more; it shows numbers only

What is shown is picked by the code of the product. The ways differ in how it finds what the
message is about: by words, or by what they mean with the small model on this machine.
`newest` is what fits without finding anything. In evals.recall every note is a case of its own
among others that a program made up; here they are those of one life (see evals.old)."""

import argparse
import random
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.accounts import service
from app.core.db import Database
from app.domains.memory import notes
from app.domains.memory.finding import by_meaning
from app.domains.memory.models import Note, Person
from app.kernel.domain import Asking
from app.llm.meanings import Meanings
from evals.compare.vectors import HOME
from evals.old import KINDS, LOOSE, Asked, Life, load
from evals.recall import WAYS as MADE_UP
from tests import conftest

ZONE = "Asia/Shanghai"
SEEDS = 3
ASKED = [*(kind for kind in KINDS if kind != "never"), LOOSE]


def noon(day: date) -> datetime:
    return datetime.combine(day, time(4), UTC)


def store(session: Session, name: str, life: Life, more: int = 0) -> tuple[UUID, dict[str, int]]:
    """Whoever it is with all their notes, and `more` made up between them. The numbers the notes
    got, by their ids."""
    user = service.add_user(session, name).id
    people = {who: Person(user_id=user, name=who) for who in life.people}
    session.add_all(people.values())
    session.flush()
    chance = random.Random(name)
    first = min(note.said for note in life.notes)
    days = (life.asked_at - first).days
    texts: set[str] = set()
    while len(texts) < more:
        texts.add(chance.choice(MADE_UP)(chance))
    rows = [
        (
            note.id,
            Note(
                user_id=user,
                person_id=people[note.about].id if note.about else None,
                text=note.text,
                said_at=noon(note.said),
                ended_at=noon(note.ended) if note.ended else None,
            ),
        )
        for note in life.notes
    ]
    for text in sorted(texts):
        said = noon(first + timedelta(days=chance.randrange(days)))
        rows.append(("", Note(user_id=user, text=text, said_at=said)))
    rows.sort(key=lambda row: row[1].said_at)
    for _, note in rows:  # One by one: the numbers have to go by time.
        session.add(note)
        session.flush()
    return user, {id: note.id for id, note in rows if id}


def newest(session: Session, asking: Asking, rows: Sequence[Note]) -> list[Note]:
    """As many of the last ones as fit."""
    before = notes.weight
    notes.weight = lambda text: 0
    try:
        return notes.shown(session, asking, rows, lambda texts, asked, before: [])
    finally:
        notes.weight = before


@dataclass
class Told:
    """How often everything a question needs was there, for one way and one size."""

    there: Counter[str] = field(default_factory=Counter)
    asked: Counter[str] = field(default_factory=Counter)
    missed: Counter[str] = field(default_factory=Counter)

    def add(self, q: Asked, seen: bool) -> None:
        self.asked[q.kind] += 1
        self.there[q.kind] += seen
        if not seen:
            self.missed[q.id] += 1

    def row(self) -> str:
        each = "".join(f"{f'{self.there[k]}/{self.asked[k]}':>9}" for k in ASKED)
        all_, right = self.asked.total(), self.there.total()
        return f"{each}{f'{right}/{all_}':>10}{100 * right / all_:>5.0f}%"


Shown = Callable[[Session, Asking, Sequence[Note]], list[Note]]


def look(
    session: Session, life: Life, ways: dict[str, Shown], more: int, seed: int
) -> Iterator[tuple[str, Asked, bool]]:
    user, number = store(session, f"{life.id}-{more}-{seed}", life, more)
    rows = notes.current(session, user, life.asked_at)
    for q in life.questions:
        if q.kind == "never":
            continue
        asking = Asking(user, ZONE, noon(life.asked_at), question=q.ask, before=q.before)
        for name, way in ways.items():
            there = {note.id for note in way(session, asking, rows)}
            yield name, q, all(number[id] in there for id in q.needs)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("people", type=Path)
    parser.add_argument("--meanings", action="store_true", help="also by what they mean")
    parser.add_argument("--missed", action="store_true", help="show what is not there")
    parser.add_argument("--room", type=int, default=notes.BRIEF_CHARS, help="characters")
    parser.add_argument("--found", type=int, default=notes.FOUND_CHARS, help="of them for these")
    parser.add_argument("--more", default="0,700", help="how many made-up notes besides")
    wanted = parser.parse_args()
    if wanted.missed and "final" in wanted.people.resolve().parts:
        raise SystemExit("whoever changes the program is not to see these")
    notes.BRIEF_CHARS, notes.FOUND_CHARS = wanted.room, wanted.found
    ways: dict[str, Shown] = {"newest": newest, "words": notes.shown}
    if wanted.meanings:
        nearest = Meanings(HOME, at_once=True).nearest
        ways["meaning"] = partial(notes.shown, find=by_meaning(nearest))
    lives = [load(path) for path in sorted(wanted.people.glob("*.json"))]
    db = Database(conftest.database_url.__wrapped__())
    print("Everything the message needs is there:")
    print(f"{'notes':>6} {'':8}" + "".join(f"{kind:>9}" for kind in ASKED) + f"{'all':>10}")
    for more in map(int, wanted.more.split(",")):
        told = {name: Told() for name in ways}
        for life in lives:
            for seed in range(SEEDS if more else 1):
                with db.begin() as session:
                    for name, q, seen in look(session, life, ways, more, seed):
                        told[name].add(q, seen)
                    session.rollback()
        many = sum(not note.ended for life in lives for note in life.notes) // len(lives) + more
        for name in ways:
            print(f"{many:>6} {name:8}{told[name].row()}", flush=True)
        if wanted.missed:
            for life in lives:
                text = {note.id: note.text for note in life.notes}
                for q in life.questions:
                    if lost := [
                        f"{n} {told[n].missed[q.id]}" for n in ways if told[n].missed[q.id]
                    ]:
                        needs = " + ".join(text[id] for id in q.needs)
                        print(f"  {q.id} {q.kind} [{', '.join(lost)}] {q.ask} <- {needs}")


if __name__ == "__main__":
    main()
