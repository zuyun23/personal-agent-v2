"""Finding by what is meant: it may help, and must never be in the way."""

import time
from datetime import timedelta
from pathlib import Path

import numpy
import pytest

from app import areas
from app.core import clock
from app.domains.memory import domain, finding, notes
from app.domains.memory.models import Note
from app.kernel.domain import Asking
from app.llm import meanings
from app.llm.meanings import Meanings
from tests.test_memory import crowd
from tests.test_memory import user as user  # noqa: PLC0414

HOME = Path(__file__).resolve().parents[2] / "data/models/bge-small-zh-v1.5"
DOMAIN = domain.domain()
ABOUT = ("猫 咪", "车 开 驾", "茶 喝")


class Fake:
    """What a text means is how many characters about each thing it has."""

    broken = False

    def __init__(self, home):
        if self.broken:
            raise OSError("cut off")

    def __call__(self, texts):
        rows = [[sum(c in text for c in about.split()) for about in ABOUT] for text in texts]
        return numpy.array(rows, float) + 0.01


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(meanings, "Bge", Fake)
    monkeypatch.setattr(Fake, "broken", False)
    return Fake


def settled(them: Meanings) -> None:
    until = time.monotonic() + 5
    while them._reading and time.monotonic() < until:
        time.sleep(0.005)
    assert not them._reading


TEXTS = ["养了一只猫", "刚学会开车", "爱喝茶"]


def test_the_first_time_there_is_no_answer_and_then_there_is(fake):
    them = Meanings(Path("x"))
    assert them.nearest(TEXTS, ["驾照"], 2) is None
    settled(them)
    assert them.nearest(TEXTS, ["驾照", "咪咪"], 1) == [[1], [0]]


def test_one_that_is_new_does_not_stop_the_rest(fake):
    them = Meanings(Path("x"))
    many = [f"{text}{n}" for n in range(10) for text in TEXTS]
    them.nearest(many, ["驾照"], 1)
    settled(them)
    assert them.nearest(["开车考驾照", *many], ["驾照"], 1) == [[2]]
    settled(them)
    assert them.nearest(["开车考驾照", *many], ["驾照"], 1) == [[0]]
    # With this many new ones the right one may be among them.
    new = [f"车{n}" for n in range(9)]
    assert them.nearest([*new, *many], ["驾照"], 1) is None


def test_a_broken_model_is_tried_once(fake, monkeypatch, caplog):
    monkeypatch.setattr(Fake, "broken", True)
    them = Meanings(Path("x"))
    for _ in range(3):
        assert them.nearest(TEXTS, ["驾照"], 1) is None
        settled(them)
    assert caplog.text.count("is off until") == 1


def test_a_question_that_cannot_be_read_ends_nothing(fake, monkeypatch):
    them = Meanings(Path("x"))
    them.nearest(TEXTS, ["驾照"], 1)
    settled(them)
    monkeypatch.setattr(them, "_model", lambda texts: 1 / 0)
    assert them.nearest(TEXTS, ["驾照"], 1) is None
    assert them.nearest(TEXTS, ["驾照"], 1) is None


def test_what_is_not_used_any_more_goes(fake, monkeypatch):
    monkeypatch.setattr(meanings, "KEPT", 3)
    them = Meanings(Path("x"), at_once=True)
    them.nearest(TEXTS, ["茶"], 1)
    them.nearest(["新的茶"], ["茶"], 1)
    assert list(them._known) == [*TEXTS[1:], "新的茶"]


def test_measuring_does_not_fall_back(fake, monkeypatch):
    monkeypatch.setattr(Fake, "broken", True)
    with pytest.raises(OSError):
        Meanings(Path("x"), at_once=True).nearest(TEXTS, ["茶"], 1)


def test_no_thread_to_be_had_ends_nothing(fake, monkeypatch):
    def start(self):
        raise RuntimeError("can't start new thread")

    them = Meanings(Path("x"))
    with monkeypatch.context() as less:
        less.setattr(meanings.Thread, "start", start)
        assert them.nearest(TEXTS, ["驾照"], 1) is None
    assert them.nearest(TEXTS, ["驾照"], 1) is None
    settled(them)
    assert them.nearest(TEXTS, ["驾照"], 1) == [[1]]


def test_what_is_used_stays_longest(fake, monkeypatch):
    monkeypatch.setattr(meanings, "KEPT", 3)
    them = Meanings(Path("x"))
    them.nearest(TEXTS, ["茶"], 1)
    settled(them)
    them.nearest(TEXTS[:1], ["茶"], 1)
    them.nearest(["新的茶"], ["茶"], 1)
    settled(them)
    assert list(them._known) == [TEXTS[2], TEXTS[0], "新的茶"]


def test_without_the_file_there_is_none(tmp_path, caplog):
    assert meanings.meanings(None) is None and not caplog.text
    assert meanings.meanings(tmp_path) is None and "no model in" in caplog.text


def test_the_app_gives_the_model_to_the_memory(fake, monkeypatch, settings, tmp_path):
    (tmp_path / "model.safetensors").touch()
    given = []
    monkeypatch.setattr(areas.memory, "domain", lambda nearest: given.append(nearest) or DOMAIN)
    for home in (tmp_path, None):
        areas.everything(settings.model_copy(update={"meanings": home}))
    assert given[0].__self__._home == tmp_path and given[1] is None


def test_of_something_long_the_end_is_read():
    asked = []
    find = finding.by_meaning(lambda texts, questions, most: asked.append(questions) or [[], []])
    find(TEXTS, "烦" * 900 + "带啥喝的", "久" * 900)
    [[alone, together]] = asked
    assert alone.endswith("带啥喝的") and together.endswith("带啥喝的") and "久" in together
    assert len(together) < 512


def test_both_ways_and_what_was_said_before():
    asked = []

    def nearest(texts, questions, most):
        asked.append(questions)
        return [[2], [1]][: len(questions)]

    find = finding.by_meaning(nearest)
    assert find(TEXTS, "猫呢", "上一句") == [2, 0, 1]
    assert find(TEXTS, "猫呢", "") == [2, 0]
    assert asked == [["猫呢", "上一句\n猫呢"], ["猫呢"]]
    # Nobody asked anything, as when it speaks up by itself.
    assert find(TEXTS, "", "") == [] and len(asked) == 2
    # No telling now: by words, as without it.
    assert finding.by_meaning(lambda *_: None)(TEXTS, "猫呢", "") == [0]


def test_the_note_that_is_meant_is_shown_among_many(db, user):
    asking = Asking(user, "Asia/Shanghai", clock.now(), None, "老头子好哪一口")
    with db.begin() as session:
        at = clock.now() - timedelta(days=30)
        session.add(Note(user_id=user, text="爸爸只喝六安瓜片", said_at=at))
        session.flush()

        def nearest(texts, questions, most):
            return [[i for i, text in enumerate(texts) if "瓜片" in text] for _ in questions]

        meant, words = domain.domain(nearest).brief, domain.domain().brief
        assert meant(session, asking) == words(session, asking) == notes.brief(session, asking)
        crowd(session, user)
        assert "瓜片" in meant(session, asking) and "瓜片" not in words(session, asking)


@pytest.mark.skipif(not (HOME / "model.safetensors").exists(), reason="the model is not here")
def test_the_model_itself():
    them = Meanings(HOME, at_once=True)
    texts = ["妈喜欢跳广场舞，每晚七点在县体育场", "头孢过敏", "爱喝茶", "长" * 900]
    asked = ["我娘吃完夜饭一般上哪儿活动", "下班去药店买点消炎药"]
    assert them.nearest(texts, asked, 1) == [[0], [1]]
