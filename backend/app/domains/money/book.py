"""The book: one entry for each payment, whether the user told of it, a notice did, or both.

The same payment is often heard of twice, seldom in the same words and often with a rounded
amount. When the amounts are equal and the time fits, it is one payment. When they are only
near, nobody can know: the later one is asked about or shown beside the total, never quietly
added and never quietly dropped."""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from itertools import combinations
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.core.clock import now
from app.core.errors import NotDone
from app.core.text import one_line
from app.domains.money.models import IN, OUT, PAYEE, TEXT, Entry, PaymentNotice
from app.domains.money.words import CATEGORIES, likely
from app.kernel.changes import Change, record

# Said a moment before the notice says it happened; an hour before is another payment.
SAID_BEFORE = timedelta(minutes=5)
# Said after midnight of what was paid before it.
SAID_AFTER = timedelta(hours=6)
NEAR = 0.1
SPENDING = ("spent", "refund")
KINDS = {
    "spent": "支出",
    "refund": "退款",
    "earned": "收入",
    "moved_out": "转出",
    "moved_in": "转入",
    "received": "收到",
}


def zone_of(session: Session, user_id: UUID) -> ZoneInfo:
    return ZoneInfo(session.get_one(User, user_id).timezone)


def yuan(cents: int) -> str:
    sign, cents = "-" if cents < 0 else "", abs(cents)
    return f"{sign}{cents // 100:,}.{cents % 100:02d}"


def ref(entry: Entry) -> str:
    return f"e{entry.id}"


def by_ref(session: Session, user_id: UUID, text: str) -> Entry:
    number = text.strip().lower().removeprefix("e")
    known = number.isdecimal() and len(number) < 18
    entry = session.get(Entry, int(number)) if known else None
    if entry is None or entry.user_id != user_id or entry.ended_at is not None:
        raise NotDone(f"账上没有编号是 {text} 的一笔")
    return entry


def describe(entry: Entry) -> str:
    """午饭 25.00 元, 付给滴滴的 25.00 元: what a person would recognise it by."""
    way = "付给" if entry.kind in OUT else "来自"
    name = entry.text or (f"{way}{entry.payee}" if entry.payee else "没说明的一笔")
    return f"{name} {yuan(entry.cents)} 元"


def dated(entry: Entry) -> str:
    return f"{entry.day.month}月{entry.day.day}日"


# --- which are the same payment ---


def fits(entry_day: date, said: datetime, paid: datetime, zone: ZoneInfo) -> bool:
    """Whether what was said at a moment, about a day, can be the payment made at another. The
    one rule for both, whichever came first."""
    if paid.astimezone(zone).date() == entry_day and said >= paid - SAID_BEFORE:
        return True
    today = said.astimezone(zone).date()
    return entry_day == today and timedelta(0) <= said - paid <= SAID_AFTER


def near(said: int, paid: int) -> bool:
    """People round: 30 for 28.50. Whoever says 28.50 means it."""
    return said % 100 == 0 and said != paid and abs(said - paid) <= NEAR * max(said, paid)


def same_way(kind: str) -> tuple[str, ...]:
    return OUT if kind in OUT else IN


def waiting(session: Session, entries: Iterable[Entry]) -> dict[int, Entry]:
    """Those that do not count yet, because each may be the same as another one, with that one.
    Looked up afresh each time: when the other one is gone, or has found its own notice, there
    is nothing left to wait for."""
    asked = [entry for entry in entries if entry.maybe and entry.ended_at is None]
    if not asked:
        return {}
    ids = {entry.maybe for entry in asked}
    found = session.scalars(select(Entry).where(Entry.id.in_(ids), Entry.ended_at.is_(None)))
    others = {other.id: other for other in found if not other.paid}
    return {
        entry.id: other
        for entry in asked
        if (other := others.get(entry.maybe))
        and (other.cents == entry.cents or near(other.cents, entry.cents))
        and entry.kind in same_way(other.kind)
        and abs(other.day - entry.day) <= timedelta(days=1)
    }


def _live(user_id: UUID, kind: str):
    return select(Entry).where(
        Entry.user_id == user_id, Entry.ended_at.is_(None), Entry.kind.in_(same_way(kind))
    )


# --- what the user says ---


@dataclass(frozen=True)
class Said:
    cents: int
    kind: str
    category: str | None
    text: str
    day: date
    # Entries it is not, although it looks like them.
    not_same_as: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Saved:
    entry: Entry | None
    # Instead of an entry: what it may be the same as.
    looks_like: tuple[Entry, ...] = ()
    receipt: Change | None = None


def save(session: Session, user_id: UUID, turn_id: UUID | None, said: Said) -> Saved:
    """Write down what the user said, unless it is there already."""
    zone, at = zone_of(session, user_id), now()
    text = one_line(said.text, TEXT)
    if not text:
        raise NotDone("没有写是什么钱")
    if said.day > at.astimezone(zone).date():
        raise NotDone(f"{said.day} 还没到，花了再记")
    query = _live(user_id, said.kind).where(
        Entry.day.between(said.day - timedelta(days=1), said.day)
    )
    found = [
        entry
        for entry in session.scalars(query.order_by(Entry.id))
        if entry.id not in said.not_same_as
    ]
    waits = waiting(session, found)
    open_ones = [
        entry
        for entry in found
        if entry.text is None and entry.paid and fits(said.day, at, entry.at, zone)
    ]
    equal = [entry for entry in open_ones if entry.cents == said.cents]
    if equal and equal[-1].id not in waits:
        return _explain(session, turn_id, equal[-1], said, text, zone)
    maybe = equal or [entry for entry in open_ones if near(said.cents, entry.cents)]
    told = [e for e in found if e.text and e.cents == said.cents and e.day == said.day]
    if maybe or told:
        others = [waits[entry.id] for entry in maybe if entry.id in waits]
        return Saved(None, tuple(maybe + others + told)[:4])
    if several := _adds_up(said.cents, open_ones):
        return Saved(None, several)
    entry = Entry(
        user_id=user_id,
        day=said.day,
        cents=said.cents,
        kind=said.kind,
        category=_category(said.kind, said.category),
        text=text,
    )
    session.add(entry)
    session.flush()
    words = f"记了{KINDS[entry.kind]}：{describe(entry)}（{_details(entry)}）"
    return Saved(entry, (), _receipt(session, turn_id, entry, "saved", words, None))


def _adds_up(cents: int, paid: Sequence[Entry]) -> tuple[Entry, ...]:
    """“两杯咖啡一共 50”, and there are two unexplained payments of 25: the latest two or three
    that make up the amount to the cent, and that look like one matter."""
    lately = [entry for entry in reversed(paid) if entry.cents < cents][:10]
    for count in (2, 3):
        for several in combinations(lately, count):
            alike = (
                len({entry.cents for entry in several}) == 1
                or len({entry.payee or entry.id for entry in several}) == 1
                or several[0].at - several[-1].at <= timedelta(minutes=5)
            )
            if alike and sum(entry.cents for entry in several) == cents:
                return several[::-1]
    return ()


def _explain(
    session: Session, turn_id: UUID | None, entry: Entry, said: Said, text: str, zone: ZoneInfo
) -> Saved:
    before, was = _state(entry), describe(entry)
    entry.text, entry.kind = text, said.kind
    entry.category = _category(said.kind, said.category or entry.category)
    words = f"{entry.at.astimezone(zone):%H:%M} {was}，是{text}（{_details(entry)}）"
    return Saved(entry, (), _receipt(session, turn_id, entry, "changed", words, before))


def _category(kind: str, category: str | None) -> str | None:
    return category if kind in SPENDING and category in CATEGORIES else None


def _details(entry: Entry) -> str:
    return "，".join(filter(None, (entry.category, dated(entry))))


def change(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    entry: Entry,
    *,
    cents: int | None = None,
    kind: str | None = None,
    category: str | None = None,
    text: str | None = None,
    day: date | None = None,
    separate: bool = False,
) -> Change | None:
    """None when it is like that already. `separate`: it is not the one it may be the same as."""
    before, was = _state(entry), f"{describe(entry)}（{_details(entry)}）"
    if cents is not None and cents != entry.cents:
        if entry.paid:
            raise NotDone(
                f"付款通知里就是 {yuan(entry.cents)} 元，不能改。别人分摊还回来的，另记一笔退款；"
                "说的是另外一笔就单独记"
            )
        entry.cents = cents
    entry.kind = kind or entry.kind
    entry.category = _category(entry.kind, category or entry.category)
    entry.text = one_line(text, TEXT) or entry.text
    if day is not None:
        if day > now().astimezone(zone_of(session, user_id)).date():
            raise NotDone(f"{day} 还没到")
        entry.day = day
    if separate:
        entry.maybe = None
    if _state(entry) == before:
        return None
    words = f"改了：{was} → {describe(entry)}（{_details(entry)}）"
    if entry.kind != before["kind"]:
        words += f"，算{KINDS[entry.kind]}"
    if separate and before["maybe"]:
        words = f"是另外一笔，算进合计：{describe(entry)}（{_details(entry)}）"
    return _receipt(session, turn_id, entry, "changed", words, before)


def remove(session: Session, turn_id: UUID | None, entry: Entry) -> Change:
    before = _state(entry)
    entry.ended_at = now()
    words = f"删了：{describe(entry)}（{_details(entry)}）"
    return _receipt(session, turn_id, entry, "removed", words, before)


def alike(session: Session, entry: Entry) -> list[Entry]:
    """Payments nobody explained that this entry, as it is now, may be the same as."""
    if entry.paid:
        return []
    zone = zone_of(session, entry.user_id)
    query = _live(entry.user_id, entry.kind).where(
        Entry.id != entry.id,
        Entry.cents == entry.cents,
        Entry.text.is_(None),
        Entry.at.is_not(None),
        Entry.day.between(entry.day - timedelta(days=1), entry.day),
    )
    found = session.scalars(query.order_by(Entry.id))
    return [other for other in found if fits(entry.day, entry.created_at, other.at, zone)]


def merge(
    session: Session, user_id: UUID, turn_id: UUID | None, entries: Sequence[Entry]
) -> tuple[Entry, Change]:
    """They are one payment, or one thing paid in parts. What was paid is known best by the
    notices, what for by the user."""
    entries = sorted({entry.id: entry for entry in entries}.values(), key=lambda entry: entry.id)
    if len(entries) < 2:
        raise NotDone("至少要两笔才能并")
    if len({same_way(entry.kind) for entry in entries}) > 1:
        raise NotDone("有付出去的，也有收进来的，不是同一笔")
    ids = [entry.id for entry in entries]
    paid = [entry for entry in entries if entry.paid]
    if not paid and len({entry.cents for entry in entries}) > 1:
        raise NotDone("金额不一样，又都没有付款通知，不知道哪个对。先改对金额，或者删掉多的")
    notices = session.scalars(select(PaymentNotice).where(PaymentNotice.entry_id.in_(ids))).all()
    before = {
        "rows": {str(entry.id): _state(entry) for entry in entries},
        "notices": {str(notice.id): notice.entry_id for notice in notices},
    }
    kept = next((entry for entry in entries if entry.text), entries[0])
    others = [entry for entry in entries if entry is not kept]
    names = "、".join(describe(entry) for entry in entries)
    if paid:
        kept.cents = sum(entry.cents for entry in paid)
        kept.at, kept.payee, kept.day = paid[0].at, paid[0].payee, paid[0].day
    kept.maybe = None
    kept.category = kept.category or next((e.category for e in others if e.category), None)
    for entry in others:
        entry.ended_at = now()
    for notice in notices:
        notice.entry_id = kept.id
    words = f"并成一笔：{names} → {describe(kept)}（{_details(kept)}）"
    return kept, _receipt(session, turn_id, kept, "merged", words, before)


# --- receipts and taking back ---


def _state(entry: Entry) -> dict[str, Any]:
    return {
        "day": entry.day.isoformat(),
        "cents": entry.cents,
        "kind": entry.kind,
        "category": entry.category,
        "text": entry.text,
        "at": entry.at and entry.at.isoformat(),
        "payee": entry.payee,
        "maybe": entry.maybe,
    }


def _put_back(entry: Entry, state: dict[str, Any]) -> None:
    for key, value in state.items():
        if key == "day":
            value = date.fromisoformat(value)
        if key == "at" and value:
            value = datetime.fromisoformat(value)
        setattr(entry, key, value)
    entry.ended_at = None


def _receipt(
    session: Session,
    turn_id: UUID | None,
    entry: Entry,
    what: str,
    words: str,
    before: dict[str, Any] | None,
) -> Change:
    data = {"id": entry.id, "old": before}
    subject = f"entry:{entry.id}"
    return record(session, entry.user_id, turn_id, f"money.{what}", subject, words, data)


def _changed_entry(session: Session, change: Change) -> Entry:
    entry = session.get(Entry, change.before["id"])
    if entry is None:
        raise NotDone("这一笔已经不在了")
    return entry


def undo_saved(session: Session, change: Change) -> None:
    """Out of the book, unless a notice says that it was paid: then only what was said goes."""
    entry = _changed_entry(session, change)
    if entry.ended_at is not None:
        raise NotDone("这一笔已经并到别的一笔里了，先撤销合并")
    found = select(PaymentNotice).where(PaymentNotice.entry_id == entry.id)
    notice = session.scalars(found.order_by(PaymentNotice.id)).first()
    if notice is None:
        entry.ended_at = now()
        return
    entry.text, entry.maybe = None, None
    entry.kind, entry.category = _told_by(session, notice)
    entry.day = notice.at.astimezone(zone_of(session, entry.user_id)).date()


def undo_changed(session: Session, change: Change) -> None:
    entry, old = _changed_entry(session, change), change.before["old"]
    if entry.ended_at is not None:
        raise NotDone("这一笔已经并到别的一笔里了，先撤销合并")
    if entry.cents != old["cents"] and entry.paid:
        raise NotDone(f"后来对上了付款通知，就是 {yuan(entry.cents)} 元")
    if entry.paid and not old["at"]:
        # The notice came since then, and knows better when it was.
        old = {**old, **{key: _state(entry)[key] for key in ("at", "payee", "day")}}
    _put_back(entry, old)


def undo_removed(session: Session, change: Change) -> None:
    entry = _changed_entry(session, change)
    if others := alike(session, entry):
        raise NotDone(f"后来来了付款通知，已经记了一笔：{describe(others[0])}")
    _put_back(entry, change.before["old"])


def undo_merged(session: Session, change: Change) -> None:
    kept, old = _changed_entry(session, change), change.before["old"]
    if kept.ended_at is not None:
        raise NotDone("这一笔后来又并到别的一笔里了，先撤销那一次")
    own = select(PaymentNotice).where(PaymentNotice.entry_id == kept.id)
    notices = {str(notice.id): notice for notice in session.scalars(own)}
    for id, late in notices.items():
        if id not in old["notices"]:
            # It told once more of one of these payments, and goes where that one goes.
            twins = (notices[n] for n in old["notices"] if n in notices)
            twin = next((n for n in twins if (n.app, n.cents) == (late.app, late.cents)), None)
            if twin is None:
                raise NotDone("合并以后又来了付款通知，不能撤销了")
            late.entry_id = old["notices"][str(twin.id)]
    for id, state in old["rows"].items():
        if (entry := session.get(Entry, int(id))) is None:
            raise NotDone("其中一笔已经不在了")
        _put_back(entry, state)
    for id, entry_id in old["notices"].items():
        notices[id].entry_id = entry_id


# --- what a notice says ---

# Between the user's own accounts, or paying back what counted when it was spent.
MOVED = ("还款", "花呗", "借呗", "白条", "提现", "余额宝", "零钱通", "理财", "零钱充值", "余额充值")
TWICE = timedelta(seconds=90)


@dataclass(frozen=True)
class Told:
    """A notice as the phone sends it."""

    key: str
    app: str
    cents: int
    out: bool
    at: datetime
    payee: str | None
    words: str


def notice(session: Session, user_id: UUID, told: Told) -> tuple[Entry | None, bool]:
    """The entry of this payment, and whether the notice was new. There is no receipt: the
    notice itself is kept, and what the user pays is no news for the other domains."""
    known = session.scalar(
        select(PaymentNotice).where(PaymentNotice.user_id == user_id, PaymentNotice.key == told.key)
    )
    if known is not None:
        # Also when the user removed the entry since: it does not come back.
        entry = session.get(Entry, known.entry_id) if known.entry_id else None
        return (entry if entry and entry.ended_at is None else None), False
    # The name is written by strangers, and the model reads it.
    told = replace(told, payee=one_line(told.payee, PAYEE) or None)
    row = PaymentNotice(user_id=user_id, **asdict(told))
    entry = _twin(session, row) or _said_already(session, row)
    if entry is None:
        zone = zone_of(session, user_id)
        kind, category = _told_by(session, row)
        entry = Entry(
            user_id=user_id,
            day=told.at.astimezone(zone).date(),
            cents=told.cents,
            kind=kind,
            category=category,
            at=told.at,
            payee=told.payee,
        )
        entry.maybe = _perhaps(session, entry, zone)
        session.add(entry)
        session.flush()
    row.entry_id = entry.id
    session.add(row)
    session.flush()
    return entry, True


def _twin(session: Session, row: PaymentNotice) -> Entry | None:
    """One payment is sometimes told of twice, in other words: 已支付 and 付款成功. The same
    words twice are two payments."""
    found = session.scalars(
        select(PaymentNotice)
        .where(
            PaymentNotice.user_id == row.user_id,
            PaymentNotice.app == row.app,
            PaymentNotice.cents == row.cents,
            PaymentNotice.out == row.out,
            PaymentNotice.at.between(row.at - TWICE, row.at + TWICE),
            PaymentNotice.entry_id.is_not(None),
        )
        .order_by(PaymentNotice.id)
    ).all()
    by_entry: dict[int, list[PaymentNotice]] = {}
    for other in found:
        by_entry.setdefault(other.entry_id, []).append(other)
    for id, others in by_entry.items():
        words = {other.words for other in others}
        payees = {other.payee for other in others if other.payee}
        if row.words not in words and (not row.payee or not payees or row.payee in payees):
            return session.get(Entry, id)
    return None


def _said_already(session: Session, row: PaymentNotice) -> Entry | None:
    zone = zone_of(session, row.user_id)
    day = row.at.astimezone(zone).date()
    found = session.scalars(
        _live(row.user_id, "spent" if row.out else "received")
        .where(Entry.cents == row.cents, Entry.at.is_(None))
        .where(Entry.day.between(day, day + timedelta(days=1)))
    )
    for entry in sorted(found, key=lambda entry: abs(entry.created_at - row.at)):
        if fits(entry.day, entry.created_at, row.at, zone):
            entry.at, entry.payee = row.at, row.payee
            entry.day = day
            return entry
    return None


def _perhaps(session: Session, new: Entry, zone: ZoneInfo) -> int | None:
    """What the user said with a round amount, if no other notice waits for it already."""
    found = session.scalars(
        _live(new.user_id, new.kind)
        .where(Entry.at.is_(None), Entry.day.between(new.day, new.day + timedelta(days=1)))
        .order_by(Entry.id)
    ).all()
    waits = select(Entry.maybe).where(Entry.maybe.in_([entry.id for entry in found]))
    taken = set(session.scalars(waits.where(Entry.ended_at.is_(None))))
    for entry in found:
        if (
            entry.id not in taken
            and near(entry.cents, new.cents)
            and fits(entry.day, entry.created_at, new.at, zone)
        ):
            return entry.id
    return None


def _told_by(session: Session, row: PaymentNotice) -> tuple[str, str | None]:
    """Kind and category, as far as the notice says."""
    text = f"{row.words} {row.payee or ''}"
    if any(word in text for word in MOVED):
        return ("moved_out" if row.out else "moved_in"), None
    if not row.out:
        return ("refund" if "退" in row.words else "received"), None
    before = select(Entry.category).where(
        Entry.user_id == row.user_id,
        Entry.payee == row.payee,
        Entry.payee.is_not(None),
        Entry.text.is_not(None),
        Entry.category.is_not(None),
        Entry.ended_at.is_(None),
    )
    known = session.scalar(before.order_by(Entry.id.desc()).limit(1))
    return "spent", known or likely(row.payee)


# --- reading ---


@dataclass
class Totals:
    """In cents. Refunds are taken off what was spent, on the day they came."""

    spent: int = 0
    refunded: int = 0
    earned: int = 0
    # Came in, and nobody said what it was.
    received: int = 0
    # Of what was spent, what nobody said the reason of.
    unexplained: int = 0
    # Not counted: each may be the same as something that is.
    waiting: int = 0
    categories: dict[str, int] = field(default_factory=dict)

    @property
    def net(self) -> int:
        return self.spent - self.refunded


def between(
    session: Session,
    user_id: UUID,
    first: date,
    last: date,
    words: str | None = None,
    category: str | None = None,
) -> list[Entry]:
    """Newest first."""
    query = select(Entry).where(
        Entry.user_id == user_id, Entry.ended_at.is_(None), Entry.day.between(first, last)
    )
    if words:
        like = "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(or_(Entry.text.ilike(like), Entry.payee.ilike(like)))
    if category:
        query = query.where(Entry.category == category)
    return list(session.scalars(query.order_by(Entry.day.desc(), Entry.id.desc())))


def add_up(entries: Iterable[Entry], waits: Collection[int]) -> Totals:
    totals = Totals()
    for entry in entries:
        if entry.id in waits:
            totals.waiting += entry.cents
        elif entry.kind in SPENDING:
            signed = entry.cents if entry.kind == "spent" else -entry.cents
            if signed > 0:
                totals.spent += entry.cents
                totals.unexplained += 0 if entry.text else entry.cents
            else:
                totals.refunded += entry.cents
            name = entry.category or "未分类"
            totals.categories[name] = totals.categories.get(name, 0) + signed
        elif entry.kind == "earned":
            totals.earned += entry.cents
        elif entry.kind == "received":
            totals.received += entry.cents
    totals.categories = dict(sorted(totals.categories.items(), key=lambda item: -item[1]))
    return totals


def month_of(day: date) -> tuple[date, date]:
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
