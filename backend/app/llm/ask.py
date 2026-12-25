"""Asking the model for data rather than for an answer to show."""

import asyncio
import json
import logging
from collections.abc import Awaitable
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm.model import Model, ModelError

log = logging.getLogger(__name__)

# Shorter than the time a chore has, so that it is known what took so long.
SECONDS = 240


async def ask_json[Shape: BaseModel](
    model: Model,
    purpose: str,
    instructions: str,
    material: Any,
    shape: type[Shape],
    *,
    quick: bool = False,
) -> Shape:
    """Asks twice before giving up: now and then a bracket is missing, and the second time not.
    `quick` is for when the user is waiting: asked once, and without thinking."""
    messages = [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(material, ensure_ascii=False, default=str)},
    ]
    for last in (True,) if quick else (False, True):
        try:
            answer = await model.stream(messages, as_json=True, think=not quick, purpose=purpose)
            text = answer.text.strip()
            if text.startswith("```"):
                text = text.strip("`").removeprefix("json").strip()
            return shape.model_validate_json(text)
        except (ModelError, ValidationError) as error:
            if last or (isinstance(error, ModelError) and not error.again):
                raise
    raise AssertionError("unreachable")


async def attempt[Found](work: Awaitable[Found], what: str) -> Found | None:
    """For what is not worth asking again and again: none when nothing came of it, for a reason
    that may lie in what was asked. A model that is away is still an error: that passes."""
    try:
        async with asyncio.timeout(SECONDS):
            return await work
    except ModelError as error:
        if not error.its_own:
            raise
        reason = str(error)
    except (ValidationError, TimeoutError) as error:
        reason = type(error).__name__
    log.warning("nothing came of it: %s, %s", what, reason)
    return None
