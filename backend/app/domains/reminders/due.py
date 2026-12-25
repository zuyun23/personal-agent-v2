"""What happens when the time has come."""

from collections.abc import Sequence
from datetime import datetime, time, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat import public as chat
from app.core.clock import now
from app.core.db import lock_user
from app.domains.reminders.models import Reminder
from app.domains.reminders.service import ref, zone_of
from app.kernel import notices
from app.kernel.domain import Chore, Kit

# Later than this, a reminder says when it was meant for,
LATE = timedelta(minutes=10)
# and what the assistant does by itself is left out: the morning's briefing is no use at night.
TOO_LATE = timedelta(hours=2)
DAY_BEGINS, DAY_ENDS = time(9), time(21)

ORDER = """\
现在到了定时任务“{title}”的时间。按下面的要求做，把结果直接写给对方：开头不用打招呼，不用说这是定时任务，也不用问还要什么。
要查的先查；查不到就照实说，不要编。你现在只能查，不能设提醒、改记忆或记账。
如果要求里说了只在某种情况下才告诉对方（比如降到多少以下、有新消息时），先把查到的和条件逐个比清楚；没有发生，就只回复这几个字：{silent}

要求：{instruction}"""


def chores(kit: Kit) -> Sequence[Chore]:
    async def tell(reminder_id: int) -> None:
        if user_id := await kit.db.run(lambda s: fire(s, reminder_id)):
            kit.hub.tell(user_id)

    async def tell_days(user_id: UUID) -> None:
        await kit.db.run(lambda s: _tell_days(s, kit, user_id))
        kit.hub.tell(user_id)

    return [
        Chore("reminders", _due, tell, every=1.0, limit=30),
        Chore("days", lambda s, at: _with_days(s, kit, at), tell_days, every=60.0, limit=30),
    ]


def _due(session: Session, at: datetime) -> Sequence[int]:
    due = select(Reminder.id).where(Reminder.next_at <= at, Reminder.ended_at.is_(None))
    return session.scalars(due.order_by(Reminder.next_at)).all()


def fire(session: Session, reminder_id: int) -> UUID | None:
    """Tell the user, or have the assistant begin, and go on to the next time. All in one
    transaction, and by a key of its own, so that each time comes once."""
    user_id = session.scalar(select(Reminder.user_id).where(Reminder.id == reminder_id))
    if user_id is None:
        return None
    lock_user(session, user_id)
    reminder = session.get(Reminder, reminder_id, populate_existing=True)
    at = now()
    if reminder is None or reminder.ended_at or not reminder.next_at or reminder.next_at > at:
        return None  # Changed or done since it was looked up.
    zone = zone_of(session, user_id)
    when = reminder.schedule
    # After days without a server only the last of the missed times counts.
    meant = reminder.next_at
    for missed in when.times(meant, zone):
        if missed > at:
            break
        meant = missed
    reminder.next_at = when.next(at, zone)
    today = at.astimezone(zone).date().isoformat()
    reminder.off = [two for two in reminder.off if two[1] >= today]
    local = meant.astimezone(zone)
    key = f"reminder:{reminder.id}:{local:%Y-%m-%dT%H:%M}"
    late = f"原定{local.month}月{local.day}日 {local:%H:%M}" if at - meant > LATE else ""
    if reminder.instruction is None:
        reminder.told_at = at
        notices.notify(session, user_id, key, "reminder", reminder.text, late, ref(reminder))
    else:
        chat.ask(
            session,
            user_id,
            key=key,
            origin="task",
            title=reminder.text,
            instruction=ORDER.format(
                title=reminder.text, silent=chat.SILENT, instruction=reminder.instruction
            ),
            expires_at=meant + TOO_LATE,
        )
        if reminder.next_at is None:
            reminder.ended_at = at
    return user_id


def _with_days(session: Session, kit: Kit, at: datetime) -> list[UUID]:
    found = []
    for user in session.scalars(select(User)):
        local = at.astimezone(zone_of(session, user.id))
        if DAY_BEGINS <= local.time() < DAY_ENDS:
            today = kit.agenda(session, user.id, local.date(), local.date())
            if notices.missing(session, user.id, [occasion.key for occasion in today]):
                found.append(user.id)
    return found


def _tell_days(session: Session, kit: Kit, user_id: UUID) -> None:
    lock_user(session, user_id)
    today = now().astimezone(zone_of(session, user_id)).date()
    for occasion in kit.agenda(session, user_id, today, today):
        title = occasion.title or f"今天是{occasion.text}"
        notices.notify(session, user_id, occasion.key, "day", title, occasion.body)
