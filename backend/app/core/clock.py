"""The time, in one place, so that tests can live through weeks in a second."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

_shift = timedelta(0)


def now() -> datetime:
    return datetime.now(UTC) + _shift


@contextmanager
def moved_to(moment: datetime) -> Iterator[None]:
    """For tests: the whole process believes it is this moment, and time goes on from there."""
    global _shift
    before = _shift
    _shift = moment - datetime.now(UTC)
    try:
        yield
    finally:
        _shift = before
