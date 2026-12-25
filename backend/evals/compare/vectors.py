"""The same small model as in the product, in the form the other ways take vectors."""

from collections.abc import Sequence
from pathlib import Path

from app.llm import meanings

HOME = Path(__file__).resolve().parents[3] / "data/models/bge-small-zh-v1.5"


class Bge:
    def __init__(self) -> None:
        self._model = meanings.Bge(HOME)

    def __call__(self, texts: Sequence[str]) -> list[list[float]]:
        return self._model(texts).tolist() if texts else []
