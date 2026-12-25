from collections.abc import Sequence
from functools import partial

from app.domains.memory import interests, keeper, notes, people, portrait, tools
from app.domains.memory.api import router
from app.domains.memory.finding import Nearest, by_meaning, by_words
from app.kernel.domain import Chore, Domain, Kit

things = notes.things


def chores(kit: Kit) -> Sequence[Chore]:
    return [*keeper.chores(kit), *portrait.chores(kit), *interests.chores(kit)]


def domain(nearest: Nearest | None = None) -> Domain:
    """What the user said that matters later, and the people around them. `nearest` tells which
    notes mean about the same as a question, once there are too many to show them all."""
    return Domain(
        "memory",
        tools=tools.tools(),
        guide=tools.GUIDE,
        brief=partial(notes.brief, find=by_meaning(nearest) if nearest else by_words),
        noticed=interests.noticed,
        agenda=people.agenda,
        unsaid=("memory.",),  # What they took away they do not want to hear of again.
        chores=chores,
        undo={
            "memory.note": notes.undo_add,
            "memory.note_ended": notes.undo_end,
            "memory.note_doubted": notes.undo_doubt,
            "memory.note_confirmed": notes.undo_confirm,
            "memory.person": people.undo_person,
            "memory.day": people.undo_day,
            "memory.day_dropped": people.undo_drop_day,
            "memory.unheard": interests.undo_unheard,
        },
        router=router,
    )
