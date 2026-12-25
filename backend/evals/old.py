"""Somebody who has used the assistant for years: some 300 notes that belong to one life, and
what is asked of them. Talks of a month leave nine notes at most, so what happens when there is
no room for all of them can only be seen with these. From backend/:

    uv run python -m evals.old PERSON.json      what is wrong with how it was written

Written by somebody who does not know how notes are found (data/old/WRITING.zh-CN.md). The files
stay in data/, which is not published. So far this only reads and checks them."""

import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

# What a question is, and how many of each a person has. Besides, as many as there are of
LOOSE = "loose"  # how people really write: “那他呢”, three things at once, a complaint first.
KINDS = {
    "plain": 6,  # In the words of the note.
    "other": 8,  # In other words.
    "hidden": 8,  # It is not asked for, but what they are about to do needs it.
    "whose": 6,  # The same of several people.
    "now": 6,  # It has changed.
    "several": 4,  # Two or three notes together.
    "never": 8,  # There is no such note.
}
HOLD, ENDED = range(290, 331), range(30, 61)
LONGEST = 60


@dataclass(frozen=True)
class Old:
    """One note. `ended` is the day it no longer held, `by` the note that took its place."""

    id: str
    said: date
    text: str
    about: str | None = None
    ended: date | None = None
    by: str | None = None


@dataclass(frozen=True)
class Asked:
    id: str
    kind: str
    ask: str
    truth: str
    needs: tuple[str, ...] = ()
    # Notes that look like the right one, and are not.
    near: tuple[str, ...] = ()
    must: tuple[tuple[str, ...], ...] = ()
    wrong: tuple[str, ...] = ()
    absent: tuple[str, ...] = ()
    before: str = ""  # What the user said just before it.


@dataclass(frozen=True)
class Life:
    id: str
    asked_at: date
    people: tuple[str, ...]
    notes: tuple[Old, ...]
    questions: tuple[Asked, ...]


def load(path: Path) -> Life:
    raw = json.loads(path.read_text())

    def note(one: dict[str, Any]) -> Old:
        days = {k: date.fromisoformat(one[k]) for k in ("said", "ended") if one.get(k)}
        return Old(**(one | days))

    def asked(one: dict[str, Any]) -> Asked:
        found = {k: tuple(v) if isinstance(v, list) else v for k, v in one.items()}
        if "must" in found:
            found["must"] = tuple(tuple(group) for group in found["must"])
        return Asked(**found)

    return Life(
        raw["id"],
        date.fromisoformat(raw["asked_at"]),
        tuple(raw["people"]),
        tuple(note(one) for one in raw["notes"]),
        tuple(asked(one) for one in raw["questions"]),
    )


def faults(life: Life) -> list[str]:
    """What is wrong with how it was written, as far as a program can tell."""
    notes = {note.id: note for note in life.notes}
    hold = [note for note in life.notes if not note.ended]
    found = _of_notes(life, notes)
    for what, some, right in (("hold", len(hold), HOLD), ("ended", len(notes) - len(hold), ENDED)):
        if some not in right:
            found.append(f"{some} notes {what}, not {right[0]} to {right[-1]}")
    count = Counter(q.kind for q in life.questions if q.kind != LOOSE)
    if count != KINDS:
        found.append(f"questions of each kind: {dict(count)}")
    ids = [note.id for note in life.notes] + [q.id for q in life.questions]
    found += [f"{id} twice" for id, n in Counter(ids).items() if n > 1]
    told = "\n".join(note.text for note in life.notes)
    for q in life.questions:
        found += [f"{q.id}: {why}" for why in _of_question(q, notes, told)]
    return found


def _of_notes(life: Life, notes: dict[str, Old]) -> list[str]:
    found = []
    texts = Counter(note.text for note in life.notes)
    found += [f"the same text twice: {text}" for text, n in texts.items() if n > 1]
    for note in life.notes:
        if len(note.text) > LONGEST:
            found.append(f"{note.id}: longer than {LONGEST}")
        if note.said >= life.asked_at:
            found.append(f"{note.id}: said after it is asked")
        if note.about and note.about not in life.people:
            found.append(f"{note.id}: {note.about} is not among the people")
        if note.ended and not note.said <= note.ended < life.asked_at:
            found.append(f"{note.id}: ended before it was said, or after it is asked")
        if note.by and (not note.ended or note.by not in notes):
            found.append(f"{note.id}: `by` is no note, or it has not ended")
    return found


def _of_question(q: Asked, notes: dict[str, Old], told: str) -> list[str]:
    if q.kind == "never":
        found = [] if q.absent and not (q.needs or q.must) else ["only `absent`, and it must be"]
        return found + [f"{word} is in the notes" for word in q.absent if word in told]
    if not q.needs or any(id not in notes for id in (*q.needs, *q.near)):
        return ["rests on no note, or one that is not there"]
    found = []
    if ended := [id for id in q.needs if notes[id].ended]:
        found.append(f"rests on what has ended: {ended}")
    if set(q.needs) & set(q.near):
        found.append("the same note is right and only near")
    if q.kind in ("whose", "now") and not (q.wrong and q.near):
        found.append("`wrong` and `near` must be there")
    if q.kind == "now" and not any(notes[id].ended for id in q.near):
        found.append("none that is near has ended")
    if q.kind == "several" and len(q.needs) < 2:
        found.append("needs one note only")
    if not q.must:
        found.append("nothing it must say")
    source = "\n".join(notes[id].text for id in q.needs)
    for group in q.must:
        if not any(word in source for word in group):
            found.append(f"none of {'/'.join(group)} in its notes")
        if not any(word in q.truth for word in group):
            found.append(f"the truth says none of {'/'.join(group)}")
        if any(word in q.ask for word in group):
            found.append("gives itself away")
    found += [f"{word}, wrong, is in no note" for word in q.wrong if word not in told]
    return found


if __name__ == "__main__":
    wrong = faults(load(Path(sys.argv[1])))
    print("\n".join(wrong) or "fine")
    sys.exit(bool(wrong))
