from functools import partial

from app.domains.plans import api, service, tools
from app.domains.plans.service import Sources
from app.kernel.domain import Domain

things = service.things


def domain(sources: Sources) -> Domain:
    """What the user has decided to bring about, and how far it is. `sources` have the numbers
    of other domains that a plan can follow."""
    return Domain(
        "plans",
        tools=tools.tools(sources),
        guide=tools.GUIDE,
        brief=partial(tools.brief, sources),
        undo={
            "plans.saved": service.undo_saved,
            "plans.marked": service.undo_marked,
            "plans.step": service.undo_tick,
        },
        router=api.router(sources),
    )
