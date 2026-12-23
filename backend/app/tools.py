"""What an area of life gives the assistant: tools, and how each shows up on screen.

The chat knows nothing about any one area. It is handed a list of these.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


@dataclass(frozen=True)
class Asking:
    """Who a tool works for, and when."""

    user_id: UUID
    timezone: str
    at: datetime


@dataclass(frozen=True)
class Link:
    title: str
    url: str


@dataclass(frozen=True)
class Result:
    """`data` goes to the model. The rest is what the user sees of the step."""

    data: Any
    ok: bool = True
    note: str = ""
    links: tuple[Link, ...] = field(default=())


@dataclass(frozen=True)
class Tool[Arguments: BaseModel]:
    name: str
    description: str
    arguments: type[Arguments]
    run: Callable[[Asking, Arguments], Awaitable[Result]]
    # A verb of one character and its object, "搜网页": shown as 正在搜网页 and later 搜了网页.
    verb: str
    # What it is about, from the arguments: "搜网页：淮扬菜".
    about: Callable[[Arguments], str]

    def definition(self) -> dict[str, Any]:
        schema = self.arguments.model_json_schema()
        schema.pop("title", None)
        return {"name": self.name, "description": self.description, "parameters": schema}
