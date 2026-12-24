from datetime import date as Day
from decimal import Decimal
from functools import partial
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.dates import short
from app.core.errors import NotDone
from app.domains.plans import service
from app.domains.plans.models import NAME, TEXT, UNIT
from app.domains.plans.progress import together
from app.domains.plans.service import Look, Sources, Wanted
from app.kernel.domain import Asking, Result, Tool
from app.kernel.topics import TOPICS

GUIDE = """\
# 计划
- 对方说定了要做到、以后看得出做没做到的事（“六月前存够三万”“每周跑三次”“减到 65 公斤”“今年考下驾照”），直接用 save_plan 定，不用先确认。
- 不定的：“好想”“要是能”“在考虑”，也不要问要不要定成计划；明天就做完的一件事，那是提醒或待办；只说不做什么、不超过多少的规矩（“今年不买衣服”“装修别超过十万”），照常聊；别人的打算。
- 先定，再问，最多问一句最要紧的：存钱问已经存了多少，体重问现在多少。没说期限就不写，也不追问。步骤只写对方说过的，或者考驾照那样本来就固定的；后来说到中间还要多做什么、少做什么，用 save_plan 把步骤写全。
- until 是还来得及的最后一天：“六月前”“六月要用”是 5 月 31 日，“今年”是 12 月 31 日，“六月底前”是 6 月 30 日。回复里说清楚算到哪天。
- ［计划］里已经有同一件事，就改那一条，不要另定。
- 只有对方说某处的钱就是为这件事存的，或者计划就是还清某一处欠款，才写 follows；平时用的卡不算。跟着余额的计划不用 mark_plan：对方说那里现在有多少，用 save_balances 写 amount；说又存进了多少，写 added，并用 save_entries 记一笔 moved_out。
- 对方说到进展就用 mark_plan 记，不用问。“现在 69”“一共存了 8000”写 now，“又存了 2000”“读完一本”写 add，每周几次的写 did。没做成、不想做，不用记。
- 快慢不要评价，也不要催、不要替对方着急。对方问来不来得及，照［计划］里的数说；存钱的，再用 read_entries 查最近几个月的平均每月剩下多少，两个数一起说。
- 数字和期限以［计划］为准，不要自己算进度。到了也不要自己结束，可以问一句；对方说做到了、不做了，才写 end。
- 计划不会自己提醒。对方要到时候叫他，另外设提醒。"""

TOPIC = {topic.name: topic.key for topic in TOPICS} | {"无": None}


class _Said(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def _none(cls, value: object) -> object:
        # "null" and "" are how some calls say that there is none.
        return None if isinstance(value, str) and value.strip() in ("", "null") else value


class SavePlan(_Said):
    id: str | None = Field(None, description="改已有的哪一个，如 g3；这时只写要改的")
    name: str | None = Field(
        None,
        max_length=NAME * 2,
        description=f"短名字，不超过 {NAME} 字，如“存三万去日本”“每周跑三次”",
    )
    topic: Literal[*TOPIC] | None = Field(
        None, description="新的必写。看那个数是什么：钱是财务，体重、运动是健康，别的写“无”"
    )
    until: Day | None = Field(None, description="期限的最后一天")
    target: Decimal | None = Field(
        None,
        ge=0,
        max_digits=14,
        decimal_places=3,
        description="到多少算做到，三万写 30000，还清写 0",
    )
    unit: str | None = Field(None, max_length=UNIT, description="target 的单位：元、公斤、本")
    now: Decimal | None = Field(
        None,
        ge=0,
        max_digits=14,
        decimal_places=3,
        description="只在新定时写：对方说的现在是多少。没说就不写，不要当成 0",
    )
    less: bool = Field(False, description="数是要往下减的（体重、欠款降到多少）写 true")
    weekly: int | None = Field(None, ge=1, le=7, description="每周做几天；这种不写 target")
    follows: str | None = Field(
        None, description="［余额］里专门为它存的那一处、要还清的那一处的编号，如 p3"
    )
    steps: list[str] | None = Field(
        None,
        max_length=20,
        description="分几步做的才写，有 target 或 weekly 的没有步骤。写还没做的，按顺序写全；"
        "已经做完的不用写，也不会丢",
    )
    done: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="只在新定时写：对方说已经做完的步骤，如“科目一”，不再写进 steps",
    )
    clear: list[Literal["until", "number", "steps", "follows"]] = Field(
        default_factory=list,
        description="对方说不要期限、不要数、没做的步骤都不要了、不跟着余额了才写。"
        "换成别的日子、别的数，直接写新的，不写它",
    )


class MarkPlan(_Said):
    id: str = Field(description="哪个计划，如 g3")
    now: Decimal | None = Field(
        None, ge=0, max_digits=14, decimal_places=3, description="现在一共是多少，如体重 69.5"
    )
    add: Decimal | None = Field(
        None, max_digits=14, decimal_places=3, description="这次又加了多少；少了写负数"
    )
    unit: str | None = Field(None, description="写了 now 或 add 就要写它们的单位，照对方说的写")
    did: bool = Field(False, description="每周几次的：那天做了")
    day: Day | None = Field(None, description="哪天的事；不写就是今天")
    text: str | None = Field(None, max_length=TEXT, description="顺带说的，如书名；没有就不写")
    steps_done: list[str] = Field(
        default_factory=list, max_length=20, description="做完的步骤，如 s5"
    )
    end: Literal["done", "dropped"] | None = Field(
        None, description="对方说整个计划做到了（done）、不做了（dropped）才写"
    )


def line(one: Look, today: Day) -> str:
    """g3 存三万去日本（财务，到2027年5月31日）：18,000 / 30,000 元，每月约 4,000 元，到…"""
    plan, standing = one.plan, one.standing
    topic = next((name for name, key in TOPIC.items() if key and key == plan.topic), None)
    about = [topic, plan.until and f"到{short(plan.until, today)}"]
    if plan.follows:
        about.append(f"跟着 {one.gauge.key} {one.gauge.name}" if one.gauge else "跟着的余额不在了")
    said = [standing.figure, standing.says]
    if ahead := [f"{service.step_ref(s)} {s.text}" for s in one.steps if s.done_on is None]:
        said.append(f"还没做：{'、'.join(ahead)}")
    about, said = (list(filter(None, words)) for words in (about, said))
    more = f"（{'，'.join(about)}）" if about else ""
    return f"{service.ref(plan)} {plan.name}{more}" + (f"：{'；'.join(said)}" if said else "")


def brief(sources: Sources, session: Session, asking: Asking) -> str:
    today = service.today_of(session, asking.user_id)
    there = service.look(session, asking.user_id, today, sources)
    if not there:
        return ""
    lines = [f"- {line(one, today)}" for one in there]
    if all_ := together((one.plan, one.standing) for one in there):
        lines.append(all_)
    return "\n".join(["［计划］", *lines])


def _now(sources: Sources, session: Session, asking: Asking, plan: service.Plan) -> Look:
    today = service.today_of(session, asking.user_id)
    return service.look(session, asking.user_id, today, sources, plan)[0]


def save_plan(sources: Sources, session: Session, asking: Asking, wanted: SavePlan) -> Result:
    today = service.today_of(session, asking.user_id)
    old = service.by_ref(session, asking.user_id, wanted.id) if wanted.id else None
    if old is None and wanted.topic is None:
        raise NotDone("要写 topic：财务、健康，或者“无”")
    if old is not None and wanted.done:
        raise NotDone("做完的步骤，用 mark_plan 写 steps_done")
    if old is not None and wanted.now is not None:
        raise NotDone("现在是多少，用 mark_plan 记")
    fields: dict[str, object] = {}
    for what in wanted.clear:
        if what != "steps":
            fields |= {"target": None, "weekly": None} if what == "number" else {what: None}
    # After what is cleared: "no longer 3 times a week, but 100 kilometres" is both.
    for key in ("name", "until", "target", "unit", "weekly", "follows"):
        if (value := getattr(wanted, key)) is not None:
            fields[key] = value
    if wanted.topic is not None:
        fields["topic"] = TOPIC[wanted.topic]
    # An empty list is written in passing, and takes away nothing.
    steps = list(filter(str.strip, wanted.steps or []))
    if not steps and "steps" not in wanted.clear:
        steps = None
    plan, change = service.save(
        session,
        asking.user_id,
        asking.turn_id,
        today,
        sources,
        Wanted(fields, wanted.now, steps, wanted.done, wanted.less),
        old,
    )
    told = {"plan": line(_now(sources, session, asking, plan), today)}
    if change is None:
        told["note"] = "本来就是这样，没有改"
    return Result(told, about=plan.name)


def mark_plan(sources: Sources, session: Session, asking: Asking, wanted: MarkPlan) -> Result:
    today = service.today_of(session, asking.user_id)
    plan = service.by_ref(session, asking.user_id, wanted.id)
    counts = wanted.now is not None or wanted.add is not None
    if not (counts or wanted.did or wanted.steps_done or wanted.end):
        raise NotDone(
            "没有写进展：数写 now 或 add，每周几次的写 did，做完的步骤写 steps_d"
            "one。要加步骤、改计划，用 save_plan"
        )
    if counts and wanted.unit != plan.unit and plan.unit:
        raise NotDone(f"这个计划按{plan.unit}记，换算成{plan.unit}，unit 也写{plan.unit}")
    if counts or wanted.did:
        seen = _now(sources, session, asking, plan)
        if wanted.did and not plan.weekly:
            raise NotDone(f"“{plan.name}”不是每周几次的，写 now、add 或 steps_done")
        service.mark(
            session,
            asking.turn_id,
            today,
            seen,
            sets=wanted.now,
            add=wanted.add,
            day=wanted.day,
            text=wanted.text,
        )
    for id in wanted.steps_done:
        its, step = service.step_by_ref(session, asking.user_id, id)
        if its is not plan:
            raise NotDone(f"{id} 不是“{plan.name}”的步骤")
        service.tick(session, asking.turn_id, plan, step, min(wanted.day or today, today))
    look = _now(sources, session, asking, plan)
    if wanted.end:
        service.end(session, asking.turn_id, plan, wanted.end, look.standing)
        return Result({"ended": f"{plan.name} {look.standing.figure}".strip()}, about=plan.name)
    return Result({"plan": line(look, today)}, about=plan.name, note=look.standing.figure)


def tools(sources: Sources) -> list[Tool]:
    return [
        Tool(
            "save_plan",
            "定一个计划：要存到多少、减到多少、每周做几次、分几步做完的事。也用来改已有的计划。",
            SavePlan,
            "定计划",
            lambda w: w.name or "",
            work=partial(save_plan, sources),
            changes=True,
        ),
        Tool(
            "mark_plan",
            "记下一个计划的进展：现在多少、又加了多少、今天做了、哪几步做完了，或者整个做到了、不做了。",
            MarkPlan,
            "记进展",
            lambda w: "",
            work=partial(mark_plan, sources),
            changes=True,
        ),
    ]
