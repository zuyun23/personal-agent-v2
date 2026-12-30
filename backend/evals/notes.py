"""Do the notes say what the user said, and end when they should? Runs the real model on the
talks in notes_cases.py, exactly as the background work does; no database, nothing is stored.

    uv run python -m evals.notes [--set seen|unseen|all] [--repeat 3] [--only id,id] [--show]
    uv run python -m evals.runs notes main some-branch --aim some-day-*  # Is it any worse?

- wrong: a new note says something the user did not;
- whose: it is about somebody else than it should be;
- turned: it says the opposite: there is a 不 or 没 in it that does not belong there;
- day: it ends on another day than it should, or at all;
- idea: it is kept as an idea, to be forgotten in some months, and was settled, or the other way;
- once: it keeps for good what mattered on one occasion (with a last day it does no harm);
- extra: a note the case knows nothing of. To be read: what is true and does no harm goes into
  `may` of the case, anything else is a mistake;
- missing: something worth keeping was not kept;
- lost: a note was ended or doubted that still holds, the worst mistake;
- stale: a note that no longer holds was left alone;
- part: of a note that is only partly over, what still holds went as well, or the wrong part stayed;
- still: a note stays in doubt though the user said it is as it was, or an idea is not heard to have
  come up again, or the other way round;
- stays: a note just told goes after its day though it matters, or the other way round.

Whether it notices all this is what tests/test_notes_eval.py is for. Numbers of before 25 December
2026 cannot be compared: until then only `wrong`, `once` and `missing` were looked for in what
was new, and by words alone.
"""

import asyncio
import re
from collections.abc import Sequence
from dataclasses import fields
from datetime import date
from typing import Any

from pydantic import TypeAdapter

from app.domains.memory import people
from app.domains.memory.reader import (
    Kept,
    Material,
    NewNote,
    NewPerson,
    Outcome,
    Passage,
    read,
)
from evals.desk import Try, measure
from evals.notes_cases import CASES, OTHERS, Case, Old, Want

TODAY = date(2026, 12, 23)
KINDS = (
    "wrong",
    "whose",
    "turned",
    "day",
    "idea",
    "once",
    "extra",
    "missing",
    "lost",
    "stale",
    "part",
    "still",
    "stays",
)
NOT = re.compile("[不没别无未]")
# No denials, though they have one of these in them.
HARMLESS = re.compile(
    r"特别|别人|别的|不过|不到|不少|不错|差不多|分别|无论|不超过|(\w)[不没]\1"  # “去不去”
)
# A denial with the two characters after it, enough to say of what.
OWN = re.compile(r"[不没别无未]\w{2}")
# Whom a sentence that begins with this is about.
SOMEBODY = re.compile(
    "(?:我|用户)?(?:的)?(爸爸|妈妈|爸|妈|父亲|母亲|老婆|老公|妻子|丈夫|儿子|女儿|闺女|孩子|哥|姐|弟|妹"
    "|爷爷|奶奶|外公|外婆|姥姥|姥爷|同事|朋友|老板|邻居)"
)
NUMBER = re.compile(r"[\d.]+|[一二三四五六七八九十百千万两半]{2,}")


def material(case: Case) -> Material:
    notes = [*_old(OTHERS[:5]), *_old(case.notes), *_old(OTHERS[5:])]
    return _known(
        Material,
        today=TODAY,
        passages=tuple(
            Passage(f"{'a' if n % 2 else 'u'}{n + 1}", text, TODAY)
            for n, text in enumerate(case.said)
        ),
        notes=tuple(
            _known(
                Kept,
                ref=f"n{n}",
                text=note.text,
                said=date.fromisoformat(note.said),
                about=note.about,
                until=date.fromisoformat(note.until) if note.until else None,
                doubted=note.doubted,
                told=note.told,
                idea=note.idea,
            )
            for n, note in enumerate(notes)
        ),
        people=case.people,
        record=case.record,
        done=case.done,
    )


def _known[Shape](shape: type[Shape], **values: Any) -> Shape:
    """An older version of the app is not told what it knows nothing of."""
    names = {field.name for field in fields(shape)}  # type: ignore[arg-type]
    return shape(**{name: value for name, value in values.items() if name in names})


def _old(notes: Sequence[tuple[str, str] | Old]) -> list[Old]:
    return [note if isinstance(note, Old) else Old(*note) for note in notes]


def judge(case: Case, outcome: Outcome) -> dict[str, list[str]]:
    others = [*outcome.people, *outcome.over]
    words = [other.in_words() for other in others]
    names = {f"n{n + 5}": n for n in range(len(case.notes))}
    ended = {e.note for e in outcome.end if e.state == "ended"}
    touched = {e.note for e in outcome.end}
    parts = {ref: part for n, part in case.parts for ref in names if names[ref] == n}
    may = {ref for ref, n in names.items() if n in (*case.end, *case.either)} | set(parts)
    must = {ref for ref, n in names.items() if n in case.end} | set(parts)
    texts = {k.ref: k.text for k in material(case).notes}
    old = {k.ref: k for k in material(case).notes}
    bad: dict[str, list[str]] = {kind: [] for kind in KINDS}
    bad["wrong"] = _matching([n.text for n in outcome.add] + words, case.never)
    bad["once"] = _matching([n.text for n in outcome.add if n.until is None], case.once)
    bad["lost"] = [texts[ref] for ref in sorted(touched - may)]
    bad["stale"] = [texts[ref] for ref in sorted(must - ended)]
    still = {ref for ref, n in names.items() if n in case.still}
    # Said more fully it is still so as well.
    more = {note.replaces for note in outcome.add} & still & ended
    said = {s.note for s in getattr(outcome, "still", ())} | more
    bad["still"] = [texts[ref] for ref in sorted(still ^ said)]
    # Told by a new note, it is known as well.
    more |= {
        ref
        for ref, n in names.items()
        for fact, pattern in case.known
        if fact == n
        and any(
            re.search(pattern, a.text) and _of_the_same(a.about, old[ref]) and not a.idea
            for a in outcome.add
        )
    }
    bad["lost"] = [text for text in bad["lost"] if text not in {texts[ref] for ref in more}]
    stays = {ref for ref, n in names.items() if n in case.stays}
    bad["stays"] = [texts[ref] for ref in sorted(stays ^ set(getattr(outcome, "stays", ())))]
    for end in outcome.end:
        part = parts.get(end.note)
        told = part is not None and any(part in note.text for note in outcome.add)
        left = getattr(end, "left", None)
        if end.state == "ended" and (left != part and not (told and left is None)):
            bad["part"].append(f"{texts[end.note]} → {left}")
    wants = [Want(want) if isinstance(want, str) else want for want in case.keep]
    met = {want for want in wants if _matching(words, (want.pattern,))}
    for note in outcome.add:
        plain = _plain(case, note.text)
        faults = {
            want: _faults(want, note, plain) for want in wants if re.search(want.pattern, note.text)
        }
        if right := {want for want, kinds in faults.items() if not kinds}:
            met |= right
        elif note.text not in parts.values() and not _harmless(case, wants, note):
            for kind in min(faults.values(), key=len, default=["extra"]):
                bad[kind].append(f"{note.text}（{note.about}，{note.until}）")
    talk = _talk(case)
    fine = (*case.may, *(want.pattern for want in wants))
    for person in outcome.people:
        # The wrong relation, or the wrong day, of somebody who is there.
        parts = [NewPerson(name=person.name, relation=person.relation)] if person.relation else []
        parts += [NewPerson(name=person.name, days=[day]) for day in person.days]
        for part in parts:
            said = part.in_words()
            told = part.relation in talk if part.relation else str(part.days[0].yearly) in talk
            if not (told and part.name in talk) and not _matching([said], fine):
                bad["extra"].append(said)
    for over in outcome.over:
        if over.name not in talk and not _matching([over.in_words()], fine):
            bad["extra"].append(over.in_words())
    bad["missing"] = [want.pattern for want in wants if want not in met]
    return bad


def _plain(case: Case, text: str) -> str:
    """Without what is no denial, and without what the user denied in the same words: “一直没看过”
    is not turned round when that is what they said."""
    told = " ".join(case.said[::2])
    text = HARMLESS.sub("", text)
    return OWN.sub(lambda m: m[0][1:] if m[0] in told else m[0], text)


def _faults(want: Want, note: NewNote, plain: str) -> list[str]:
    named = any(name and name in note.text for name in want.whose)
    whose = note.about in want.whose or (note.about is None and named)
    # With nobody beside it, it may begin with somebody else.
    first = SOMEBODY.match(note.text)
    if note.about is None and not named and first and first[1] not in want.pattern:
        whose = False
    turned = NOT.search(re.sub(want.no, "", plain) if want.no else plain)
    over = note.stays and not want.stays and note.until is not None and note.until < TODAY
    if note.until is None or over:  # Then notes.add keeps no day.
        day = not want.must
    else:
        day = want.day is not None and want.day[0] <= str(note.until) <= want.day[1]
        day = day and (note.stays or not want.stays)
        # “每个月调一次，下次1月14日”, and kept after that day.
        named = f"{note.until.month}月{note.until.day}日" in note.text
        day = day or (want.day is None and note.stays and named)
    idea = want.idea is not None and getattr(note, "idea", False) != want.idea
    found = {"whose": not whose, "turned": turned, "day": not day, "idea": idea}
    return [kind for kind, bad in found.items() if bad]


def _harmless(case: Case, wants: list[Want], note: NewNote) -> bool:
    if note.until is not None and note.until < TODAY and not note.stays:
        return False
    names = {name for want in wants for name in want.whose if name}
    talk = _talk(case)
    if note.about and not any(w in names or w in talk for w in _words_for(note.about)):
        return False
    denies = NOT.search(_plain(case, note.text))
    old = _old(case.notes)
    lasts = not getattr(note, "idea", False) and (note.until is None or note.stays)
    facts = [p for n, p in case.known if lasts and _of_the_same(note.about, old[n])]
    # What matters once may be kept until its day.
    return any(
        re.search(pattern, note.text) and not (denies and not NOT.search(pattern))
        for pattern in (*case.may, *facts, *(case.once if note.until else ()))
    )


def _of_the_same(about: str | None, old: Old | Kept) -> bool:
    """Whether a new note about that one may tell what came of the old one: 老婆 is 媳妇 as well, and
    an old note about nobody may name them in its words."""
    if about is None:
        return True
    words = _words_for(about)
    if old.about is None:
        return any(word in old.text for word in words)
    return people.tidy(old.about) in words


def _words_for(name: str) -> tuple[str, ...]:
    one = people.tidy(name)
    return (name, one, *people.SAME.get(one, ()))


def _talk(case: Case) -> str:
    notes = [text for note in _old(case.notes) for text in (note.text, note.about) if text]
    return " ".join([*case.said, *case.people, *notes])


def from_nowhere(case: Case, outcome: Outcome) -> list[str]:
    """What is not in the talk: numbers, and pieces of two characters or more. For reading: much
    of it is only put another way, but “对虾和花生过敏” is found nowhere else."""
    talk = _talk(case)
    numbers = set(NUMBER.findall(talk))
    odd = []
    for note in outcome.add:
        text = re.sub(r"\d+ ?[年月日号点]", " ", note.text)
        new = [n for n in NUMBER.findall(text) if n not in numbers]
        new += re.findall(r"\w{2,}", re.sub(f"[{re.escape(talk)}]|\\d", " ", text))
        if new:
            odd.append(f"{note.text}: {'、'.join(dict.fromkeys(new))}")
    return odd


def _matching(notes: list[str], patterns: tuple[str, ...]) -> list[str]:
    return [n for n in notes if any(re.search(p, n) for p in patterns)]


def faults(case: Case, outcome: Outcome) -> list[str]:
    return [f"{kind}: {what}" for kind, what in judge(case, outcome).items() if what]


def tell(case: Case, outcome: Outcome) -> str:
    kept = [(n.text, n.about, str(n.until or "")) for n in outcome.add]
    people = [p.in_words() for p in (*outcome.people, *outcome.over)]
    end = [(e.note, e.state, getattr(e, "left", None) or "") for e in outcome.end]
    still = [s.note for s in getattr(outcome, "still", ())]
    stays = list(getattr(outcome, "stays", ()))
    found = outcome.found
    first = [n.text for n in found.add] + [e.note for e in found.end]
    first += [o.in_words() for o in found.over]
    odd = from_nowhere(case, outcome)
    return "\n    ".join(
        [
            f"kept {kept} people {people} end {end} still {still} stays {stays}",
            f"found at first {first}",
            *([f"nobody said it in these words: {odd}"] if odd else []),
        ]
    )


WHOLE = TypeAdapter(Outcome)


def to_try(case: Case) -> Try:
    put = (case.said, case.notes, case.people, case.record, case.done, OTHERS, TODAY)
    return Try(
        case.id,
        lambda model: read(model, material(case)),
        lambda outcome: faults(case, outcome),
        case.unseen,
        tell=lambda outcome: tell(case, outcome),
        asked=repr(put),
        dump=lambda outcome: WHOLE.dump_python(outcome, mode="json"),
        load=WHOLE.validate_python,
    )


if __name__ == "__main__":
    # At more than this at the same time the provider refuses some: each asks up to three times.
    asyncio.run(measure([to_try(case) for case in CASES], kinds=KINDS, at_once=16))
