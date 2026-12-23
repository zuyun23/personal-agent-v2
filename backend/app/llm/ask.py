"""Asking the model for data rather than for an answer to show."""

import json
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm.model import Model, ModelError


async def ask_json[Shape: BaseModel](
    model: Model, purpose: str, instructions: str, material: Any, shape: type[Shape]
) -> Shape:
    """Asks twice before giving up: now and then a bracket is missing, and the second time not."""
    messages = [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(material, ensure_ascii=False, default=str)},
    ]
    for last in (False, True):
        try:
            answer = await model.stream(messages, as_json=True, purpose=purpose)
            text = answer.text.strip()
            if text.startswith("```"):
                text = text.strip("`").removeprefix("json").strip()
            return shape.model_validate_json(text)
        except (ModelError, ValidationError) as error:
            if last or (isinstance(error, ModelError) and not error.again):
                raise
    raise AssertionError("unreachable")
