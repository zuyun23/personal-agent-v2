"""Numbers that one domain keeps and another may follow: what is in an account, later what the
scales say. app/areas.py brings the two together, so that neither knows the other."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Gauge:
    # What the user and the model call it by, the same as long as it lives: p3. No other domain
    # uses that letter.
    key: str
    name: str
    unit: str
    # What is owed is a positive number too.
    value: Decimal
    # The day it was told of.
    day: date
    # Whether less of it is better, as with something owed. None: it depends on what is wanted.
    down: bool | None = None


type Gauges = Callable[[Session, UUID], Sequence[Gauge]]
