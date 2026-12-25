"""bge-small-zh-v1.5 on this machine, with nothing but numpy. Run with
`uv run --with numpy --with tokenizers`; the model lies in data/models."""

import json
import math
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

HOME = Path(__file__).resolve().parents[3] / "data/models/bge-small-zh-v1.5"
LONGEST, AT_ONCE = 512, 32
NUMBERS = {"F32": "<f4", "I64": "<i8"}


class Bge:
    def __init__(self, home: Path = HOME) -> None:
        import numpy
        from tokenizers import Tokenizer

        self._np = numpy
        self._words = Tokenizer.from_file(str(home / "tokenizer.json")).compile()
        self._of = json.loads((home / "config.json").read_text())
        raw = (home / "model.safetensors").read_bytes()
        start = 8 + struct.unpack("<Q", raw[:8])[0]
        self._w: dict[str, Any] = {}
        for name, one in json.loads(raw[8:start]).items():
            if name != "__metadata__":
                begin, end = one["data_offsets"]
                numbers = numpy.frombuffer(raw[start + begin : start + end], NUMBERS[one["dtype"]])
                self._w[name] = numbers.reshape(one["shape"])

    def __call__(self, texts: Sequence[str]) -> list[list[float]]:
        alike: dict[int, list[tuple[int, list[int]]]] = {}
        for i, text in enumerate(texts):
            ids = list(self._words.encode(text).ids)
            ids = ids if len(ids) <= LONGEST else [*ids[: LONGEST - 1], ids[-1]]
            alike.setdefault(len(ids), []).append((i, ids))
        found: list[list[float]] = [[] for _ in texts]
        for rows in alike.values():
            for first in range(0, len(rows), AT_ONCE):
                some = rows[first : first + AT_ONCE]
                for (i, _), vector in zip(some, self._run([ids for _, ids in some]), strict=True):
                    found[i] = vector.tolist()
        return found

    def _linear(self, x: Any, name: str) -> Any:
        return x @ self._w[f"{name}.weight"].T + self._w[f"{name}.bias"]

    def _norm(self, x: Any, name: str) -> Any:
        middle = x.mean(-1, keepdims=True)
        spread = self._np.sqrt(((x - middle) ** 2).mean(-1, keepdims=True) + 1e-12)
        return (x - middle) / spread * self._w[f"{name}.weight"] + self._w[f"{name}.bias"]

    def _gelu(self, x: Any) -> Any:
        np = self._np
        z = np.abs(x) / math.sqrt(2)
        t = 1 / (1 + 0.3275911 * z)
        series = 0.0
        for a in (1.061405429, -1.453152027, 1.421413741, -0.284496736, 0.254829592):
            series = series * t + a
        return 0.5 * x * (1 + np.sign(x) * (1 - series * t * np.exp(-z * z)))

    def _run(self, ids: list[list[int]]) -> Any:
        np, w = self._np, self._w
        many, long, heads = len(ids), len(ids[0]), self._of["num_attention_heads"]
        x = w["embeddings.word_embeddings.weight"][np.array(ids)]
        x = x + w["embeddings.position_embeddings.weight"][:long]
        x = self._norm(x + w["embeddings.token_type_embeddings.weight"][0], "embeddings.LayerNorm")
        for layer in range(self._of["num_hidden_layers"]):
            at = f"encoder.layer.{layer}"
            q, k, v = (
                self._linear(x, f"{at}.attention.self.{part}")
                .reshape(many, long, heads, -1)
                .transpose(0, 2, 1, 3)
                for part in ("query", "key", "value")
            )
            looks = q @ k.transpose(0, 1, 3, 2) / math.sqrt(q.shape[-1])
            looks = np.exp(looks - looks.max(-1, keepdims=True))
            looks = looks / looks.sum(-1, keepdims=True)
            seen = (looks @ v).transpose(0, 2, 1, 3).reshape(many, long, -1)
            x = x + self._linear(seen, f"{at}.attention.output.dense")
            x = self._norm(x, f"{at}.attention.output.LayerNorm")
            wide = self._gelu(self._linear(x, f"{at}.intermediate.dense"))
            x = self._norm(x + self._linear(wide, f"{at}.output.dense"), f"{at}.output.LayerNorm")
        first = x[:, 0]
        return first / np.linalg.norm(first, axis=1, keepdims=True)
