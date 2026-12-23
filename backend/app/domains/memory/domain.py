from app.domains.memory import keeper, notes, people, tools
from app.domains.memory.api import router
from app.kernel.domain import Domain


def domain() -> Domain:
    """What the user said that matters later, and the people around them."""
    return Domain(
        "memory",
        tools=tools.tools(),
        guide=tools.GUIDE,
        brief=notes.brief,
        agenda=people.agenda,
        chores=keeper.chores,
        undo={
            "memory.note": notes.undo_add,
            "memory.note_ended": notes.undo_end,
            "memory.note_doubted": notes.undo_doubt,
            "memory.note_confirmed": notes.undo_confirm,
            "memory.person": people.undo_person,
            "memory.day": people.undo_day,
            "memory.day_dropped": people.undo_drop_day,
        },
        router=router,
    )
