"""Looking through the payments for what they have in common: finding, counting, comparing.

Everything here works on payments that were read before, so the same question can be asked again
later to see whether the answer still holds. What is nobody's business to draw conclusions from
is left out when they are read, so that it is in no list and in no sum."""

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.money.bill_rules import BETWEEN_PEOPLE, GIFTS
from app.domains.money.book import zone_of
from app.domains.money.models import CHINA, SPENDING, Entry, PaymentNotice
from app.domains.money.same import waiting
from app.domains.money.totals import between, yuan
from app.domains.money.words import CATEGORIES, WORDS, likely

# No conclusions from these, whoever draws them.
PRIVATE = ("医疗", "人情")
# fmt: off
PRIVATE_WORDS = (
    *WORDS["医疗"], "药", "医", "诊", "验孕", "早孕", "排卵", "避孕", "计生", "安全套", "成人用品", "情趣", "心理咨询",
    "精神", "贷", "借款", "还款", "分期", "催收", "律师", "法院", "彩票", "寺", "教会", "捐",
)
# fmt: on
TIMES = {"凌晨": range(0, 6), "上午": range(6, 11), "中午": range(11, 14), "下午": range(14, 18)}
TIMES |= {"晚上": range(18, 23), "深夜": range(23, 24)}
WEEKDAYS = "一二三四五六日"
GROUPS, LISTED = 15, 40

By = Literal["店", "分类", "月", "星期", "时段"]


@dataclass(frozen=True)
class Payment:
    id: int
    day: date
    # None when nobody told the time.
    hour: int | None
    cents: int  # Below zero for what was paid back.
    payee: str | None
    # What was bought, in the words of the bill, and what the user said of it.
    item: str | None
    text: str | None
    category: str | None

    @property
    def shop(self) -> str:
        return self.payee or self.text or "没写"

    @property
    def words(self) -> str:
        return " ".join(filter(None, (self.payee, self.item, self.text))).casefold()


class Where(BaseModel):
    """Which payments. What is not given does not matter."""

    first: date | None = Field(None, description="从哪天")
    last: date | None = Field(None, description="到哪天，那天也算")
    words: str | None = Field(
        None, max_length=40, description="店名、商品或说明里有这个词；几个词用空格隔开，有一个就算"
    )
    category: Literal[*CATEGORIES, "未分类"] | None = None
    weekdays: list[Annotated[int, Field(ge=1, le=7)]] = Field(
        default_factory=list, description="星期几，1 是星期一，7 是星期日"
    )
    from_hour: int | None = Field(None, ge=0, le=23, description="从几点")
    to_hour: int | None = Field(
        None, ge=0, le=24, description="到几点以前；比 from_hour 小就是跨过半夜，如 23 到 5"
    )
    least: float | None = Field(None, description="至少多少元")
    most: float | None = Field(None, description="最多多少元")

    @property
    def timed(self) -> bool:
        return self.from_hour is not None or self.to_hour is not None

    @property
    def narrowed(self) -> bool:
        """Whether it says when in the day or week, or how much: of how many is worth telling."""
        return self.timed or bool(self.weekdays) or self.least is not None or self.most is not None

    def wide(self) -> "Where":
        """The same without that."""
        return Where(first=self.first, last=self.last, words=self.words, category=self.category)

    def on(self, first: date, last: date) -> "Where":
        return self.model_copy(update={"first": first, "last": last})


@dataclass(frozen=True)
class Read:
    """What was spent and paid back, oldest first. What may be the same payment twice is in none
    of these: it does not count anywhere yet."""

    payments: list[Payment]
    # Left out as private, and of these what went to people, for no other eyes than the user's.
    private: int
    to_people: list[Payment]
    # Those that a bill after a certain one tells of.
    fresh: frozenset[int]


def read(session: Session, user_id: UUID, first: date, last: date, since_bill: int = 0) -> Read:
    entries = [e for e in between(session, user_id, first, last) if e.kind in SPENDING]
    waits = waiting(session, entries)
    entries = [e for e in entries if e.id not in waits]
    lines: dict[int, list[PaymentNotice]] = defaultdict(list)
    told = select(PaymentNotice).where(
        PaymentNotice.user_id == user_id,
        PaymentNotice.entry_id.is_not(None),
    )
    wanted, someone = {e.id for e in entries}, set()
    for line in session.scalars(told.order_by(PaymentNotice.id)):
        if line.payee and to_a_person(line):
            someone.add(line.payee)
        if line.entry_id in wanted:
            lines[line.entry_id].append(line)
    here = zone_of(session, user_id)
    found, people = [], []
    for entry in reversed(entries):
        told_by, payment = lines[entry.id], _payment(entry, lines[entry.id], here)
        if not private(entry, told_by, someone):
            found.append(payment)
        elif entry.payee and (
            any(to_a_person(line) for line in told_by) or _known(entry, told_by, someone)
        ):
            people.append(payment)
    fresh = {id for id, some in lines.items() if any((x.bill_id or 0) > since_bill for x in some)}
    return Read(found, len(entries) - len(found), people, frozenset(fresh))


def _payment(entry: Entry, lines: Sequence[PaymentNotice], here: ZoneInfo) -> Payment:
    billed = [line for line in lines if line.bill_id]
    # The day of a line in a bill is the day in China, and its hour has to go with it.
    zone = CHINA if billed else here
    return Payment(
        entry.id,
        entry.day,
        entry.at.astimezone(zone).hour if entry.at else None,
        entry.cents if entry.kind == "spent" else -entry.cents,
        entry.payee,
        next((line.item for line in billed if line.item), None),
        entry.text,
        entry.category,
    )


def to_a_person(line: PaymentNotice) -> bool:
    """As far as it is known. A notification does not say, and neither do all bills."""
    if line.bill_id is None or _own_code(line):
        return False
    # What came back from a person is not marked as such: there it is for its words to say.
    return bool(line.person) or any(word in line.words for word in (*BETWEEN_PEOPLE, *GIFTS))


def _own_code(line: PaymentNotice) -> bool:
    """A small shop with the code of its owner."""
    return "二维码" in line.words and likely(line.payee) is not None


def private(entry: Entry, lines: Iterable[PaymentNotice], people: Collection[str] = ()) -> bool:
    """`people`: whom other lines have shown to be some."""
    lines = list(lines)
    if entry.category in PRIVATE or any(line.category in PRIVATE for line in lines):
        return True
    if any(to_a_person(line) for line in lines) or _known(entry, lines, people):
        return True
    said = [entry.text, entry.payee, *(w for line in lines for w in (line.payee, line.item))]
    words = " ".join(filter(None, said)).casefold()
    return any(word in words for word in PRIVATE_WORDS)


def _known(entry: Entry, lines: Sequence[PaymentNotice], people: Collection[str]) -> bool:
    return entry.payee in people and not any(_own_code(line) for line in lines)


def matching(payments: Iterable[Payment], where: Where) -> list[Payment]:
    words = (where.words or "").casefold().split()

    def fits(p: Payment) -> bool:
        return (
            (where.first is None or p.day >= where.first)
            and (where.last is None or p.day <= where.last)
            and (not words or any(word in p.words for word in words))
            and (where.category is None or (p.category or "未分类") == where.category)
            and (not where.weekdays or p.day.isoweekday() in where.weekdays)
            and (not where.timed or _in_hours(p.hour, where.from_hour, where.to_hour))
            and (where.least is None or abs(p.cents) >= where.least * 100)
            and (where.most is None or abs(p.cents) <= where.most * 100)
        )

    return [p for p in payments if fits(p)]


def _in_hours(hour: int | None, begins: int | None, ends: int | None) -> bool:
    if hour is None:
        return False
    begins, ends = begins or 0, 24 if ends is None else ends
    return begins <= hour < ends if begins < ends else hour >= begins or hour < ends


@dataclass(frozen=True)
class Sum:
    times: int
    days: int
    cents: int

    def shown(self) -> dict[str, object]:
        mean = yuan(round(self.cents / self.times)) if self.times else None
        shown = {"times": self.times, "days": self.days, "total": yuan(self.cents)}
        return shown | ({"mean": mean} if mean else {})


def add(payments: Collection[Payment]) -> Sum:
    """Times and days are of what was bought; what came back is only taken off the total."""
    bought = [p for p in payments if p.cents > 0]
    return Sum(len(bought), len({p.day for p in bought}), sum(p.cents for p in payments))


def _time(p: Payment) -> str:
    if p.hour is None:
        return "不知道几点"
    return next(name for name, hours in TIMES.items() if p.hour in hours)


GROUPED: dict[str, Callable[[Payment], str]] = {
    "店": lambda p: p.shop,
    "分类": lambda p: p.category or "未分类",
    "月": lambda p: f"{p.day:%Y-%m}",
    "星期": lambda p: f"星期{WEEKDAYS[p.day.weekday()]}",
    "时段": _time,
}
IN_ORDER = {
    "月": None,
    "星期": [f"星期{day}" for day in WEEKDAYS],
    "时段": [*TIMES, "不知道几点"],
}


def grouped(payments: Iterable[Payment], by: By) -> list[tuple[str, Sum]]:
    """Months, weekdays and times in their order, the rest by how often."""
    groups: dict[str, list[Payment]] = defaultdict(list)
    for payment in payments:
        groups[GROUPED[by](payment)].append(payment)
    sums = [(name, add(some)) for name, some in groups.items()]
    if by in IN_ORDER:
        order = IN_ORDER[by]
        return sorted(sums, key=lambda one: order.index(one[0]) if order else one[0])
    return sorted(sums, key=lambda one: (-one[1].times, -one[1].cents, one[0]))


def find(payments: Sequence[Payment], where: Where) -> dict[str, object]:
    found = matching(payments, where)
    shown = {"found": add(found).shown(), "payments": [line(p) for p in found[-LISTED:]]}
    if len(found) > LISTED:
        shown["left_out"] = f"更早的 {len(found) - LISTED} 笔没有列出"
    return shown


def count(payments: Sequence[Payment], where: Where, by: By | None = None) -> dict[str, object]:
    found = matching(payments, where)
    shown: dict[str, object] = {"found": add(found).shown()}
    if where.narrowed:
        every = matching(payments, where.wide())
        shown["of_all"] = add(every).shown()
        if where.timed and (unknown := sum(p.hour is None for p in every)):
            shown["no_time"] = f"另有 {unknown} 笔不知道几点"
    if by:
        groups = grouped(found, by)
        shown["groups"] = {name: sum_.shown() for name, sum_ in groups[:GROUPS]}
        if len(groups) > GROUPS:
            shown["left_out"] = f"还有 {len(groups) - GROUPS} 组没有列出"
    return shown


def compare(
    payments: Sequence[Payment],
    where: Where,
    before: tuple[date, date],
    after: tuple[date, date],
    covered: Callable[[date, date], bool],
) -> dict[str, object]:
    """The same in two stretches of time. Not when one of them lacks a bill: what is not in the
    book would look like something the user stopped doing."""
    if lacking := [f"{a} 到 {b}" for a, b in (before, after) if not covered(a, b)]:
        return {"not_comparable": f"{'、'.join(lacking)} 的账单不全，不能比"}
    shown: dict[str, object] = {}
    for name, (first, last) in (("before", before), ("after", after)):
        found = add(matching(payments, where.on(first, last)))
        days = (last - first).days + 1
        shown[name] = found.shown() | {
            "of_days": days,
            "times_in_30_days": round(found.times * 30 / days, 1),
            "total_in_30_days": yuan(round(found.cents * 30 / days)),
        }
    return shown


def line(p: Payment) -> str:
    """12月23日 星期三 12点 某面馆 牛肉面 28.50 餐饮"""
    parts = [f"{p.day} 星期{WEEKDAYS[p.day.weekday()]}"]
    if p.hour is not None:
        parts.append(f"{p.hour}点")
    parts += dict.fromkeys(filter(None, (p.payee, p.item, p.text)))
    parts.append(yuan(p.cents) if p.cents > 0 else f"退回 {yuan(-p.cents)}")
    if p.category:
        parts.append(p.category)
    return " ".join(parts)
