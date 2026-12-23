"""Words from outside, made fit to be stored in one line."""

import re

CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]")


def one_line(text: str | None, limit: int) -> str:
    """Without line breaks and what cannot be seen, cut to a length. The database refuses some of
    it, and the rest could make a name look like something else to a person or a model."""
    return " ".join(CONTROL.sub(" ", text or "").split())[:limit].strip()
