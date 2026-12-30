"""Reading a piece of the chat for notes: what the model finds, and the rules on what of it may
be kept. Nothing here touches the database, so evals/notes.py runs exactly this.

Two steps. The first looks at every kept note and asks whether it still holds, and at what was
said and asks what is new. The second takes what the first came up with apart: who said each
detail, and whether the reason given really bears on the note. The rules know nothing about any
subject:

- the quote has to be in the user's own words;
- a detail only the assistant said, or nobody, is not kept;
- a note that differs from what is on record is not kept, unless the user said it changed;
- arrangements for one occasion are not kept, but what is settled in something that takes months
  is, and an event only until its day;
- what they would like to do some day is kept, but as no more than that.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field

from app.core.dates import WEEKDAYS, Yearly
from app.domains.memory.models import NOTE
from app.domains.memory.people import SAME, SOMEBODY, is_user, tidy
from app.domains.memory.prompts import CHECK_END, CHECK_NEW, READ
from app.llm.ask import ask_json
from app.llm.model import Model

DONE = "done"
# An event nobody gave a day for: ask again after a while.
UNDATED = timedelta(days=60)
# More than this at once is more likely a misreading than news.
MOST_ENDED = 5
# Where a note can be taken apart, and what ties a part to the others.
PARTS = re.compile(r"[，；;。]|(?<!\d),|,(?!\d)")
BOUND = re.compile("如果|要是|除|只要|的话")
LEANS = re.compile("^(但|不过|所以|因为|而|否则|不然|其他|其余|还|就|才|并)|也")
# Somebody a part begins with, who need not be on record.
SUBJECT = re.compile(
    r"^[小老阿]\w|儿子|孩子|娃|宝宝|室友|舍友|[表堂][哥姐弟妹]|侄|外甥|岳|婆|公公|嫂|姑|姨|舅|叔|伯"
    "|师傅|徒弟|搭档|前任|前夫|前妻|他|她"
)
NOTHING = {"", "null", "none", "无", "没有", "空"}


@dataclass(frozen=True)
class Passage:
    ref: str  # "u1" for the user's, "a2" for the assistant's
    text: str
    said: date

    @property
    def by_user(self) -> bool:
        return self.ref.startswith("u")


@dataclass(frozen=True)
class Kept:
    ref: str  # "n12"
    text: str
    said: date
    about: str | None = None
    until: date | None = None
    doubted: bool = False
    # Noted in this very piece of the chat, at the user's word, with a last day. Whether it matters
    # after that day as well nobody has asked yet.
    told: bool = False
    idea: bool = False


@dataclass(frozen=True)
class Material:
    today: date
    passages: tuple[Passage, ...]
    notes: tuple[Kept, ...] = ()
    people: tuple[str, ...] = ()
    before: tuple[Passage, ...] = ()
    done: tuple[str, ...] = ()
    record: tuple[str, ...] = ()
    # What the user undid of what was stored from these passages.
    taken_back: tuple[str, ...] = ()


def _day(value: object) -> object:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else value
    except ValueError:
        return None


def _text(value: object) -> object:
    # Now and then a note comes back whole where only its words were asked for.
    return value.get("text") if isinstance(value, dict) else value


def _left(value: object) -> object:
    """Asked for several things it answers with a list now and then, and says 无 for nothing."""
    if isinstance(value, list):
        value = "，".join(str(_text(one)) for one in value)
    value = _text(value)
    return None if not isinstance(value, str) or _plain(value) in NOTHING else value


def _wellmade(value: object) -> object:
    """This only takes away a doubt: an odd one is let go, rather than all that was found."""
    items = value if isinstance(value, list) else []
    return [
        {key: str(one.get(key) or "") for key in ("note", "ref", "quote")}
        for one in items
        if isinstance(one, dict)
    ]


Day = Annotated[date | None, BeforeValidator(_day)]


class NewNote(BaseModel):
    text: str
    ref: str = ""
    quote: str = ""
    about: str | None = None
    until: Day = None
    replaces: str | None = None
    # Whether it matters after that day as well. Found by the check, not said by the first step.
    stays: bool = False
    # Whether it is only something they would like to do some day. Found by the check, too.
    idea: bool = False


class NewDay(BaseModel):
    what: str = "生日"
    month: int
    day: int
    year: int | None = None
    lunar: bool = False

    @property
    def yearly(self) -> Yearly:
        return Yearly(self.month, self.day, self.lunar, self.year)


class NewPerson(BaseModel):
    name: str
    relation: str | None = None
    days: list[NewDay] = Field(default_factory=list)
    ref: str = ""
    quote: str = ""

    def in_words(self) -> str:
        parts = [f"{self.name}是{self.relation}"] if self.relation else []
        whose = "用户自己" if is_user(self.name) else self.name
        parts += [f"{whose}的{day.what}是{day.yearly}" for day in self.days if day.yearly.exists]
        return "，".join(parts)


class Over(BaseModel):
    """A day nobody should bring up any more: she has died, they are divorced."""

    name: str
    what: str
    ref: str = ""
    quote: str = ""

    def in_words(self) -> str:
        return f"以后不要再提起{self.name}的{self.what}"


class Ending(BaseModel):
    note: str
    state: Literal["ended", "doubtful"]
    ref: str = ""
    quote: str | None = ""
    # The model did not say it: something is to take the place of the note.
    implied: bool = False
    # Of a note that says several things, what still holds. Found by the check.
    left: str | None = None
    # The note there is already that says what came of it.
    now: Annotated[str | None, BeforeValidator(_text)] = None
    # It was a plan, it was carried out, and so it has been ever since. Found by the check.
    lasts: bool = False


class Still(BaseModel):
    """What was in doubt is as it was, the user says; or they came back to an idea of theirs."""

    note: str
    ref: str = ""
    quote: str = ""


class Read(BaseModel):
    end: list[Ending] = Field(default_factory=list)
    still: Annotated[list[Still], BeforeValidator(_wellmade)] = Field(default_factory=list)
    add: list[NewNote] = Field(default_factory=list)
    people: list[NewPerson] = Field(default_factory=list)
    over: list[Over] = Field(default_factory=list)


class _Detail(BaseModel):
    text: str = ""
    source: str = Field(default="none", alias="from")
    ref: str | None = None


class _Finding(BaseModel):
    id: int
    details: list[_Detail] = Field(default_factory=list)
    fits: bool = True
    use: str = "once"
    until: Day = None
    fixed: Annotated[str | None, BeforeValidator(_text)] = None


class _Findings(BaseModel):
    notes: list[_Finding]


class _Claim(BaseModel):
    id: int
    shows: bool = False
    lasts: bool | None = None
    left: Annotated[str | None, BeforeValidator(_left)] = None


class _Claims(BaseModel):
    claims: list[_Claim]


@dataclass(frozen=True)
class Outcome:
    end: tuple[Ending, ...] = ()
    still: tuple[Still, ...] = ()
    add: tuple[NewNote, ...] = ()
    people: tuple[NewPerson, ...] = ()
    over: tuple[Over, ...] = ()
    # Of the notes there are already, those that matter after their day.
    stays: tuple[str, ...] = ()
    # What the first step found, for looking into mistakes.
    found: Read = field(default_factory=Read)


async def read(model: Model, material: Material) -> Outcome:
    found = await ask_json(model, "read notes", READ, _as_data(material), Read)
    sound = _with_real_quotes(material, found)
    # One after the other: what is new is held against what still holds.
    end = await _check_endings(model, material, sound)
    add, people, stays = await _check_new(model, material, sound, end)
    end = _nothing_lost(material, sound.add, add, end)
    end = _with_successor(material, sound.add, add, end)
    # Not checked a second time are `still`, which only takes away a doubt, and `over`: the day has
    # to be there, and the user can undo it.
    over = tuple(sound.over)
    return Outcome(settled(end, add), tuple(sound.still), add, people, over, stays, found)


def _nothing_lost(
    material: Material, found: Sequence[NewNote], add: Sequence[NewNote], end: Sequence[Ending]
) -> tuple[Ending, ...]:
    """The new note may have been to say a part of the old one again, and then have been cut down
    to what is new. Then the old one is in doubt, not over."""
    texts = {n.ref: n.text for n in material.notes}
    before = {n.replaces: _plain(n.text) for n in found if n.replaces}
    after = {n.replaces: _plain(n.text) for n in add if n.replaces}

    def one(ending: Ending) -> Ending:
        first, last = before.get(ending.note, ""), after.get(ending.note)
        if ending.state != "ended" or ending.left or last is None or last == first:
            return ending
        parts = [_plain(part) for part in PARTS.split(texts[ending.note])]
        lost = any(part and part in first and part not in last for part in parts)
        return ending.model_copy(update={"state": "doubtful"}) if lost else ending

    return tuple(map(one, end))


def _with_successor(
    material: Material, found: Sequence[NewNote], add: Sequence[NewNote], end: Sequence[Ending]
) -> tuple[Ending, ...]:
    """“定下九月搬去河西” goes when “搬去了河西” is there. Without that, the old plan is all that
    tells where he lives, and stays as it is. So it does when the new one was cut down: “住在河西，
    认识了不少人” may have lost just that."""
    gone = {e.note for e in end}
    there = {n.ref for n in material.notes} - gone
    whole = {_plain(n.text) for n in found}
    new = {n.replaces for n in add if _plain(n.text) in whole}
    return tuple(e for e in end if not e.lasts or e.note in new or e.now in there)


def settled(end: Sequence[Ending], add: Sequence[NewNote]) -> tuple[Ending, ...]:
    """A note that was to make way for another, which then was not kept, is only in doubt: ended,
    there would be nothing left of either. And what the other one says as well is not left."""
    new = {note.replaces: _plain(note.text) for note in add}

    def one(ending: Ending) -> Ending:
        if ending.implied and ending.note not in new:
            return ending.model_copy(update={"state": "doubtful", "left": None})
        if ending.left and _plain(ending.left) in new.get(ending.note, ""):
            return ending.model_copy(update={"left": None})
        return ending

    return tuple(map(one, end))


def _as_data(material: Material) -> dict[str, Any]:
    return {
        "today": material.today,
        "people": material.people,
        "notes": [
            {"id": n.ref, "text": n.text, "said": n.said}
            | ({"about": n.about} if n.about else {})
            | ({"until": n.until} if n.until else {})
            | ({"doubted": True} if n.doubted else {})
            | ({"idea": True} if n.idea else {})
            for n in material.notes
        ],
        "before": [_passage(p) for p in material.before],
        "passages": [_passage(p) for p in material.passages],
        "done": material.done,
        "record": material.record,
        "taken_back": material.taken_back,
    }


def _passage(passage: Passage) -> dict[str, Any]:
    who = "用户" if passage.by_user else "助手"
    return {"ref": passage.ref, "who": who, "said": _dated(passage.said), "text": passage.text}


def _dated(day: date) -> str:
    """With the day of the week: left to find it out, the model gets “下下周一” wrong or lets
    it go."""
    return f"{day}（星期{WEEKDAYS[day.weekday()]}）"


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def _whom(about: str | None) -> str | None:
    return None if is_user(about) else tidy(about) or None


def _with_real_quotes(material: Material, found: Read) -> Read:
    said = {p.ref: _plain(p.text) for p in material.passages if p.by_user}
    kept = {n.ref: (_whom(n.about), _plain(n.text)) for n in material.notes}

    def real(item) -> bool:
        quote = _plain(item.quote or "")
        if item.ref not in said and quote:
            # The right words under the wrong number.
            item.ref = next((ref for ref, text in said.items() if quote in text), item.ref)
        return bool(quote) and quote in said.get(item.ref, "")

    end = [
        e for e in found.end if e.note in kept and (real(e) or (e.ref == DONE and material.done))
    ]
    add = [n for n in found.add if n.text.strip() and len(n.text) <= NOTE and real(n)]
    for note in add:
        if note.replaces not in kept:
            note.replaces = None
            continue
        whom, text = kept[note.replaces]
        # “不是我，是我妈”: the same words, and it is not the same.
        other = _plain(note.text) != text or (note.about and _whom(note.about) != whom)
        if other and note.replaces not in {e.note for e in end}:
            # What it replaces has to pass the check on endings like any other.
            this = (_whom(note.about), _plain(note.text))
            there = any(ref != note.replaces and one == this for ref, one in kept.items())
            ending = Ending(note=note.replaces, state="ended", ref=note.ref, quote=note.quote)
            end.append(ending.model_copy(update={"implied": not there}))
    for person in found.people:
        if is_user(person.name) or is_user(person.relation):
            person.name, person.relation = "我", None
        for day in person.days:
            if re.fullmatch("(我的)?([农阴公阳新]历)?生日", day.what):
                day.lunar = day.lunar or bool(re.search("[农阴]历", day.what))
                day.what = "生日"
    people = [p for p in found.people if p.in_words() and real(p)]
    open_ = {n.ref for n in material.notes if n.doubted or n.idea} - {e.note for e in end}
    # Not made anew: that would look at the shape of everything once more.
    return found.model_copy(
        update={
            "end": end,
            "still": [s for s in found.still if s.note in open_ and real(s)],
            "add": add,
            "people": people,
            "over": [o for o in found.over if real(o)],
        }
    )


async def _check_endings(model: Model, material: Material, found: Read) -> tuple[Ending, ...]:
    if not (endings := found.end):
        return ()
    known = {n.ref: n for n in material.notes}
    new = {e.note: known[e.now].text for e in endings if e.now in known and e.now != e.note}
    new |= {n.replaces: n.text for n in found.add if n.replaces}
    whose = _whose(material)
    claims = [
        {"id": n, "note": known[e.note].text}
        | ({"about": who} if (who := whose(known[e.note])) else {})
        | ({"new": new[e.note]} if e.note in new else {})
        | ({"words": e.quote} if e.quote else {"done": material.done})
        for n, e in enumerate(endings, 1)
    ]
    chat = [_passage(p) for p in material.passages]
    asked = {"chat": chat, "record": [*material.people, *material.record], "claims": claims}
    shown = {
        c.id: c
        for c in (await ask_json(model, "check ended notes", CHECK_END, asked, _Claims)).claims
        if c.shows
    }
    ended = 0
    kept = []
    for n, ending in enumerate(endings, 1):
        if n not in shown:
            continue
        more: dict[str, Any] = {"lasts": bool(shown[n].lasts)}
        if ending.state == "ended" and shown[n].left:
            left = _rest(known[ending.note], shown[n].left, material)
            more |= {"left": left} if left else {"state": "doubtful"}
        elif ending.state == "ended":
            ended += 1
            more |= {"state": "doubtful"} if ended > MOST_ENDED else {}
        kept.append(ending.model_copy(update=more))
    return tuple(kept)


def _rest(note: Kept, left: str, material: Material) -> str | None:
    """What is left of a note, if that is some whole parts of it and stands by itself. Leaving out
    single words can turn it round: “不能吃海鲜，花生也不行”."""
    parts = [part.strip() for part in PARTS.split(note.text) if part.strip()]
    wanted = [_plain(part) for part in PARTS.split(left) if part.strip()]
    stay, go = [], []
    for part in parts:
        if wanted and _plain(part) == wanted[0]:
            wanted.pop(0)
            stay.append(part)
        else:
            go.append(part)
    if wanted or not stay or not go:
        return None
    if any(BOUND.search(part) for part in go) or any(LEANS.search(part) for part in stay):
        return None
    if note.about is None:
        # “妈妈膝盖不好，爱吃甜的”: without the first, it would be the user who does.
        somebody = _somebody(material)
        if any(map(somebody, go)) and not all(map(somebody, stay)):
            return None
    return "，".join(stay)


def _somebody(material: Material) -> Callable[[str], bool]:
    """Whether some words are, or may be, about another person than the user."""
    names = {name for line in material.people for name in _names(line)} | set(SAME) | SOMEBODY
    return lambda words: bool(SUBJECT.search(words)) or any(name in words for name in names)


def _whose(material: Material) -> Callable[[Kept | NewNote], str]:
    """Whom a note is about, told in so many words: “不能吃辣” by itself was read as if it had the
    brother of the user in it as well. Empty when the note itself may name somebody."""
    somebody = _somebody(material)
    return lambda note: note.about or ("" if somebody(note.text) else "用户自己")


def _names(line: str) -> set[str]:
    """Of 阿青（老婆，也叫青青、小青）生日3月8日 all but the day."""
    name, _, more = line.partition("（")
    if not more:
        name = re.split("生日|结婚|纪念", line)[0]
    others = re.split("，|、", more.partition("）")[0].replace("也叫", ""))
    return {one.strip() for one in (name, *others)} - {""}


async def _check_new(
    model: Model, material: Material, found: Read, end: Sequence[Ending]
) -> tuple[tuple[NewNote, ...], tuple[NewPerson, ...], tuple[str, ...]]:
    told = [note for note in material.notes if note.told]
    # “弟弟是左撇子” looked like something long known beside “左撇子”, about the user, though that
    # was what they had just put right. It stays there to be read: what they did not speak of, as
    # the day of the month, is found nowhere else. One made in this talk is ended by no word of it.
    whose = _whose(material)
    wrong = {e.note: e.left for e in end if e.state == "ended"} if found.add else {}

    def mark(note: Kept) -> str:
        if note.ref not in wrong or note.told:
            return ""
        left = wrong[note.ref]
        return f"［用户刚说这条不对了{f'，只有“{left}”还成立' if left else ''}］"

    items: list[NewNote | NewPerson | Kept] = [*found.add, *found.people, *told]
    if not items:
        return (), (), ()
    asked = {
        "today": material.today,
        "passages": [_passage(p) for p in (*material.before, *material.passages)],
        "record": [
            *material.people,
            *material.record,
            *(
                f"{n.said} 记的{f'（{who}）' if (who := whose(n)) else ''}：{n.text}{mark(n)}"
                for n in material.notes
                # What is only asked about itself is no record of it.
                if not n.told or found.add or found.people
            ),
        ],
        "notes": [
            {"id": n, "text": item.in_words()}
            if isinstance(item, NewPerson)
            else {"id": n, "text": item.text}
            | ({"until": item.until} if item.until else {})
            | ({"about": who} if (who := whose(item)) else {})
            for n, item in enumerate(items, 1)
        ],
    }
    findings = {
        f.id: f
        for f in (await ask_json(model, "check new notes", CHECK_NEW, asked, _Findings)).notes
    }
    add, people, stays = [], [], []
    for n, item in enumerate(items, 1):
        finding = findings.get(n)
        if finding is None:
            continue
        if isinstance(item, Kept):
            if finding.use == "lasting":
                stays.append(item.ref)
        elif isinstance(item, NewPerson):
            if _sound(finding, material):
                people.append(item)
        elif (note := _allowed(item, finding, material)) is not None:
            add.append(note)
    return tuple(add), tuple(people), tuple(stays)


def _grounded(detail: _Detail, material: Material) -> bool:
    if detail.source == "record":
        return bool(material.people or material.record or material.notes)
    if detail.source not in ("user", "agreed"):
        return False
    everything = (*material.before, *material.passages)
    place = next((n for n, p in enumerate(everything) if p.ref == detail.ref), None)
    if place is None or not everything[place].by_user:
        return False
    # Accepting needs something before it to accept.
    return detail.source == "user" or any(not p.by_user for p in everything[:place])


def _sound(finding: _Finding, material: Material) -> bool:
    return (
        bool(finding.details)
        and finding.fits
        and all(_grounded(detail, material) for detail in finding.details)
    )


def _allowed(note: NewNote, finding: _Finding, material: Material) -> NewNote | None:
    """The note, the part of it that may be kept, or nothing."""
    if _sound(finding, material):
        if finding.use == "lasting":
            return note.model_copy(update={"stays": True})
        if finding.use == "idea":  # A day it had would be a guess: nothing is settled.
            return note.model_copy(update={"idea": True, "until": None})
        if finding.use in ("plan", "part"):
            return note.model_copy(update={"until": finding.until or note.until})
        if finding.use == "event":
            until = finding.until or note.until or material.today + UNDATED
            return note.model_copy(update={"until": until})
    fixed = " ".join((finding.fixed or "").split())
    failed = [d.text for d in finding.details if not _grounded(d, material)]
    if (
        not fixed
        or fixed == note.text
        or len(fixed) > NOTE
        or any(text and text in fixed for text in failed)
    ):
        return None
    # The day it ended may have been the very thing that was wrong.
    idea = finding.use == "idea"
    more = {
        "until": None if idea else finding.until,
        "stays": finding.use == "lasting",
        "idea": idea,
    }
    return note.model_copy(update={"text": fixed} | more)
