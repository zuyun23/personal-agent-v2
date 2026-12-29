"""Old talk is found by what it is about, too, and as before without the model for that."""

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.accounts import service
from app.chat import domain, meant, search
from app.chat.models import MESSAGE_SEQ, Message, TalkMeaning
from app.core import clock
from app.core.hub import Hub
from app.kernel.domain import Asking, Kit
from app.llm.meanings import Meanings
from tests.test_meanings import Fake
from tests.test_meanings import fake as fake  # noqa: PLC0414


@pytest.fixture
def user(db):
    with db.begin() as session:
        return service.add_user(session, "小林").id


def talk(db, user, question, answer="嗯。", days=30):
    with db.begin() as session:
        place = session.scalar(select(MESSAGE_SEQ.next_value()))
        at = clock.now() - timedelta(days=days)
        for role, text in (("user", question), ("assistant", answer)):
            if text is not None:
                seq = place if role == "user" else session.scalar(select(MESSAGE_SEQ.next_value()))
                session.add(
                    Message(
                        id=uuid4(), seq=seq, place=place, user_id=user, role=role, text=text,
                        created_at=at,
                    )
                )  # fmt: skip


def chore(db, them):
    [found] = meant.chores(Kit(db, Hub(), None, None, None), them)
    return found


def due(db, them):
    with db.begin() as session:
        return chore(db, them).find(session, clock.now())


def look(db, user, them, *words, **when):
    with db.begin() as session:
        asking = Asking(user, "Asia/Shanghai", clock.now())
        return search.search(session, asking, search.Search(words=list(words), **when), them)


def texts(lines):
    return [line["text"] for line in lines]


@pytest.mark.anyio
async def test_found_by_what_it_is_about(db, user, fake):
    them = Meanings(Path("x"))
    talk(db, user, "刚学会开车", "恭喜")
    for n in range(8):
        talk(db, user, f"茶 {n}", days=20)
    assert due(db, them) == ["talks"]
    await chore(db, them).do("talks")
    assert due(db, them) == []
    result = look(db, user, them, "驾照")
    assert result.data["found"] == [] and result.note == "没有找到原话"
    assert texts(result.data["close"])[:2] == ["刚学会开车", "恭喜"]
    assert len(result.data["close"]) == 2 * search.MOST_CLOSE
    # Without the model it is as before.
    assert look(db, user, None, "驾照").data == {"found": []}


@pytest.mark.anyio
async def test_what_the_words_found_is_not_there_twice(db, user, fake):
    them = Meanings(Path("x"))
    talk(db, user, "开车去", "开车小心")
    talk(db, user, "学开车", "好")
    await chore(db, them).do("talks")
    data = look(db, user, them, "开车").data
    assert texts(data["found"]) == ["开车去", "开车小心", "学开车"]
    assert texts(data["close"]) == ["学开车", "好"]


@pytest.mark.anyio
async def test_only_ones_own_talk_and_only_of_those_days(db, user, fake):
    them = Meanings(Path("x"))
    with db.begin() as session:
        other = service.add_user(session, "小周").id
    talk(db, other, "开车")
    talk(db, user, "车坏了", days=50)
    talk(db, user, "车修好了", days=10)
    await chore(db, them).do("talks")
    assert texts(look(db, user, them, "驾照").data["close"]) == [
        "车坏了",
        "嗯。",
        "车修好了",
        "嗯。",
    ]
    since = (clock.now() - timedelta(days=20)).date()
    assert texts(look(db, user, them, "驾照", after=since).data["close"])[0] == "车修好了"
    assert texts(look(db, user, them, "驾照", before=since).data["close"])[0] == "车坏了"


@pytest.mark.anyio
async def test_what_has_no_answer_or_no_words_waits(db, user, fake):
    them = Meanings(Path("x"))
    talk(db, user, "开车", None)
    talk(db, user, "", "一张车的照片")
    assert due(db, them) == []


@pytest.mark.anyio
async def test_the_latest_first_and_another_model_reads_again(db, user, fake, monkeypatch):
    them = Meanings(Path("x"))
    for n in range(3):
        talk(db, user, f"车 {n}", days=30 - n)
    monkeypatch.setattr(meant, "AT_ONCE", 1)
    monkeypatch.setattr(meant, "ROUND", 0.0001)
    while due(db, them):
        await chore(db, them).do("talks")
        with db.begin() as session:
            first = session.scalars(select(Message.text).join(TalkMeaning)).all()
        assert "车 2" in first
    other = Meanings(Path("y"))
    assert due(db, other) == ["talks"]
    assert "close" not in look(db, user, other, "驾照").data
    monkeypatch.setattr(meant, "ROUND", 5)
    await chore(db, other).do("talks")
    assert len(look(db, user, other, "驾照").data["close"]) == 6
    with db.begin() as session:
        assert len(session.scalars(select(TalkMeaning)).all()) == 3


@pytest.mark.anyio
async def test_a_broken_model_is_in_nobodys_way(db, user, fake, monkeypatch):
    them = Meanings(Path("x"))
    talk(db, user, "开车")
    await chore(db, them).do("talks")
    monkeypatch.setattr(Fake, "broken", True)
    again = Meanings(Path("x"))
    data = look(db, user, again, "开").data
    assert texts(data["found"]) == ["开车"] and "close" not in data
    with pytest.raises(OSError):
        talk(db, user, "车")
        await chore(db, again).do("talks")


@pytest.mark.anyio
async def test_gone_while_it_was_read(db, user, fake, monkeypatch):
    them = Meanings(Path("x"))
    talk(db, user, "开车")
    read = them.read

    def meanwhile(some):
        with db.begin() as session:
            session.execute(delete(Message))
        return read(some)

    monkeypatch.setattr(them, "read", meanwhile)
    await chore(db, them).do("talks")
    with db.begin() as session:
        assert session.scalars(select(TalkMeaning)).all() == []


@pytest.mark.anyio
async def test_what_was_said_just_now_takes_no_room(db, user, fake):
    them = Meanings(Path("x"))
    talk(db, user, "车险在平安买的", days=200)
    for _ in range(8):
        talk(db, user, "开车", days=0)
    await chore(db, them).do("talks")
    assert texts(look(db, user, them, "驾照").data["close"]) == ["车险在平安买的", "嗯。"]


@pytest.mark.anyio
async def test_what_the_words_found_takes_no_room_either(db, user, fake):
    them = Meanings(Path("x"))
    for _ in range(6):
        talk(db, user, "开车", "开车")
    talk(db, user, "车 茶", days=40)
    await chore(db, them).do("talks")
    assert texts(look(db, user, them, "开车").data["close"]) == ["车 茶", "嗯。"]


@pytest.mark.anyio
async def test_one_that_cannot_be_read_holds_up_no_other(db, user, fake, monkeypatch):
    them = Meanings(Path("x"))
    talk(db, user, "车 坏字", days=5)
    talk(db, user, "车", days=40)
    read = them.read

    def choking(some):
        if any("坏字" in text for text in some):
            raise ValueError
        return read(some)

    monkeypatch.setattr(them, "read", choking)
    await chore(db, them).do("talks")
    assert due(db, them) == []
    assert texts(look(db, user, them, "驾照").data["close"]) == ["车", "嗯。"]


def test_the_real_model_and_what_is_kept_of_it():
    home = Path(__file__).resolve().parents[2] / "data/models/bge-small-zh-v1.5"
    if not (home / "model.safetensors").is_file():
        pytest.skip("no model here")
    them = Meanings(home)
    kept = them.read(["老王把店搬到锦园小区了", "晚上吃什么好", "血压有点高"])
    assert {len(one) for one in kept} == {1024}
    assert them.closest(kept, "铺子新地址", 1) == [0]
    assert them.closest([], "铺子", 1) == []


def test_the_model_is_told_only_when_there_is_something_to_tell():
    [with_it], [without] = domain.domain(Meanings(Path("x"))).tools, domain.domain().tools
    assert "close" in with_it.description and "close" not in without.description
    kit = Kit(None, None, None, None, None)
    names = [
        [one.name for one in domain.domain(m).chores(kit)] for m in (None, Meanings(Path("x")))
    ]
    assert names[1] == [*names[0], "what talks mean"]
