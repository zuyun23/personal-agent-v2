"""The areas the assistant can help with. Each is a folder; this is the only list of them."""

from app.config import Settings
from app.domains import web
from app.tools import Tool


def tools(settings: Settings) -> list[Tool]:
    return [*web.tools(settings)]
