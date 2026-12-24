"""What a domain keeps that can have its place among the sides of the user's life. The domain
only says what there is. Which sides there are, and what is where, app/domains/topics knows;
app/areas.py brings them together, so that neither knows the other."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Thing:
    # The same as long as it lives, whatever is changed about it. No two domains use the same
    # letter.
    key: str
    # What the pages and the model call it by now.
    ref: str
    # What it is, and nothing that changes by itself, like how far it is.
    text: str
    # About someone around the user, not about the user.
    others: bool = False


type Things = Callable[[Session, UUID], Sequence[Thing]]
