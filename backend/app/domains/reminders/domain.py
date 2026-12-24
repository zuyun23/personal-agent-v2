from app.domains.reminders import api, due, service, tools
from app.kernel.domain import Domain

things = service.things


def domain() -> Domain:
    """What the user wants to be told at a time, and what the assistant does by itself."""
    return Domain(
        "reminders",
        tools=tools.tools(),
        guide=tools.GUIDE,
        brief=service.brief,
        chores=due.chores,
        undo={
            "reminders.saved": service.undo,
            "reminders.ended": service.undo,
            "reminders.this_time": service.undo_this_time,
        },
        router=api.router,
    )
