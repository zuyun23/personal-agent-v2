import re
from collections.abc import Iterable, Sequence
from datetime import date as Day
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.errors import NotDone
from app.domains.money import book
from app.domains.money.book import Said, describe, ref, yuan
from app.domains.money.models import TEXT, Entry
from app.domains.money.same import waiting
from app.domains.money.totals import Totals, add_up, between, month_of
from app.domains.money.words import CATEGORIES
from app.kernel.domain import Asking, Result, Tool

LISTED = 50

GUIDE = """\
# 记账
- 对方说到自己花了、收到了一笔具体的钱，就直接用 save_entries 记，不用先问，也不用对方说“记账”。一句话里有几笔就一次记几笔。
- 不记：问价格、想买还没买、打算、假设、一段时间的总数（“这个月大概花了三千”）、别人付的钱。只说了“三十多”这种范围，先问具体多少。
- 花出去的是 spent；给父母的钱、红包、礼物也是 spent，分类用“人情”。工资、奖金、利息是 earned。退货、报销、别人分摊还回来的饭钱是 refund，分类用原来那笔的。自己账户之间转钱、还信用卡和花呗、借出去、还给别人是 moved_out；借进来、别人还的借款是 moved_in，这两种都不算收支。
- 只记人民币。对方说的是外币，问实际扣了多少人民币，外币写在 text 里。
- 账本里写着“付给某某”的，来自手机上的付款通知或导入的账单，钱已经算了。对方说起它是什么（“那单外卖是给同事点的”），就用 change_entry 补上 text，分类本来就对也要补，不要再记一笔；说的是几笔付款的合计（“两杯咖啡一共 50”，账上有两笔 25），就给那几笔各补一次。对方没提就不要追问，每次记完账都问一句很烦人；对方在查账、对账时可以一起说。
- 工具返回 saved: false，就是没有记，因为账上有一笔看着一样。按对方的话判断：就是那一笔，用 change_entry 或 merge_entries；对方说了“又”“另外”，或者明显是另一件事，就再调用一次，把 if_another 抄进 confirm；判断不了就问对方，不要说记好了。
- 合计、比较一律用 read_entries 或工具返回的数，不要自己加。问某段时间花了多少、花在哪，先查再答。
- 对方想导入微信或支付宝的账单：在网页的“关于我”→“财务”里点“导入账单”，那里也写着怎么导出。
  收到的压缩包直接选，不用解开，有密码就在那里填；导错了能整份撤销。你自己导不了。"""

PERHAPS = "还没算进合计：先弄清是不是同一笔，是就 merge_entries，不是就 separate"
Kind = Literal["spent", "refund", "earned", "moved_out", "moved_in"]
Category = Literal[*CATEGORIES]
AMOUNT = "多少元，最多两位小数，如 25 或 28.5"


class NewEntry(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=11, decimal_places=2, description=AMOUNT)
    # Left out, these would quietly be wrong, so there are no defaults.
    kind: Kind
    category: Category | Literal["无"] = Field(description="earned、moved_out、moved_in 写“无”")
    text: str = Field(min_length=1, max_length=TEXT, description="是什么钱，短，如“午饭”“打车回家”")
    day: Day = Field(description="哪天花的或收到的")
    confirm: str | None = Field(
        None, description="上次没有记、返回了 if_another，而这确实是另外一笔时，原样抄在这里"
    )


class SaveEntries(BaseModel):
    entries: list[NewEntry] = Field(min_length=1, max_length=10)


class ChangeEntry(BaseModel):
    id: str = Field(description="哪一笔，如 e12")
    amount: Decimal | None = Field(None, gt=0, max_digits=11, decimal_places=2, description=AMOUNT)
    kind: Kind | None = None
    category: Category | None = None
    text: str | None = Field(None, max_length=TEXT)
    day: Day | None = None
    separate: bool = Field(
        False, description="标着“可能和某笔是同一笔”的，对方说其实是另外一笔时写 true"
    )
    remove: bool = Field(
        False,
        description="对方要删掉这一笔时写 true，别的都不用写。两笔其实是同一笔时不要删，用 merge_entries",
    )


class MergeEntries(BaseModel):
    ids: list[str] = Field(
        min_length=2, max_length=10, description="说过的一笔和它的付款，或者一件事分几次付的"
    )


class ReadEntries(BaseModel):
    first: Day = Field(description="从哪天")
    last: Day = Field(description="到哪天，那天也算")
    words: str | None = Field(None, max_length=20, description="说明或商户里有这个词的")
    category: Category | None = None


def _cents(amount: Decimal) -> int:
    return int(amount * 100)


def line(entry: Entry, zone: ZoneInfo, waits: dict[int, Entry]) -> str:
    """e12 12月23日 12:31 午饭 28.50 元，餐饮，付给某面馆"""
    parts = [f"{ref(entry)} {book.dated(entry)}"]
    if entry.at:
        parts[0] += f" {entry.at.astimezone(zone):%H:%M}"
    parts[0] += f" {describe(entry)}"
    if entry.kind != "spent":
        parts.append(book.KINDS[entry.kind])
    if entry.category:
        parts.append(entry.category)
    if entry.text and entry.payee:
        parts.append(entry.payee)
    if other := waits.get(entry.id):
        parts.append(f"可能和 {ref(other)} {describe(other)}是同一笔，没算进合计")
    elif not entry.explained:
        parts.append("没说明")
    return "，".join(parts)


def _month(session: Session, asking: Asking, entries: Iterable[Entry]) -> dict[str, str]:
    """The new totals of the months that were touched, so that nobody adds up by hand."""
    said = {}
    for first in sorted({entry.day.replace(day=1) for entry in entries}):
        rows = between(session, asking.user_id, *month_of(first))
        totals = add_up(rows, waiting(session, rows))
        said[f"{first.year}年{first.month}月支出"] = f"{yuan(totals.net)} 元"
    return said


def save_entries(session: Session, asking: Asking, wanted: SaveEntries) -> Result:
    zone = ZoneInfo(asking.timezone)
    items, saved, touched = [], [], set()
    for new in wanted.entries:
        others = re.findall(r"\be(\d{1,17})\b", new.confirm or "")
        said = Said(
            _cents(new.amount),
            new.kind,
            new.category,
            new.text,
            new.day,
            # Two coffees told of together are two.
            frozenset(touched | {int(id) for id in others}),
        )
        came = book.save(session, asking.user_id, asking.turn_id, said)
        if came.entry is None:
            waits = waiting(session, came.looks_like)
            looks = [ref(entry) for entry in came.looks_like]
            items.append(
                {
                    "saved": False,
                    "what": f"{new.text} {yuan(said.cents)} 元",
                    "looks_like": [line(entry, zone, waits) for entry in came.looks_like],
                    # Those confirmed before stay in it, or they would be found again.
                    "if_another": "another than "
                    + " ".join(dict.fromkeys([f"e{id}" for id in others] + looks)),
                }
            )
        else:
            touched.add(came.entry.id)
            saved.append(came.entry)
            items.append({"saved": True, "entry": line(came.entry, zone, {})})
    left = len(items) - len(saved)
    if not saved:
        return Result({"entries": items}, ok=False, note="账上有一笔看着一样，没有记")
    note = f"{len(saved)} 笔" + (f"，{left} 笔没有记" if left else "")
    return Result({"entries": items, **_month(session, asking, saved)}, note=note)


def change_entry(session: Session, asking: Asking, wanted: ChangeEntry) -> Result:
    entry = book.by_ref(session, asking.user_id, wanted.id)
    zone, about = ZoneInfo(asking.timezone), describe(entry)
    if wanted.remove:
        book.remove(session, asking.turn_id, entry)
        return Result({"removed": about, **_month(session, asking, [entry])}, about=about)
    was = entry.day
    done = book.change(
        session,
        asking.user_id,
        asking.turn_id,
        entry,
        cents=_cents(wanted.amount) if wanted.amount else None,
        kind=wanted.kind,
        category=wanted.category,
        text=wanted.text,
        day=wanted.day,
        separate=wanted.separate,
    )
    waits = waiting(session, [entry])
    data: dict[str, Any] = {"entry": line(entry, zone, waits)}
    if done is None:
        data["note"] = "本来就是这样，没有改"
    if waits:
        data["note"] = PERHAPS
    if others := book.alike(session, entry):
        data["maybe_the_same"] = [line(other, zone, {}) for other in others]
        data["note"] = "账上有一笔付款正好是这个数，是同一笔就用 merge_entries"
    data |= _month(session, asking, [entry])
    if was.replace(day=1) != entry.day.replace(day=1):
        data["moved_from"] = f"{was.year}年{was.month}月"
    return Result(data, about=describe(entry))


def merge_entries(session: Session, asking: Asking, wanted: MergeEntries) -> Result:
    entries = [book.by_ref(session, asking.user_id, id) for id in wanted.ids]
    kept, _ = book.merge(session, asking.user_id, asking.turn_id, entries)
    zone = ZoneInfo(asking.timezone)
    data = {"entry": line(kept, zone, {}), **_month(session, asking, [kept])}
    return Result(data, about=describe(kept))


def in_words(totals: Totals) -> dict[str, Any]:
    said = {"支出": yuan(totals.net), "收入": yuan(totals.earned)}
    if totals.refunded:
        said["支出"] += f"（已减去退款 {yuan(totals.refunded)}）"
    if totals.unexplained:
        said["支出里没说明用途的"] = yuan(totals.unexplained)
    if totals.received:
        said["收到但没说明的，不算收入"] = yuan(totals.received)
    if totals.waiting:
        said["可能重复，没算进来的"] = yuan(totals.waiting)
    said["分类"] = {name: yuan(cents) for name, cents in totals.categories.items()}
    return said


def read_entries(session: Session, asking: Asking, wanted: ReadEntries) -> Result:
    if wanted.last < wanted.first:
        raise NotDone("开始的日子晚于结束的日子")
    rows = between(
        session, asking.user_id, wanted.first, wanted.last, wanted.words, wanted.category
    )
    waits, zone = waiting(session, rows), ZoneInfo(asking.timezone)
    data = {
        "单位": "元",
        **in_words(add_up(rows, waits)),
        "笔数": f"共 {len(rows)} 笔" + (f"，列出最近 {LISTED} 笔" if len(rows) > LISTED else ""),
        "明细": [line(entry, zone, waits) for entry in rows[:LISTED]],
    }
    return Result(data, note=f"{len(rows)} 笔")


def _names(texts: Sequence[str]) -> str:
    return "、".join(texts)


def tools() -> list[Tool]:
    return [
        Tool(
            "save_entries",
            "记账：对方花了、收到了一笔或几笔具体的钱。",
            SaveEntries,
            "记账",
            lambda w: _names([f"{e.text} {e.amount}" for e in w.entries]),
            work=save_entries,
            changes=True,
        ),
        Tool(
            "change_entry",
            "改账本里的一笔，补上说明，或者删掉。只写要改的。",
            ChangeEntry,
            "改账",
            lambda w: w.id,
            work=change_entry,
            changes=True,
        ),
        Tool(
            "merge_entries",
            "两笔是同一笔时用：把对方说过的一笔和付款通知或账单里的那一笔（或几笔）并成一笔。金额是各笔付款加起来，说明以对方说的为准。"
            "同一次付款来了两条通知，用 change_entry 删掉多的那条。",
            MergeEntries,
            "并账",
            lambda w: _names(w.ids),
            work=merge_entries,
            changes=True,
        ),
        Tool(
            "read_entries",
            "查账：一段时间的合计、分类和明细。",
            ReadEntries,
            "查账",
            lambda w: f"{w.first} 到 {w.last}" + (f" {w.words or w.category or ''}").rstrip(),
            work=read_entries,
            changes=False,
        ),
    ]
