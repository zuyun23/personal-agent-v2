from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.domains.money import api, balances, book, findings, imports, tools
from app.domains.money.same import waiting
from app.domains.money.totals import add_up, between, month_of, yuan
from app.kernel.domain import Asking, Domain

RECENT, OPEN = 5, 3
# How far back a payment nobody explained is still worth asking about.
LOOK_BACK = timedelta(days=14)


gauges = balances.gauges


def brief(session: Session, asking: Asking) -> str:
    """Short, for it is read before every answer: the rest is a tool call away."""
    zone = ZoneInfo(asking.timezone)
    today = asking.at.astimezone(zone).date()
    first, last = month_of(today)
    rows = between(session, asking.user_id, min(first, today - LOOK_BACK), last)
    there = tools.balances_in_words(session, asking)
    there = ["［余额］", *there] if there else []
    if habits := findings.confirmed(session, asking):
        there += ["［对方确认过的花钱习惯］", *habits]
    if not rows:
        return "\n".join(there)
    waits = waiting(session, rows)
    totals = add_up([entry for entry in rows if entry.day >= first], waits)
    month = f"{today.month}月到今天支出 {yuan(totals.net)} 元"
    if totals.unexplained:
        month += f"，其中 {yuan(totals.unexplained)} 元没说明用途"
    if totals.waiting:
        month += f"，另有 {yuan(totals.waiting)} 元可能重复，没算进来"
    if totals.earned:
        month += f"；收入 {yuan(totals.earned)} 元"
    lines = ["［账本］", month + "。", "最近几笔："]
    recent = rows[:RECENT]
    lines += [f"- {tools.line(entry, zone, waits)}" for entry in recent]
    unclear = [e for e in rows if (not e.explained or e.id in waits) and e not in recent]
    if unclear:
        lines.append(f"更早还有 {len(unclear)} 笔没弄清的付款：")
        lines += [f"- {tools.line(entry, zone, waits)}" for entry in unclear[:OPEN]]
    return "\n".join(lines + there)


def domain() -> Domain:
    """What the user spends and earns, told in the chat or read from payment notices."""
    return Domain(
        "money",
        tools=tools.tools(),
        guide=tools.GUIDE,
        brief=brief,
        noticed=findings.noticed,
        chores=findings.chores,
        unsaid=("money.imported", *findings.OWN),
        undo={
            "money.saved": book.undo_saved,
            "money.changed": book.undo_changed,
            "money.removed": book.undo_removed,
            "money.merged": book.undo_merged,
            "money.sorted": book.undo_sorted,
            "money.imported": imports.undo_imported,
            "money.balance": balances.undo_told,
            "money.place_removed": balances.undo_removed,
            "money.confirmed": findings.undo_confirmed,
            "money.dropped": findings.undo_dropped,
        },
        router=api.router,
    )
