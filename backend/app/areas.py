"""The areas of life the assistant can help with. The one place that knows them all: adding an
area is adding it here."""

from collections.abc import Sequence

from app.chat import domain as chat
from app.chat.pictures import LOOK_AT
from app.core.config import Settings
from app.domains import web
from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.outreach import domain as outreach
from app.domains.plans import domain as plans
from app.domains.reminders import domain as reminders
from app.domains.topics import domain as topics
from app.kernel.domain import Domain
from app.llm.meanings import meanings


def everything(settings: Settings) -> list[Domain]:
    model = meanings(settings.meanings)
    return checked(
        [
            memory.domain(model and model.nearest),
            reminders.domain(),
            money.domain(),
            plans.domain({"money": money.gauges}),
            topics.domain([plans.things, reminders.things, memory.things]),
            outreach.domain(),
            chat.domain(model),
            web.domain(settings),
        ]
    )


def checked(domains: Sequence[Domain]) -> list[Domain]:
    """Two tools of the same name, or a receipt nobody can take back, are mistakes to find at
    the start and not when they are used."""
    tools = [LOOK_AT, *(tool.name for domain in domains for tool in domain.tools)]
    names = [domain.name for domain in domains]
    for found in (tools, names):
        if twice := {name for name in found if found.count(name) > 1}:
            raise ValueError(f"used twice: {', '.join(sorted(twice))}")
    for domain in domains:
        for kind in domain.undo:
            if not kind.startswith(f"{domain.name}."):
                raise ValueError(f"{kind} does not start with {domain.name}")
        for tool in domain.tools:
            if (tool.run is None) == (tool.work is None):
                raise ValueError(f"{tool.name} needs one of run and work")
    return list(domains)
