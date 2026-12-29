"""Which of many short texts mean about the same as a question, by a small model on this machine:
bge-small-zh-v1.5, run with nothing but numpy. No text leaves the machine for it.

It only ever helps. Whoever asks gets None whenever there is no answer right away: the model is
not there, not loaded yet, or broken, or too few of the texts were read. Then the texts are read
in a thread of its own, for the next time. These vectors are kept in memory only: a few hundred
texts take seconds to read again.

Whoever has thousands of texts keeps the vectors with them instead: `read` makes them, `closest`
looks through them. Nothing of that goes through what is kept here."""

import json
import logging
import math
import struct
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from pathlib import Path
from threading import Lock, Thread
from typing import Any

import numpy
from tokenizers import Tokenizer

log = logging.getLogger(__name__)

LONGEST, AT_ONCE = 512, 16
NUMBERS = {"F32": "<f4", "I64": "<i8"}
PACKED = "<f2"  # How a vector is kept: half the size, and the order stays the same.
# So many texts are remembered, 2 KB each. The ones not used for longest go first, so what the
# user took away does not stay for good.
KEPT = 20_000
# With more than this part of the texts not read yet, the best one may well be among them.
UNREAD = 0.1


class Bge:
    """The model itself: texts in, one vector for each, all of length one."""

    def __init__(self, home: Path) -> None:
        self._words = Tokenizer.from_file(str(home / "tokenizer.json")).compile()
        config = json.loads((home / "config.json").read_text())
        self._heads, self._layers = config["num_attention_heads"], config["num_hidden_layers"]
        raw = (home / "model.safetensors").read_bytes()
        start = 8 + struct.unpack("<Q", raw[:8])[0]
        self._w: dict[str, Any] = {}
        for name, one in json.loads(raw[8:start]).items():
            if name == "__metadata__":
                continue
            begin, _ = one["data_offsets"]
            count = math.prod(one["shape"])
            numbers = numpy.frombuffer(raw, NUMBERS[one["dtype"]], count, start + begin)
            self._w[name] = numbers.reshape(one["shape"])
        one, alike, other = self(["对花生过敏", "吃花生会不舒服", "明天去看电影"])
        if not one @ alike > one @ other:  # Not a number, too.
            raise ValueError("the model does not know what is alike")

    def __call__(self, texts: Sequence[str]) -> Any:
        # Those of one length together: then nothing has to be filled up.
        alike: dict[int, list[tuple[int, list[int]]]] = {}
        for i, text in enumerate(texts):
            ids = list(self._words.encode(text).ids)
            ids = ids if len(ids) <= LONGEST else [*ids[: LONGEST - 1], ids[-1]]
            alike.setdefault(len(ids), []).append((i, ids))
        found: list[Any] = [None] * len(texts)
        for rows in alike.values():
            for first in range(0, len(rows), AT_ONCE):
                some = rows[first : first + AT_ONCE]
                for (i, _), vector in zip(some, self._run([ids for _, ids in some]), strict=True):
                    found[i] = vector
        return numpy.array(found)

    def _linear(self, x: Any, name: str) -> Any:
        return x @ self._w[f"{name}.weight"].T + self._w[f"{name}.bias"]

    def _norm(self, x: Any, name: str) -> Any:
        middle = x.mean(-1, keepdims=True)
        spread = numpy.sqrt(((x - middle) ** 2).mean(-1, keepdims=True) + 1e-12)
        return (x - middle) / spread * self._w[f"{name}.weight"] + self._w[f"{name}.bias"]

    def _run(self, ids: list[list[int]]) -> Any:
        w = self._w
        many, long = len(ids), len(ids[0])
        x = w["embeddings.word_embeddings.weight"][numpy.array(ids)]
        x = x + w["embeddings.position_embeddings.weight"][:long]
        x = self._norm(x + w["embeddings.token_type_embeddings.weight"][0], "embeddings.LayerNorm")
        for layer in range(self._layers):
            at = f"encoder.layer.{layer}"
            q, k, v = (
                self._linear(x, f"{at}.attention.self.{part}")
                .reshape(many, long, self._heads, -1)
                .transpose(0, 2, 1, 3)
                for part in ("query", "key", "value")
            )
            looks = q @ k.transpose(0, 1, 3, 2) / math.sqrt(q.shape[-1])
            looks = numpy.exp(looks - looks.max(-1, keepdims=True))
            looks = looks / looks.sum(-1, keepdims=True)
            seen = (looks @ v).transpose(0, 2, 1, 3).reshape(many, long, -1)
            x = x + self._linear(seen, f"{at}.attention.output.dense")
            x = self._norm(x, f"{at}.attention.output.LayerNorm")
            wide = _gelu(self._linear(x, f"{at}.intermediate.dense"))
            x = self._norm(x + self._linear(wide, f"{at}.output.dense"), f"{at}.output.LayerNorm")
        first = x[:, 0]
        return first / numpy.linalg.norm(first, axis=1, keepdims=True)


def _gelu(x: Any) -> Any:
    z = numpy.abs(x) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * z)
    series = 0.0
    for a in (1.061405429, -1.453152027, 1.421413741, -0.284496736, 0.254829592):
        series = series * t + a
    return 0.5 * x * (1 + numpy.sign(x) * (1 - series * t * numpy.exp(-z * z)))


class Meanings:
    """`at_once`: read what is missing right away and let errors through. For measuring, where
    falling back without a word would measure something else."""

    def __init__(self, home: Path, *, at_once: bool = False) -> None:
        self._home, self._at_once = home, at_once
        self._model: Bge | None = None
        self._off = False
        self._known: OrderedDict[str, Any] = OrderedDict()
        self._waiting: OrderedDict[str, None] = OrderedDict()
        self._reading = False
        self._lock = Lock()
        # Which model it is. The vectors of another one say nothing here.
        self.name = home.name

    def read(self, texts: Sequence[str]) -> list[bytes]:
        """A vector for each, to be kept: 1 KB. A tenth of a second for a text of usual length."""
        return [vector.astype(PACKED).tobytes() for vector in self._loaded()(texts)]

    def closest(self, vectors: Sequence[bytes], asked: str, most: int) -> list[int] | None:
        """The places of the nearest, best first; None if there is no telling."""
        if not vectors:
            return []
        try:
            [question] = self._loaded()([asked])
            all_ = numpy.frombuffer(b"".join(vectors), PACKED).reshape(len(vectors), -1)
            near = all_.astype(numpy.float32) @ question
            return numpy.argsort(-near, kind="stable")[:most].tolist()
        except Exception:
            if self._at_once:
                raise
            log.exception("could not look for what is meant")
            return None

    def _loaded(self) -> Bge:
        # Two at the same moment load it twice, and one of the two is forgotten.
        model = self._model
        if model is None:
            model = self._model = Bge(self._home)
        return model

    def nearest(
        self, texts: Sequence[str], asked: Sequence[str], most: int
    ) -> list[list[int]] | None:
        """For each question the places of the nearest texts, best first."""
        if self._at_once:
            self._read(texts)
        elif not self._ready(texts):
            return None
        with self._lock:
            known = [(i, self._known[t]) for i, t in enumerate(texts) if t in self._known]
        try:
            vectors = numpy.array([vector for _, vector in known])
            near = self._model(asked) @ vectors.T
            best = numpy.argsort(-near, axis=1, kind="stable")[:, :most]
        except Exception:
            if self._at_once:
                raise
            self._give_up()
            return None
        return [[known[i][0] for i in row] for row in best]

    def _ready(self, texts: Sequence[str]) -> bool:
        """Whether enough is known to answer now. What is not, is read meanwhile."""
        with self._lock:
            if self._off:
                return False
            missing = 0
            for text in texts:
                if text in self._known:
                    self._known.move_to_end(text)
                else:
                    missing += 1
                    self._waiting[text] = None
            if self._waiting and not self._reading:
                try:
                    Thread(target=self._read_on, name="meanings", daemon=True).start()
                    self._reading = True
                except RuntimeError:  # No more threads just now: at the next question.
                    log.warning("could not start reading for what is meant")
            return self._model is not None and missing <= UNREAD * len(texts) < len(texts)

    def _read_on(self) -> None:
        try:
            while True:
                with self._lock:
                    some = list(self._waiting)[:AT_ONCE]
                    if not some:
                        self._reading = False
                        return
                self._read(some)
                with self._lock:
                    for text in some:
                        self._waiting.pop(text, None)
        except Exception:
            self._give_up()

    def _read(self, texts: Iterable[str]) -> None:
        model = self._loaded()
        new = [text for text in dict.fromkeys(texts) if text not in self._known]
        vectors = model(new) if new else ()
        with self._lock:
            self._known.update(zip(new, vectors, strict=True))
            while len(self._known) > KEPT:
                self._known.popitem(last=False)

    def _give_up(self) -> None:
        log.exception("finding by meaning is off until the next start")
        with self._lock:
            self._off, self._reading, self._model = True, False, None
            self._known.clear()
            self._waiting.clear()


def meanings(home: Path | None) -> Meanings | None:
    """None without a model: it is not part of the program, see scripts/get-meanings.sh."""
    if home is None:
        return None
    if not (home / "model.safetensors").is_file():
        log.warning("no model in %s: notes are found by their words", home)
        return None
    return Meanings(home)
