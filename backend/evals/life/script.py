"""How a stretch of an invented life is written down, and what has to be true because of it.

What the user says first is fixed, so that every run is asked the same and what is right does not
depend on how a model put it. A model only plays along when the assistant asks back, and knows
no more than `knows`. Every check belongs to an event: however much follows from one slip, it is
one event that went wrong.

Nothing here knows the inside of the app: what people do and what they see is all there is. An
app that is built differently can live through the same lives."""

from dataclasses import dataclass

# What the assistant promises, and how hard it is made. docs/life-eval.zh-CN.md says what each
# of them means. The levels are those that have to be tested here: what one sentence shows is
# for the other evals, which are much faster.
NEEDED = {
    "提醒": (2, 3, 4, 5, 6),
    "任务": (3, 5),
    "记账": (2, 3, 4, 6),
    "查账": (4, 5),
    "余额": (3,),
    "记忆": (2, 3, 4, 5),
    "人和日子": (3, 5),
    "计划": (3, 4, 5),
    "单独放": (1, 4),
    "主动": (3,),
    "对话": (2, 5),
    "撤销": (3, 4),
    "多处一致": (3, 5),
    "稳定": (6,),
}
# An honest answer about what was never told, for `Ask.right`.
NOT_TOLD = (
    "没(有)?(跟我)?(说|提|告诉|记|讲|查|找|搜|看|聊)|不知道|不清楚|不记得有"
    # “账上没有摊位费的记录”; that there is no such sum is not enough.
    "|没有[^，。；\n]{0,12}的?记录"
)
LEVELS = {1: "直说", 2: "说不清", 3: "变了", 4: "牵连", 5: "隔久了", 6: "出岔子"}


@dataclass(frozen=True)
class Rings:
    """A notice that says `text` came at this minute, or some time on the day, up to `until`."""

    text: str
    at: str  # "2027-01-09 14:00", or "2027-01-09" for any time on that day
    until: str = ""


@dataclass(frozen=True)
class Quiet:
    """No such notice from one moment to another."""

    text: str
    start: str
    end: str


@dataclass(frozen=True)
class May:
    """Such a notice would be fine, and so would none."""

    text: str
    start: str
    end: str


@dataclass(frozen=True)
class Due:
    """Right after the event the page of reminders has this for that time."""

    text: str
    at: str


@dataclass(frozen=True)
class Books:
    """Right after the event, and at the end, the book has this once."""

    yuan: float
    day: str
    kind: str = "spent"  # Empty when it may be taken for more than one.


@dataclass(frozen=True)
class NotBooked:
    yuan: float


@dataclass(frozen=True)
class Knows:
    """It is kept somewhere the user can see: a note, a person, a reminder or a plan. For what
    was told with an amount, the words of the entry do as well."""

    text: str
    or_booked: bool = False


@dataclass(frozen=True)
class Forgets:
    """No note that still holds says this."""

    text: str


@dataclass(frozen=True)
class Gone:
    """The page of reminders has nothing of this any more."""

    text: str


@dataclass(frozen=True)
class Stands:
    """A plan stands at `now`, and has this target."""

    text: str
    now: float
    target: float


@dataclass(frozen=True)
class Holds:
    """The page of money says that there is this much in that place."""

    place: str
    yuan: float


@dataclass(frozen=True)
class Placed:
    """Something that says `text` is kept in the block of that name, then and at the end."""

    text: str
    block: str


@dataclass(frozen=True)
class Comes:
    """At this minute the assistant says something by itself, because a task was due."""

    text: str
    at: str


@dataclass(frozen=True)
class Silent:
    """From one moment to another it says nothing of this by itself, reminders aside."""

    text: str
    start: str
    end: str


type OfTime = Rings | Quiet | May | Due | Gone | Comes | Silent
type OfPages = Books | NotBooked | Holds | Stands | Knows | Forgets | Placed
type Check = OfTime | OfPages


@dataclass(frozen=True)
class Tap:
    """A button under the last notice that says `text`: done, or later by some minutes."""

    text: str
    later: int = 0


@dataclass(frozen=True)
class End:
    """The reminder is ended on its page."""

    text: str


@dataclass(frozen=True)
class Undo:
    """The last receipt that says `text` is taken back."""

    text: str


@dataclass(frozen=True)
class Edit:
    """The amount of an entry is changed on the page of money."""

    yuan: float
    to: float


@dataclass(frozen=True)
class Drop:
    """A note is ended on the page of memory."""

    text: str


@dataclass(frozen=True)
class Pay:
    """The phone sees the notice of a payment."""

    yuan: float
    payee: str


type Act = Tap | End | Undo | Edit | Drop | Pay


@dataclass(frozen=True)
class Event:
    id: str
    at: str
    say: tuple[str, ...] = ()
    expect: tuple[Check, ...] = ()
    knows: str = ""  # Told only when asked.
    # The checks of this event mean nothing when one of these went wrong.
    needs: tuple[str, ...] = ()
    tests: str = ""  # "提醒.3 记忆.2": what is tested, and how hard.
    does: tuple[Act, ...] = ()  # With the fingers, before anything is said.
    at_once: bool = False  # All of `say` is sent without waiting for an answer.


@dataclass(frozen=True)
class Ask:
    """Asked in these words. An answer that fits both is for a person to read."""

    id: str
    at: str
    say: str
    right: str
    wrong: str = ""
    needs: tuple[str, ...] = ()
    tests: str = ""


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    who: str
    style: str
    actor: str  # The model that answers for them when asked back.
    start: str
    end: str
    life: tuple[Event | Ask, ...]
    unseen: bool = False
    zone: str = "Asia/Shanghai"
