"""What the user has and owes, as they said it: 招商卡里有 32000, 花呗欠 1800. Payments do not
change it, for nobody knows what they were paid with; it stands with the day it was said of."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.dates import short
from app.core.errors import NotDone
from app.core.text import one_line
from app.domains.money.models import PLACE, Balance, Place
from app.domains.money.totals import yuan
from app.kernel.changes import Change, record
from app.kernel.gauges import Gauge


@dataclass(frozen=True)
class Held:
    place: Place
    cents: int
    day: date


def held(session: Session, user_id: UUID) -> list[Held]:
    """What each place had on the last day that was told of, the most first."""
    found = session.execute(
        select(Place, Balance.cents, Balance.day)
        .join(Balance, Balance.place_id == Place.id)
        .where(Place.user_id == user_id, Place.ended_at.is_(None))
        .ext(distinct_on(Place.id))
        .order_by(Place.id, Balance.day.desc())
    )
    return sorted((Held(*row) for row in found), key=lambda one: (-one.cents, one.place.id))


def ref(place: Place) -> str:
    return f"p{place.id}"


def gauges(session: Session, user_id: UUID) -> list[Gauge]:
    """For plans to follow."""
    return [
        Gauge(
            ref(one.place), one.place.name, "元", Decimal(one.cents) / 100, one.day, one.place.owed
        )
        for one in held(session, user_id)
    ]


def by_ref(session: Session, user_id: UUID, text: str) -> Place:
    number = text.strip().lower().removeprefix("p")
    known = number.isdecimal() and len(number) < 18
    place = session.get(Place, int(number)) if known else None
    if place is None or place.user_id != user_id or place.ended_at is not None:
        raise NotDone(f"没有编号是 {text} 的地方")
    return place


def _named(session: Session, user_id: UUID, name: str) -> Place | None:
    return session.scalar(
        select(Place).where(Place.user_id == user_id, Place.name == name, Place.ended_at.is_(None))
    )


def _latest(session: Session, place: Place) -> Balance | None:
    found = select(Balance).where(Balance.place_id == place.id)
    return session.scalar(found.order_by(Balance.day.desc()).limit(1))


def tell(
    session: Session,
    user_id: UUID,
    turn_id: UUID | None,
    today: date,
    *,
    place: Place | None = None,
    name: str | None = None,
    owed: bool | None = None,
    cents: int | None = None,
    added: int | None = None,
    day: date | None = None,
) -> tuple[Place, Change | None]:
    """How much there is at a place: a known one, or one that is new by its name. A known one may
    be given another name. No change when all of it was known. The transaction has to hold the
    user's lock."""
    name = one_line(name, PLACE) or None
    if day and day > today:
        raise NotDone(f"{day} 还没到")
    same = _named(session, user_id, name) if name else None
    if place is None:
        place = same
    elif same not in (None, place):
        raise NotDone(f"已经有一处叫“{name}”了")
    new = place is None
    if not new and owed not in (None, place.owed):
        is_, not_ = ("欠", "有") if place.owed else ("有", "欠")
        raise NotDone(
            f"“{place.name}”记的是{is_}多少，不是{not_}多少。{not_}的另起一个名字；原来就记反了，先去掉再记"
        )
    if new:
        if not name or cents is None:
            raise NotDone("要说是哪里、有多少")
        place = Place(user_id=user_id, name=name, owed=bool(owed))
        session.add(place)
        session.flush()
    latest = _latest(session, place)
    # Who has travelled west since may be a day behind what they said there.
    day = day or max(today, latest.day if latest else today)
    if added is not None:
        if latest is None or cents is not None:
            raise NotDone("写现在一共多少，或者多了多少，写一个；原来没有记着的，写一共多少")
        if day < latest.day:
            raise NotDone(f"{latest.day} 又说过一次，不知道那时算没算上。问清楚现在一共多少")
        cents = latest.cents + added
        if cents < 0:
            raise NotDone(f"“{place.name}”只记着{yuan(latest.cents)} 元，问清楚现在一共多少")
    before = {"day": None, "was": None, "name": None, "new": new}
    said = []
    if name and name != place.name:
        said.append(f"“{place.name}”改叫“{name}”")
        before["name"], place.name = place.name, name
    if cents is not None:
        that_day = session.get(Balance, (place.id, day))
        if that_day is None or that_day.cents != cents:
            before |= {"day": day.isoformat(), "was": that_day and that_day.cents}
            said.append(_in_words(place, cents, latest, day, today))
            if that_day:
                that_day.cents = cents
            else:
                session.add(Balance(place_id=place.id, day=day, cents=cents))
    if not said:
        return place, None
    # The memory leaves amounts to the book.
    return place, record(
        session,
        user_id,
        turn_id,
        "money.balance",
        f"place:{place.id}",
        "；".join(said),
        before,
        news=False,
    )


def _in_words(place: Place, cents: int, latest: Balance | None, day: date, today: date) -> str:
    verb = "欠" if place.owed else "有"
    when = "" if day == today else short(day, today)
    was = latest and latest.day <= day and latest.cents != cents
    before = f"{yuan(latest.cents)} → " if was else ""
    return f"{place.name}{when}{verb} {before}{yuan(cents)} 元"


def remove(session: Session, turn_id: UUID | None, place: Place) -> Change:
    place.ended_at = now()
    latest = _latest(session, place)
    words = f"不再记{place.name}（{'欠' if place.owed else '有'} {yuan(latest.cents)} 元）"
    return record(
        session,
        place.user_id,
        turn_id,
        "money.place_removed",
        f"place:{place.id}",
        words,
        {},
        news=False,
    )


def _changed(session: Session, change: Change) -> Place:
    place = session.get(Place, int(change.subject.partition(":")[2]))
    if place is None:
        raise NotDone("这一处已经不在了")
    return place


def undo_told(session: Session, change: Change) -> None:
    place, before = _changed(session, change), change.before
    if before["day"]:
        balance = session.get(Balance, (place.id, date.fromisoformat(before["day"])))
        if before["was"] is None:
            session.delete(balance)
        else:
            balance.cents = before["was"]
    if before["name"]:
        _free(session, place, before["name"])
        place.name = before["name"]
    if before["new"]:
        place.ended_at = now()


def undo_removed(session: Session, change: Change) -> None:
    place = _changed(session, change)
    _free(session, place, place.name)
    place.ended_at = None


def _free(session: Session, place: Place, name: str) -> None:
    if _named(session, place.user_id, name) not in (None, place):
        raise NotDone(f"后来又有一处叫“{name}”了")
