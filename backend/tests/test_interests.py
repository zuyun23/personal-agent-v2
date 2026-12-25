"""What the user talks about: what is kept of it, how it is counted, and that it can be told
not to be."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.accounts import service as accounts
from app.chat import public as chat
from app.core import clock
from app.core.errors import NotDone
from app.domains.memory import interests, tools
from app.domains.memory.domain import domain
from app.domains.memory.listening import Said, listen
from app.domains.memory.models import Hearing, Mention
from app.kernel import changes
from app.kernel.domain import Asking, Kit, briefs, noticed
from app.llm.model import ModelError
from tests.conftest import FakeModel

pytestmark = pytest.mark.anyio
HERE = ZoneInfo("Asia/Shanghai")
TODAY = date(2026, 12, 25)
DAY = timedelta(days=1)
LISTEN = "listen for interests"


@pytest.fixture
def user(db):
    with db.begin() as s:
        id = accounts.add_user(s, "小林").id
        interests.switch(s, id, True)
    return id


@pytest.fixture
def talks(monkeypatch):
    """What was said, in place of a chat: (when, question, answer)."""
    all_ = []

    def exchanges(session, user_id, *, after=None, up_to=None, limit):
        found = [
            chat.Exchange(turn_id=None, number=n, question=q, answer=a, at=at)
            for n, (at, q, a) in enumerate(all_, 1)
            if n > (after or 0)
        ]
        return found[:limit] if after is not None else found[-limit:]

    monkeypatch.setattr(interests.chat, "exchanges", exchanges)
    return all_


def at(day, hour=20):
    return datetime(day.year, day.month, day.day, hour, tzinfo=HERE)


def heard(area="吃喝", things=("水煮鱼",), quote="水煮鱼", ref="u1", whose="self"):
    return {"ref": ref, "area": area, "things": list(things), "quote": quote, "whose": whose}


def hears(*found):
    model = FakeModel()
    model.finds[LISTEN] = [{"heard": list(found)}]
    return model


class Nobody:
    def tell(self, user_id):
        pass


async def night(db, model, now=None):
    [chore] = interests.chores(Kit(db, Nobody(), model, lambda *_: "", lambda *_: []))
    with clock.moved_to(now or at(TODAY, 5)):
        with db.begin() as s:
            due = chore.find(s, clock.now())
        for key in due:
            await chore.do(key)
    return len(due)


def talked(db, user, *days, area="吃喝", things=("水煮鱼",)):
    with db.begin() as s:
        for day in days:
            row = {"area": area, "things": list(things), "quote": "水煮鱼怎么做"}
            s.add(Mention(user_id=user, day=day, **row))


def shown(db, user, today=TODAY):
    with db.begin() as s:
        return [
            (one.area, len(one.days), one.in_order()) for one in interests.current(s, user, today)
        ]


# --- what is kept ---


async def said(text, *found):
    model = hears(*found)
    return [(h.area, h.things) for h in await listen(model, [Said("u1", text, True)])]


async def test_only_what_the_user_wrote():
    text = "水煮鱼怎么做，和麻婆豆腐比呢"
    assert await said(text, heard(things=["水煮鱼", "川菜", "麻婆 豆腐"])) == [
        ("吃喝", ("水煮鱼", "麻婆 豆腐"))
    ]
    assert await said(text, heard(quote="我爱吃水煮鱼")) == []
    assert await said(text, heard(ref="u7")) == []
    assert await said(text, heard(area="健康")) == []
    assert await said(text, heard(whose="other")) == []
    assert await said(text, heard(), heard(things=["麻婆豆腐"])) == [
        ("吃喝", ("水煮鱼", "麻婆豆腐"))
    ]


@pytest.mark.parametrize(
    "text", ["胃病犯了，水煮鱼能吃吗", "分手了，想吃水煮鱼", "网贷还不上了，水煮鱼都吃不起"]
)
async def test_nothing_from_a_talk_about_what_is_private(text):
    assert await said(text, heard()) == []


# --- when it is read ---


async def test_a_day_is_read_once_it_is_over(db, user, talks):
    talks += [
        (at(TODAY - DAY, 23), "水煮鱼怎么做", "先……"),
        (at(TODAY, 2), "睡不着，看看菜谱", "……"),
    ]
    assert await night(db, hears(heard()), at(TODAY, 3)) == 0
    model = hears(heard())
    assert await night(db, model, at(TODAY, 5)) == 1
    assert len(model.judged) == 1
    assert await night(db, hears(heard()), at(TODAY, 6)) == 0
    with db.begin() as s:
        assert s.query(Mention).one().day == TODAY - DAY


async def test_what_is_of_today_waits(db, user, talks):
    talks += [(at(TODAY - DAY), "水煮鱼怎么做", "……"), (at(TODAY, 9), "寿司呢", "……")]
    model = hears(heard())
    assert await night(db, model, at(TODAY, 10)) == 1
    assert "寿司" not in str(model.judged)
    with db.begin() as s:
        assert s.get(Hearing, user).exchange == 1


async def test_long_ago_is_passed_over_without_asking(db, user, talks):
    talks += [(at(TODAY - 200 * DAY), "水煮鱼怎么做", "……")]
    model = hears(heard())
    assert await night(db, model) == 1
    assert not model.judged
    assert await night(db, model) == 0


async def test_off_nothing_is_read_and_not_later_either(db, user, talks):
    with db.begin() as s:
        interests.switch(s, user, False)
    talks += [(at(TODAY - DAY), "水煮鱼怎么做", "……")]
    assert await night(db, hears(heard())) == 0
    with db.begin() as s:
        interests.switch(s, user, True)
    assert await night(db, hears(heard())) == 0


async def test_what_is_private_further_on_counts_too(db, user, talks):
    long = "水煮鱼怎么做" + "嗯" * 500 + "我得了癌症"
    talks += [(at(TODAY - DAY), long, "……"), (at(TODAY - DAY), "寿司呢", "……")]
    model = hears(heard())
    await night(db, model)
    assert "水煮鱼" not in str(model.judged[0]) and "寿司" in str(model.judged[0])
    with db.begin() as s:
        assert not s.query(Mention).count()


async def test_never_on_it_passes_over_nothing(db, talks):
    talks += [(at(TODAY - DAY), "水煮鱼怎么做", "……")]
    with db.begin() as s:
        id = accounts.add_user(s, "小周").id
        interests.switch(s, id, False)
        interests.switch(s, id, True)
    assert await night(db, hears(heard())) == 1


async def test_it_gives_up_on_a_piece(db, user, talks):
    talks += [(at(TODAY - DAY), "水煮鱼怎么做", "……")]
    model = FakeModel()
    model.finds[LISTEN] = [ModelError("no", again=False, its_own=True)]
    for _ in range(2):
        with pytest.raises(ModelError):
            await night(db, model)
    await night(db, model)
    assert await night(db, hears(heard())) == 0


# --- counting ---


def test_three_days_or_the_same_again_a_week_later(db, user):
    talked(db, user, TODAY, TODAY, TODAY, TODAY - DAY)
    assert shown(db, user) == []
    talked(db, user, TODAY - 2 * DAY)
    assert shown(db, user) == [("吃喝", 3, [("水煮鱼", 3)])]
    talked(db, user, TODAY - 9 * DAY, TODAY, area="运动", things=["湖人"])
    talked(db, user, TODAY - 9 * DAY, area="旅行", things=["大理"])
    talked(db, user, TODAY, area="旅行", things=["哈尔滨"])
    assert [area for area, *_ in shown(db, user)] == ["吃喝", "运动"]


def test_it_goes_away_by_itself(db, user):
    talked(db, user, *(TODAY - n * DAY for n in range(3)))
    assert shown(db, user, TODAY + 80 * DAY)
    assert not shown(db, user, TODAY + 90 * DAY)


def test_one_thing_written_in_two_ways(db, user):
    talked(db, user, TODAY - 9 * DAY, things=["Pixel 12"], area="数码")
    talked(db, user, TODAY, things=["pixel12"], area="数码")
    assert shown(db, user) == [("数码", 2, [("pixel12", 2)])]


def test_only_the_chat_gets_it(db, user):
    talked(db, user, *(TODAY - n * DAY for n in range(3)))
    asking = Asking(user, "Asia/Shanghai", at(TODAY))
    with db.begin() as s:
        assert "i1 吃喝：近 90 天有 3 天聊到，最近 12月25日；水煮鱼 3 天" in noticed(
            [domain()], s, asking
        )
        assert "水煮鱼" not in briefs([domain()], s, asking)


# --- told not to ---


def test_one_thing_or_all_of_it(db, user):
    talked(db, user, *(TODAY - n * DAY for n in range(3)))
    talked(db, user, *(TODAY - n * DAY for n in range(4)), things=["寿司"])
    with db.begin() as s:
        first = interests.unhear(s, user, None, "i1", "寿司")
        with pytest.raises(NotDone):
            interests.unhear(s, user, None, "i1", "寿司")
        with pytest.raises(NotDone):
            interests.unhear(s, user, None, "i99")
    assert shown(db, user) == [("吃喝", 3, [("水煮鱼", 3)])]
    with db.begin() as s:
        interests.unhear(s, user, None, "i1")
    assert shown(db, user) == []
    with db.begin() as s:
        last = s.query(changes.Change).order_by(changes.Change.id.desc()).first()
        changes.undo(s, user, last.id, domain().undo)
        changes.undo(s, user, first.id, domain().undo)
    assert shown(db, user)[0][1] == 4


def test_the_assistant_can_be_told(db, user):
    talked(db, user, *(TODAY - n * DAY for n in range(3)))
    asking = Asking(user, "Asia/Shanghai", at(TODAY), question="别记我聊吃的了")
    with db.begin() as s:
        found = tools.update_notes(s, asking, tools.UpdateNotes(end=["i1 水煮鱼"]))
    assert found.data["done"] == ["不再留意：吃喝里的水煮鱼"]
    assert shown(db, user) == []
