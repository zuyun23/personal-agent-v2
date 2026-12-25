"""The book: one entry for each payment, whether the user told of it, a notice or a bill did, or
all of them.

The same payment is often heard of twice, seldom in the same words and often with a rounded
amount. When the amounts are equal and the time fits, it is one payment. When they are only
near, nobody can know: the later one is asked about or shown beside the total, never quietly
added and never quietly dropped."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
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
from app.domains.money.lines import found_again, told_of
from app.domains.money.models import (
    OUT,
    SPENDING,
    TEXT,
    Entry,
    PaymentNotice,
)
from app.domains.money.same import day_of, fits, live, near, same_way, waiting
from app.domains.money.totals import yuan
from app.domains.money.words import CATEGORIES, told_by
from app.kernel.changes import Change, record

# So long after a purchase its money may come back.
PAID_BACK_IN_FULL = timedelta(days=90)
# In the words for a refund these say nothing about what it is for.
UNSAYING = frozenset("退款货钱费回了的给买付单个 0123456789.元块")
GONE = "这一笔已经不在账上了：并到了别的一笔里，或者导入的账单撤销了"
BILL_GONE = "这一笔来自导入的账单，那次导入已经撤销了"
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


def ref(entry: Entry) -> str:
    return f"e{entry.id}"


def by_ref(session: Session, user_id: UUID, text: str) -> Entry:
    number = text.strip().lower().removeprefix("e")
    known = number.isdecimal() and len(number) < 18
    entry = session.get(Entry, int(number)) if known else None
    if entry is None or entry.user_id != user_id or entry.ended_at is not None:
        raise NotDone(f"账上没有编号是 {text} 的一笔")
    return entry


def by_ids(session: Session, user_id: UUID, ids: Collection[int]) -> list[Entry]:
    here = Entry.user_id == user_id, Entry.id.in_(ids), Entry.ended_at.is_(None)
    return list(session.scalars(select(Entry).where(*here)))


def describe(entry: Entry) -> str:
    """午饭 25.00 元, 付给滴滴的 25.00 元: what a person would recognise it by."""
    way = "付给" if entry.kind in OUT else "来自"
    name = entry.text or (f"{way}{entry.payee}" if entry.payee else "没说明的一笔")
    return f"{name} {yuan(entry.cents)} 元"


def dated(entry: Entry) -> str:
    return f"{entry.day.month}月{entry.day.day}日"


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
    if said.kind == "refund":
        said = replace(said, category=_bought_as(session, user_id, said, text) or said.category)
    query = live(user_id, said.kind).where(
        # In China it may be the day after.
        Entry.day.between(said.day - timedelta(days=1), said.day + timedelta(days=1))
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
        category=category_for(said.kind, said.category),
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
    before, was = state(entry), describe(entry)
    entry.text, entry.kind = text, said.kind
    entry.category = category_for(said.kind, said.category or entry.category)
    words = f"{entry.at.astimezone(zone):%H:%M} {was}，是{text}（{_details(entry)}）"
    return Saved(entry, (), _receipt(session, turn_id, entry, "changed", words, before))


def _bought_as(session: Session, user_id: UUID, refund: Said, text: str) -> str | None:
    """The category of what was paid back in full. In another one it would leave the spending
    where it was and take it from where nothing was spent."""
    query = live(user_id, "spent").where(
        Entry.cents == refund.cents,
        Entry.day.between(refund.day - PAID_BACK_IN_FULL, refund.day),
    )
    # The amount alone may be chance: some word has to be the same too.
    words = set(text) - UNSAYING
    found = {e.category for e in session.scalars(query) if words & set(e.text or "")}
    return found.pop() if len(found) == 1 else None


def category_for(kind: str, category: str | None) -> str | None:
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
    before, was = state(entry), f"{describe(entry)}（{_details(entry)}）"
    if cents is not None and cents != entry.cents:
        if entry.paid:
            raise NotDone(
                f"付款记录里就是 {yuan(entry.cents)} 元，不能改。别人分摊还回来的，另记一笔退款；"
                "说的是另外一笔就单独记"
            )
        entry.cents = cents
    entry.kind = kind or entry.kind
    entry.category = category_for(entry.kind, category or entry.category)
    entry.chosen = entry.chosen or category is not None
    entry.text = one_line(text, TEXT) or entry.text
    if day is not None:
        if day > now().astimezone(zone_of(session, user_id)).date():
            raise NotDone(f"{day} 还没到")
        entry.day = day
    if separate:
        entry.maybe = None
    if state(entry) == before:
        return None
    words = f"改了：{was} → {describe(entry)}（{_details(entry)}）"
    if entry.kind != before["kind"]:
        words += f"，算{KINDS[entry.kind]}"
    if separate and before["maybe"]:
        words = f"是另外一笔，算进合计：{describe(entry)}（{_details(entry)}）"
    return _receipt(session, turn_id, entry, "changed", words, before)


def remove(session: Session, turn_id: UUID | None, entry: Entry) -> Change:
    before = state(entry)
    entry.ended_at = now()
    words = f"删了：{describe(entry)}（{_details(entry)}）"
    return _receipt(session, turn_id, entry, "removed", words, before)


def alike(session: Session, entry: Entry) -> list[Entry]:
    """Payments nobody explained that this entry, as it is now, may be the same as."""
    if entry.paid:
        return []
    zone = zone_of(session, entry.user_id)
    query = live(entry.user_id, entry.kind).where(
        Entry.id != entry.id,
        Entry.cents == entry.cents,
        Entry.text.is_(None),
        Entry.at.is_not(None),
        Entry.day.between(entry.day - timedelta(days=1), entry.day + timedelta(days=1)),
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
        raise NotDone("金额不一样，又都没有付款记录，不知道哪个对。先改对金额，或者删掉多的")
    notices = session.scalars(select(PaymentNotice).where(PaymentNotice.entry_id.in_(ids))).all()
    before = {
        "rows": {str(entry.id): state(entry) for entry in entries},
        "notices": {str(notice.id): notice.entry_id for notice in notices},
        "lines": {str(entry.id): entry.lines for entry in entries if entry.lines},
    }
    kept = next((entry for entry in entries if entry.text), entries[0])
    others = [entry for entry in entries if entry is not kept]
    names = "、".join(describe(entry) for entry in entries)
    if paid:
        kept.cents = sum(entry.cents for entry in paid)
        kept.at, kept.payee, kept.day = paid[0].at, paid[0].payee, paid[0].day
    kept.maybe = None
    known = {key: line for entry in entries for key, line in (entry.lines or {}).items()}
    kept.lines = known or None
    kept.category = kept.category or next((e.category for e in others if e.category), None)
    for entry in others:
        entry.ended_at = now()
    for notice in notices:
        notice.entry_id = kept.id
    words = f"并成一笔：{names} → {describe(kept)}（{_details(kept)}）"
    return kept, _receipt(session, turn_id, kept, "merged", words, before)


def sort_payee(session: Session, entry: Entry, category: str) -> Change:
    """The same category for all that was paid to a shop, now and from now on. What the user
    explained one by one stays as it is."""
    if not entry.payee or entry.kind not in SPENDING:
        raise NotDone("不知道这一笔付给谁，只能一笔一笔改")
    found = session.scalars(
        select(Entry)
        .where(Entry.user_id == entry.user_id, Entry.ended_at.is_(None))
        .where(Entry.payee == entry.payee, Entry.kind.in_(SPENDING))
        .where(or_(Entry.text.is_(None), Entry.id == entry.id))
    ).all()
    old = {str(one.id): [one.category, one.chosen] for one in found}
    for one in found:
        one.category, one.chosen = category, True
    words = f"付给{entry.payee}的 {len(found)} 笔都算{category}，以后的也是"
    data = {"category": category, "old": old}
    subject = f"payee:{entry.payee}"
    return record(session, entry.user_id, None, "money.sorted", subject, words, data, news=False)


def undo_sorted(session: Session, change: Change) -> None:
    old = change.before["old"]
    found = session.scalars(select(Entry).where(Entry.id.in_([int(id) for id in old])))
    for entry in found:
        # Not those that were changed once more since.
        if entry.category == change.before["category"]:
            entry.category, entry.chosen = old[str(entry.id)]


# --- receipts and taking back ---


def state(entry: Entry) -> dict[str, Any]:
    return {
        "day": entry.day.isoformat(),
        "cents": entry.cents,
        "kind": entry.kind,
        "category": entry.category,
        "chosen": entry.chosen,
        "text": entry.text,
        "at": entry.at and entry.at.astimezone(UTC).isoformat(),
        "payee": entry.payee,
        "maybe": entry.maybe,
    }


def put_back(entry: Entry, state: dict[str, Any]) -> None:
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


def _notices(session: Session, entry: Entry) -> list[PaymentNotice]:
    own = select(PaymentNotice).where(PaymentNotice.entry_id == entry.id)
    return list(session.scalars(own.order_by(PaymentNotice.id)))


def undo_saved(session: Session, change: Change) -> None:
    """Out of the book, unless a notice says that it was paid: then only what was said goes."""
    entry = _changed_entry(session, change)
    if entry.ended_at is not None:
        raise NotDone(GONE)
    if not (notices := _notices(session, entry)):
        entry.ended_at = now()
        return
    notice = notices[0]
    entry.text, entry.maybe = None, None
    entry.kind, entry.category = told_by(session, notice)
    entry.day = day_of(notice, zone_of(session, entry.user_id))


def undo_changed(session: Session, change: Change) -> None:
    entry, old = _changed_entry(session, change), change.before["old"]
    if entry.ended_at is not None:
        raise NotDone(GONE)
    if entry.cents != old["cents"] and entry.paid:
        raise NotDone(f"后来对上了付款记录，就是 {yuan(entry.cents)} 元")
    if entry.paid and not old["at"]:
        # The notice came since then, and knows better when it was.
        old = {**old, **{key: state(entry)[key] for key in ("at", "payee", "day")}}
    if not entry.paid and old["at"]:
        old = _without_bill(old)
    put_back(entry, old)


def _without_bill(old: dict[str, Any]) -> dict[str, Any]:
    """What is left of an entry when the bill that told of it is no longer there: what the user
    said, if they said anything."""
    if not old["text"]:
        raise NotDone(BILL_GONE)
    return {**old, "at": None, "payee": None}


def undo_removed(session: Session, change: Change) -> None:
    entry = _changed_entry(session, change)
    if others := alike(session, entry):
        raise NotDone(f"后来来了付款记录，已经记了一笔：{describe(others[0])}")
    if entry.lines and told_of(session, entry.user_id, entry.lines):
        raise NotDone("那份账单后来又导入了，这笔已经重新记上了")
    old = change.before["old"]
    if old["at"] and not _notices(session, entry):
        old = _without_bill(old)
    put_back(entry, old)


def _line_of(notice: PaymentNotice) -> str:
    return notice.line_key or notice.key


def undo_merged(session: Session, change: Change) -> None:
    kept, old = _changed_entry(session, change), change.before["old"]
    if kept.ended_at is not None:
        raise NotDone("这一笔后来又并到别的一笔里了，先撤销那一次")
    notices = {str(notice.id): notice for notice in _notices(session, kept)}
    if not old["notices"].keys() <= notices.keys():
        raise NotDone(BILL_GONE)
    # Lines that one of them was before, in a bill that has come back since.
    homes = {key: id for id, lines in old.get("lines", {}).items() for key in lines}
    for id, late in notices.items():
        if home := homes.get(_line_of(late)):
            late.entry_id = int(home)
        elif id not in old["notices"]:
            # It told once more of one of these payments, and goes where that one goes.
            twins = [notices[n] for n in old["notices"]]
            twins = [n for n in twins if (n.app, n.cents) == (late.app, late.cents)]
            if not twins:
                raise NotDone("合并以后又来了付款记录，不能撤销了")
            twin = min(twins, key=lambda n: (_line_of(n) != _line_of(late), abs(n.at - late.at)))
            late.entry_id = old["notices"][str(twin.id)]
    for id, state in old["rows"].items():
        if (entry := session.get(Entry, int(id))) is None:
            raise NotDone("其中一笔已经不在了")
        put_back(entry, state)
        entry.lines = old.get("lines", {}).get(id)
        for late in notices.values():
            if homes.get(_line_of(late)) == id:
                found_again(entry, _line_of(late))
                if not entry.paid:
                    entry.at, entry.payee = late.at, late.payee or entry.payee
    for id, entry_id in old["notices"].items():
        notices[id].entry_id = entry_id
