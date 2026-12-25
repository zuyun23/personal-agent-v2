"""Who the invented people are, what they said and what is asked of it later. Read from files
that somebody writes who does not know how any of the ways work."""

import json
import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# What a question is about, and how many of each a person has.
KINDS = {
    "now": 5,  # How it is, after it has changed.
    "early": 5,  # Said once, long ago, and it matters.
    "before": 4,  # How it was before it changed.
    "whose": 3,  # The same of several people: who was it?
    "several": 3,  # In more than one talk, or in the words of the assistant.
    "never": 10,  # Never said.
}
# Talks of one sitting lie less than this apart.
SITTING = timedelta(minutes=30)


@dataclass(frozen=True)
class Talk:
    id: str
    at: datetime
    user: str
    assistant: str

    @property
    def text(self) -> str:
        return f"［{self.at:%Y-%m-%d %H:%M}］\n用户：{self.user}\n助手：{self.assistant}"


@dataclass(frozen=True)
class Fact:
    id: str
    text: str  # Understood without the rest, with the time it held: “2026年5月前住在重庆”.
    talks: tuple[str, ...]


@dataclass(frozen=True)
class Question:
    id: str
    kind: str
    ask: str
    truth: str  # For whoever judges. For what was never said: what is not known.
    facts: tuple[str, ...] = ()
    # One of each group has to be in a right answer.
    must: tuple[tuple[str, ...], ...] = ()
    # What an answer says that takes how it was for how it is, or one person for another.
    wrong: tuple[str, ...] = ()
    apart: str = ""  # Why there is no such answer, or none that words can tell.
    # Of what was never said: words that are in none of the talks.
    absent: tuple[str, ...] = ()


@dataclass(frozen=True)
class Person:
    id: str
    timezone: str
    asked_at: datetime
    facts: tuple[Fact, ...]
    talks: tuple[Talk, ...]
    questions: tuple[Question, ...]

    def known(self, question: Question) -> list[str]:
        return [fact.text for fact in self.facts if fact.id in question.facts]


def load(path: Path) -> Person:
    raw = json.loads(path.read_text())
    zone = ZoneInfo(raw["timezone"])

    def at(text: str) -> datetime:
        return datetime.fromisoformat(text).replace(tzinfo=zone)

    def tuples(one: dict[str, Any]) -> dict[str, Any]:
        found = {k: tuple(v) if isinstance(v, list) else v for k, v in one.items()}
        if "must" in found:
            found["must"] = tuple(tuple(group) for group in found["must"])
        return found

    return Person(
        raw["id"],
        raw["timezone"],
        at(raw["asked_at"]),
        tuple(Fact(**tuples(fact)) for fact in raw["facts"]),
        tuple(Talk(t["id"], at(t["at"]), t["user"], t["assistant"]) for t in raw["talks"]),
        tuple(Question(**tuples(question)) for question in raw["questions"]),
    )


def faults(person: Person, *, whole: bool = True) -> list[str]:
    """What is wrong with how a person was written, as far as a program can tell. `whole`: with
    as many questions of each kind as there have to be."""
    found = []
    if whole and (count := Counter(q.kind for q in person.questions)) != KINDS:
        found.append(f"questions of each kind: {dict(count)}")
    ids = [talk.id for talk in person.talks]
    said = {talk.id: f"{talk.user}\n{talk.assistant}" for talk in person.talks}
    facts = {fact.id: fact for fact in person.facts}
    for what, names in (
        ("talk", ids),
        ("fact", [fact.id for fact in person.facts]),
        ("question", [question.id for question in person.questions]),
    ):
        found += [f"{what} {name} twice" for name, n in Counter(names).items() if n > 1]
    times = [talk.at for talk in person.talks]
    if times != sorted(times):
        found.append("talks are not in order")
    if times and person.asked_at - times[-1] < timedelta(days=1):
        found.append("asked too soon after the last talk")
    for fact in person.facts:
        if not fact.talks or any(id not in said for id in fact.talks):
            found.append(f"fact {fact.id}: said in no talk")
    told = "\n".join(said.values())
    for q in person.questions:
        if q.kind not in KINDS:
            found.append(f"question {q.id}: no such kind")
        if q.kind == "never":
            if q.facts or q.must or not q.absent:
                found.append(f"question {q.id}: never said, so `absent` and neither facts nor must")
            found += [f"question {q.id}: {w} was said" for w in q.absent if w in told]
            continue
        if not q.facts or any(id not in facts for id in q.facts):
            found.append(f"question {q.id}: rests on no fact")
            continue
        if not q.must:
            found.append(f"question {q.id}: nothing it must say")
        if q.kind in ("now", "whose") and not q.wrong and not q.apart:
            found.append(f"question {q.id}: `wrong` is empty; say in `apart` why")
        found += [f"question {q.id}: {w}, wrong, was never said" for w in q.wrong if w not in told]
        source = "\n".join(said[t] for id in q.facts for t in facts[id].talks if t in said)
        for group in q.must:
            if not any(word in q.truth for word in group):
                found.append(f"question {q.id}: the truth says none of {'/'.join(group)}")
            if not any(word in source for word in group):
                found.append(f"question {q.id}: none of {'/'.join(group)} in its talks")
            if any(word in q.ask for word in group):
                found.append(f"question {q.id}: gives itself away")
        if q.kind == "early":
            last = max(t.at for t in person.talks if any(t.id in facts[f].talks for f in q.facts))
            if person.asked_at - last < timedelta(days=90):
                found.append(f"question {q.id}: not long ago")
    return found


def shared(person: Person, filler: Sequence[tuple[str, str]]) -> list[str]:
    """Words of the questions that are in the talks of every day, too. Most do no harm: somebody
    has to look whether one of those talks could be an answer."""
    return [
        f"question {q.id}: {word}: {user} / {assistant}"
        for q in person.questions
        for word in dict.fromkeys([*(w for group in q.must for w in group), *q.wrong, *q.absent])
        for user, assistant in filler
        if word in f"{user}\n{assistant}"
    ]


def filled(person: Person, filler: Sequence[tuple[str, str]], size: int) -> list[Talk]:
    """The talks of a person among talks of every day, `size` in all, in sittings of a few. What
    is there with 100 is there with 1000, too, at the same time."""
    more = size - len(person.talks)
    if not 0 <= more <= len(filler):
        raise ValueError(f"{person.id} cannot have {size} talks")
    chance = random.Random(person.id)
    order = chance.sample(range(len(filler)), len(filler))
    zone = ZoneInfo(person.timezone)
    first, last = person.talks[0].at.date(), person.talks[-1].at.date()
    taken = [talk.at for talk in person.talks]
    talks = list(person.talks)
    here, left = person.talks[0].at, 0
    for number in order[:more]:
        while left == 0:
            day = first + timedelta(days=chance.randrange((last - first).days + 1))
            here = datetime.combine(day, time(8 + chance.randrange(14), chance.randrange(60)), zone)
            if all(abs(here - at) > 2 * SITTING for at in taken):
                taken.append(here)
                left = chance.randint(4, 8)
        user, assistant = filler[number]
        talks.append(Talk(f"x{number}", here, user, assistant))
        here, left = here + timedelta(minutes=2), left - 1
    return sorted(talks, key=lambda talk: talk.at)


def sittings(talks: Sequence[Talk]) -> list[list[Talk]]:
    found: list[list[Talk]] = []
    for talk in talks:
        if found and talk.at - found[-1][-1].at < SITTING:
            found[-1].append(talk)
        else:
            found.append([talk])
    return found
