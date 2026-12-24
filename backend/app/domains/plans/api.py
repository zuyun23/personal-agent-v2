"""For the pages: how the plans stand, and what can be done with a hand on them. New ones are
told in the chat."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.accounts.api import Me
from app.core.db import Database, lock_user
from app.core.errors import NotDone
from app.core.http import Db, News
from app.domains.plans import service
from app.domains.plans.models import NAME, Plan
from app.domains.plans.progress import number, together
from app.domains.plans.service import Look, Sources, Wanted
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.topics import KEYS, TOPICS

# So many of the last ones are listed.
MARKS = 8


class NewPlan(BaseModel):
    """Only what was changed."""

    name: str = Field("", min_length=1, max_length=NAME)
    topic: str | None = None
    until: date | None = None
    target: Decimal | None = Field(None, ge=0, max_digits=14, decimal_places=3)


class NewMark(BaseModel):
    """What there is now. Of a weekly plan: that it was done."""

    now: Decimal | None = Field(None, ge=0, max_digits=14, decimal_places=3)
    day: date | None = None


class Done(BaseModel):
    done: bool


class End(BaseModel):
    how: Literal["done", "dropped"]


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _shown(one: Look) -> dict[str, Any]:
    plan, standing = one.plan, one.standing
    return {
        "id": service.ref(plan),
        "name": plan.name,
        "topic": plan.topic if plan.topic in KEYS else None,
        "until": plan.until and plan.until.isoformat(),
        "figure": standing.figure,
        "says": standing.says,
        "share": standing.share,
        "reached": standing.reached,
        "week": standing.week,
        "target": _text(plan.target),
        "unit": plan.unit,
        "now": _text(standing.now),
        # The name of the place whose number it is.
        "follows": plan.follows and (one.gauge.name if one.gauge else ""),
        "steps": [
            {"id": service.step_ref(step), "text": step.text, "done": step.done_on is not None}
            for step in one.steps
        ],
        "marks": [
            {
                "id": service.mark_ref(mark),
                "day": mark.day.isoformat(),
                "what": "" if plan.weekly else _amount(mark, plan),
                "text": mark.text,
            }
            for mark in reversed(one.marks[-MARKS:])
        ]
        if plan.weekly or (plan.target is not None and not plan.follows)
        else [],
    }


def _amount(mark: service.Mark, plan: Plan) -> str:
    sign = "" if mark.sets or mark.value < 0 else "+"
    return f"{sign}{number(mark.value)} {plan.unit}"


def router(sources: Sources) -> APIRouter:
    router = APIRouter(prefix="/api/plans", tags=["plans"])

    @router.get("")
    def plans(me: Me, db: Db) -> dict[str, Any]:
        with db.begin() as session:
            today = service.today_of(session, me.user_id)
            all_ = service.look(session, me.user_id, today, sources)
            return {
                "topics": [{"key": topic.key, "name": topic.name} for topic in TOPICS],
                "plans": [_shown(one) for one in all_],
                "together": together((one.plan, one.standing) for one in all_),
                # Which of the seven days of a week the ones above end with.
                "weekday": today.weekday(),
                "ended": [
                    {
                        "id": service.ref(plan),
                        "name": plan.name,
                        "how": plan.ended_as,
                        "at": plan.ended_at.isoformat(),
                    }
                    for plan in service.ended(session, me.user_id)
                ],
            }

    @router.patch("/{ref}")
    def change(ref: str, new: NewPlan, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session, today: date) -> Change | None:
            fields = new.model_dump(exclude_unset=True)
            if fields.get("topic") and fields["topic"] not in KEYS:
                raise NotDone("没有这个方面")
            plan = service.by_ref(session, me.user_id, ref)
            if fields.get("target", 0) is None or ("target" in fields and plan.target is None):
                raise NotDone("要不要一个数，在对话里说")
            wanted = Wanted(fields)
            return service.save(session, me.user_id, None, today, sources, wanted, plan)[1]

        return _write(me, db, hub, do)

    @router.post("/{ref}/marks")
    def mark(ref: str, new: NewMark, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session, today: date) -> Change | None:
            plan = service.by_ref(session, me.user_id, ref)
            seen = service.look(session, me.user_id, today, sources, plan)[0]
            return service.mark(session, None, today, seen, sets=new.now, day=new.day)

        return _write(me, db, hub, do)

    @router.delete("/marks/{ref}")
    def unmark(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session, today: date) -> Change:
            return service.unmark(session, *service.mark_by_ref(session, me.user_id, ref), today)

        return _write(me, db, hub, do)

    @router.patch("/steps/{ref}")
    def tick(ref: str, new: Done, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session, today: date) -> Change | None:
            plan, step = service.step_by_ref(session, me.user_id, ref)
            return service.tick(session, None, plan, step, today if new.done else None)

        return _write(me, db, hub, do)

    @router.post("/{ref}/end")
    def end(ref: str, new: End, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session, today: date) -> Change:
            plan = service.by_ref(session, me.user_id, ref)
            seen = service.look(session, me.user_id, today, sources, plan)[0]
            return service.end(session, None, plan, new.how, seen.standing)

        return _write(me, db, hub, do)

    @router.post("/{ref}/reopen")
    def reopen(ref: str, me: Me, db: Db, hub: News) -> dict[str, Any]:
        def do(session: Session, today: date) -> Change:
            plan = service.by_ref(session, me.user_id, ref, ended=True)
            return service.reopen(session, None, plan)

        return _write(me, db, hub, do)

    return router


def _write(
    me: Me, db: Database, hub: News, do: Callable[[Session, date], Change | None]
) -> dict[str, Any]:
    try:
        with db.begin() as session:
            lock_user(session, me.user_id)
            change = do(session, service.today_of(session, me.user_id))
            receipt = changes.shown(change) if change else None
    except NotDone as reason:
        raise HTTPException(409, str(reason)) from None
    hub.tell(me.user_id)
    return {"receipt": receipt}
