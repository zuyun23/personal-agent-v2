from collections.abc import Sequence
from functools import partial

from app.domains.topics import api, service, sorter, tools
from app.kernel.domain import Domain
from app.kernel.things import Things


def domain(sources: Sequence[Things]) -> Domain:
    """The sides of the user's life, those they made themselves too, and what is where.
    `sources` say what other domains have that can be in one."""
    return Domain(
        "topics",
        tools=tools.tools(sources),
        guide=tools.GUIDE,
        brief=tools.brief,
        chores=partial(sorter.chores, sources),
        undo={
            "topics.saved": service.undo_saved,
            "topics.removed": service.undo_removed,
            "topics.moved": service.undo_moved,
        },
        router=api.router(sources),
    )
