"""The sides of the user's life that they make themselves, and what comes to be there."""

import asyncio
import random
import re
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.accounts import service as accounts
from app.core import clock
from app.core.db import lock_user
from app.core.errors import NotDone
from app.core.hub import Hub
from app.domains.memory import domain as memory
from app.domains.memory import notes, people
from app.domains.plans import domain as plans
from app.domains.plans import service as planning
from app.domains.plans.service import Wanted
from app.domains.reminders import domain as reminders
from app.domains.reminders import service as reminding
from app.domains.topics import service, sorter, tools
from app.domains.topics.domain import domain
from app.domains.topics.models import Topic
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.domain import Asking, Kit
from app.llm.model import ModelError
from tests.conftest import FakeModel, Reads, Says, call

pytestmark = pytest.mark.anyio
SOURCES = [plans.things, reminders.things, memory.things]
UNDO = {
    kind: undo
    for one in (memory.domain(), plans.domain({}), reminders.domain(), domain(SOURCES))
    for kind, undo in one.undo.items()
}


@pytest.fixture
def user(db):
    with db.begin() as session:
        return accounts.add_user(session, "小林").id


@pytest.fixture
def do(db, user):
    """Something in a transaction of its own, as the user."""

    def do(work):
        with db.begin() as session:
            lock_user(session, user)
            return work(session)

    return do


@pytest.fixture
def note(do, user):
    """Keeps one, and says what it is called."""

    def note(text, replaces=None, **more):
        def work(s):
            old = notes.by_ref(s, user, replaces) if replaces else None
            more.setdefault("said_at", clock.now())
            return f"n{notes.add(s, user, None, text, replaces=old, **more).before['id']}"

        return do(work)

    return note


@pytest.fixture
def plan(do, user):
    def plan(name):
        wanted = Wanted({"name": name})
        today = clock.now().date()
        return do(lambda s: planning.ref(planning.save(s, user, None, today, {}, wanted)[0]))

    return plan


@pytest.fixture
def remind(do, user):
    def remind(text):
        return do(lambda s: reminding.ref(reminding.save(s, user, None, text, None)[0]))

    return remind


@pytest.fixture
def make(do, user):
    def make(name, about=None):
        return do(lambda s: service.ref(service.save(s, user, None, name, about)[0]))

    return make


@pytest.fixture
def model():
    return Reads()


@pytest.fixture
def sort(db, user, model):
    """The work in the background, until nothing is left. How often the model was asked."""
    [chore] = sorter.chores(SOURCES, Kit(db, Hub(), model, None, None))

    async def sort():
        before = len(model.judged)
        for _ in range(50):
            with db.begin() as session:
                due = chore.find(session, clock.now())
            if not due:
                return len(model.judged) - before
            for id in due:
                await chore.do(id)
        raise AssertionError("it never ends")

    return sort


@pytest.fixture
def where(do, user):
    """What is in which, by its words and by the name of the side."""

    def where():
        def work(s):
            shown = service.look(s, user, SOURCES)
            names = {side.key: side.name for side in shown.sides}
            things = [thing for read in SOURCES for thing in read(s, user)]
            return {t.text: names[shown.places[t.ref]] for t in things if t.ref in shown.places}

        return do(work)

    return where


def move(user, ref, to):
    return lambda s: service.move(s, user, None, SOURCES, ref, to)


def last(s, kind=""):
    of = select(Change).where(Change.kind.startswith(kind), Change.kind.not_like("%.undone"))
    of = of.where(Change.undone_at.is_(None))
    return s.scalars(of.order_by(Change.id.desc()).limit(1)).one()


def take_back(user, kind="topics."):
    """The last thing done of this kind."""
    return lambda s: changes.undo(s, user, last(s, kind).id, UNDO).text


# --- what comes to be where ---


async def test_what_belongs_there_comes_by_itself(note, plan, remind, make, sort, where):
    note("装修预算八万")
    note("在银行上班")
    note("健康证要续了")
    plan("装修厨房")
    remind("周六去看装修样板")
    assert await sort() == 1
    assert where() == {"健康证要续了": "健康"}
    assert await sort() == 0
    make("装修")
    assert await sort() == 1
    there = {"装修预算八万": "装修", "装修厨房": "装修", "周六去看装修样板": "装修"}
    assert where() == there | {"健康证要续了": "健康"}
    # And what is said from now on.
    note("装修队下周一进场")
    assert await sort() == 1
    assert where()["装修队下周一进场"] == "装修"


async def test_a_new_one_takes_things_from_where_they_were(note, make, model, sort, where):
    note("装修花掉的都算财务")
    note("财务报表每月看一次")
    await sort()
    assert set(where().values()) == {"财务"}
    make("装修")
    await sort()
    # Only whether it takes them was asked, so nothing else can move for no reason.
    [asked] = [[one["name"] for one in m["topics"]] for _, m in model.judged[1:]]
    assert asked == ["装修"]
    assert where() == {"装修花掉的都算财务": "装修", "财务报表每月看一次": "财务"}


async def test_about_others(do, user, note, make, model, sort, where):
    do(lambda s: people.introduce(s, user, None, "爸爸"))
    note("每天量血压，健康还行", about="爸爸")
    note("下周三复查", about="爸爸")
    # Not the user's own health. Nothing to compare it with, so nothing to ask again and again.
    assert await sort() == 0
    assert where() == {}
    make("爸爸")
    assert await sort() == 1
    assert {one["own"] for one in model.judged[0][1]["topics"]} == {True}
    assert set(where()) == {"爸爸：每天量血压，健康还行", "爸爸：下周三复查"}
    ref = note("爱钓鱼", about="爸爸")
    with pytest.raises(NotDone, match="别人"):
        do(move(user, ref, "health"))


async def test_the_user_has_the_last_word(do, user, note, make, sort, where):
    ref = note("装修预算八万")
    home, trip = make("装修"), make("旅行")
    await sort()
    # It was put there by the model. Now the user says so too, and that holds.
    assert do(move(user, ref, home)).text == "“装修预算八万”就放在“装修”"
    assert do(move(user, ref, home)) is None
    assert do(move(user, ref, trip)).text == "“装修预算八万”放到了“旅行”"
    ref = note("装修预算九万", replaces=ref)
    make("预算")
    await sort()
    assert where() == {"装修预算九万": "旅行"}
    # Nowhere is a place too.
    assert do(move(user, ref, None)).text == "“装修预算九万”不再放在“旅行”"
    other = note("九千")
    assert do(move(user, other, None)).text == "“九千”哪儿也不放"
    make("九")
    assert await sort() == 0
    assert where() == {}


async def test_what_the_user_put_does_not_get_lost_with_it(do, user, note, make, sort, where):
    ref = note("财务和装修")
    await sort()
    trip = make("旅行")
    do(move(user, ref, trip))
    do(lambda s: service.remove(s, None, service.by_ref(s, user, trip)))
    await sort()
    assert where() == {"财务和装修": "财务"}
    do(take_back(user, "topics.removed"))
    make("装修")
    assert (await sort(), where()) == (0, {"财务和装修": "旅行"})


async def test_what_now_says_something_else_is_looked_at_again(do, user, note, plan, sort, where):
    ref = note("健康饮食")
    first = plan("健康第一")
    await sort()
    assert where() == {"健康饮食": "健康", "健康第一": "健康"}

    def rename(s):
        old = planning.by_ref(s, user, first)
        planning.save(s, user, None, clock.now().date(), {}, Wanted({"name": "财务第一"}), old)

    do(rename)
    note("爱吃辣", replaces=ref)
    # Until then it stays.
    assert where() == {"爱吃辣": "健康", "财务第一": "健康"}
    await sort()
    assert where() == {"财务第一": "财务"}
    do(take_back(user, "plans."))
    await sort()
    assert where() == {"健康第一": "健康"}


async def test_a_plan_going_on_is_not_sorted_again(do, user, plan, sort):
    ref = plan("健康第一")
    await sort()

    def more(s):
        old = planning.by_ref(s, user, ref)
        wanted = Wanted({}, steps=["早睡", "早起"])
        planning.save(s, user, None, clock.now().date(), {}, wanted, old)

    do(more)
    assert await sort() == 0


# --- while the model thinks ---


async def test_one_made_while_the_model_thinks(note, make, model, sort, where):
    note("装修预算八万")
    model.during = lambda: make("装修")
    assert await sort() == 2
    assert where() == {"装修预算八万": "装修"}


async def test_changed_while_the_model_thinks(do, user, note, make, model, sort, where):
    moved, reworded = note("健康证一"), note("健康证二")
    trip = make("旅行")

    def during():
        do(move(user, moved, trip))
        note("财务证", replaces=reworded)

    model.during = during
    assert await sort() == 2
    assert where() == {"健康证一": "旅行", "财务证": "财务"}


async def test_gone_or_renamed_while_the_model_thinks(do, user, note, make, model, sort, where):
    note("装修预算八万")
    home = make("装修")
    model.during = lambda: do(lambda s: service.remove(s, None, service.by_ref(s, user, home)))
    await sort()
    assert where() == {}
    model.during = lambda: do(lambda s: service.save(s, user, None, "搬家", topic=s.get(Topic, id)))
    id = int(make("装修")[1:])
    await sort()
    assert where() == {}
    assert await sort() == 0


async def test_its_place_goes_while_the_model_thinks_of_another(
    do, user, note, make, model, sort, where
):
    note("装修财务")
    home = make("装修")
    await sort()
    make("旅行")
    model.during = lambda: do(lambda s: service.remove(s, None, service.by_ref(s, user, home)))
    await sort()
    assert where() == {"装修财务": "财务"}


async def test_one_made_before_another_is_back(do, user, note, make, sort, where):
    note("装修厨房"), note("装修队姓王")
    home = make("装修")
    await sort()
    do(lambda s: service.remove(s, None, service.by_ref(s, user, home)))
    make("厨房")
    do(take_back(user, "topics.removed"))
    await sort()
    assert where() == {"装修厨房": "厨房", "装修队姓王": "装修"}


async def test_one_that_is_refused_does_not_keep_the_others(note, model, sort, where):
    for n in range(9):
        note(f"健康第{n}条")
    note("健康难言之隐")
    model.shy_of = "难言之隐"
    await sort()
    assert len(where()) == 9
    assert await sort() == 0


async def test_when_all_is_refused_nothing_is_lost(note, model, sort, where):
    """A wrong setting, and not something about these notes."""
    for n in range(9):
        note(f"健康第{n}条")
    answers, model.judge = model.judge, None
    asked = []

    def no(purpose, material):
        asked.append(len(material["things"]))
        raise ModelError("HTTP 400", again=False, its_own=True)

    model.judge = no
    with pytest.raises(ModelError):
        await sort()
    assert asked == [9, 4, 2, 1, 1]
    model.judge = answers
    await sort()
    assert len(where()) == 9


async def test_so_many_that_it_takes_too_long(note, model, sort, where):
    for n in range(30):
        note(f"健康第{n}条")
    answers, model.judge = model.judge, None

    def slow(purpose, material):
        if len(material["things"]) > 8:
            raise TimeoutError
        return answers(purpose, material)

    model.judge = slow
    await sort()
    assert len(where()) == 30


async def test_a_model_that_is_away_is_asked_again(note, model, sort, where):
    note("健康第一")
    answers, model.judge = model.judge, None

    def away(purpose, material):
        raise ModelError("away", again=False)

    model.judge = away
    with pytest.raises(ModelError):
        await sort()
    model.judge = answers
    assert await sort() == 1
    assert where() == {"健康第一": "健康"}


async def test_without_an_answer_it_stays_and_is_not_asked_again(do, user, note, make, db, where):
    model = FakeModel()
    [chore] = sorter.chores(SOURCES, Kit(db, Hub(), model, None, None))
    model.finds["sort things"] = [{"things": [{"id": 1, "topic": "x"}, {"id": 7}]}]
    note("装修预算八万")
    note("爱吃辣")
    await chore.do(user)
    assert (len(model.judged), where()) == (1, {})
    trip = make("旅行")
    model.finds["sort things"] = [{"things": [{"id": 1, "topic": trip}, {"id": 2, "topic": trip}]}]
    await chore.do(user)
    assert (len(model.judged), len(where())) == (2, 2)
    # What was in one that has gone is not left there, or it would wait for ever.
    model.finds["sort things"] = [{"things": []}]
    do(lambda s: service.remove(s, None, service.by_ref(s, user, trip)))
    await chore.do(user)
    assert (len(model.judged), where()) == (3, {})


async def test_many_at_once(note, make, model, sort, where):
    for n in range(95):
        note(f"装修第{n}件事")
    await sort()
    make("装修")
    model.judged.clear()
    assert await sort() == 3
    assert [len(m["things"]) for _, m in model.judged] == [40, 40, 15]
    # The newest first: that is what the user will look for.
    assert model.judged[0][1]["things"][0]["text"] == "装修第94件事"
    assert len(where()) == 95


async def test_no_two_domains_share_a_letter(db, user, note):
    note("健康第一")
    with db.begin() as session, pytest.raises(ValueError, match="letter"):
        service.look(session, user, [*SOURCES, memory.things])


# --- another name, and gone ---


async def test_another_name_empties_it_of_what_does_not_fit(do, user, note, make, sort, where):
    note("装修预算八万")
    note("旅行去云南")
    home = make("装修")
    await sort()
    change = do(
        lambda s: service.save(s, user, None, "旅行", topic=service.by_ref(s, user, home))[1]
    )
    assert change.text == "“装修”改名为“旅行”"
    await sort()
    assert where() == {"旅行去云南": "旅行"}
    do(take_back(user))
    await sort()
    assert where() == {"装修预算八万": "装修"}


async def test_removing_it_keeps_what_is_there(do, user, note, plan, make, model, sort, where):
    note("装修健康两不误")
    moved, stays = plan("学钢琴"), note("装修队姓王")
    home = make("装修")
    await sort()
    do(move(user, moved, home))
    before = where()
    assert before == {"装修健康两不误": "装修", "学钢琴": "装修", "装修队姓王": "装修"}
    removed = do(lambda s: service.remove(s, None, service.by_ref(s, user, home)).text)
    assert removed == "去掉了“装修”，里面的东西都还在"
    await sort()
    assert where() == {"装修健康两不误": "健康"}
    # Everything is back where it was, without asking the model whether it is.
    model.shy_of = "装修"
    do(take_back(user, "topics.removed"))
    assert where() == before
    # But not what the user has put somewhere since.
    do(lambda s: service.remove(s, None, service.by_ref(s, user, home)))
    do(move(user, stays, "money"))
    do(take_back(user, "topics.removed"))
    assert where() == before | {"装修队姓王": "财务"}


async def test_what_is_taken_back(do, user, note, make, sort, where):
    ref = note("装修预算八万")
    home = make("装修")
    await sort()
    do(move(user, ref, "money"))
    first = do(lambda s: last(s, "topics.").id)
    do(move(user, ref, None))
    with pytest.raises(NotDone, match="后来又改过"):
        do(lambda s: changes.undo(s, user, first, UNDO))
    # Where it is does not stand in the way of taking back what it is.
    do(take_back(user, "memory."))
    do(take_back(user))
    do(take_back(user))
    note("装修预算八万")
    await sort()
    assert where() == {"装修预算八万": "装修"}
    assert do(take_back(user)) == "新建了“装修”"
    assert where() == {}
    with pytest.raises(NotDone):
        do(lambda s: service.by_ref(s, user, home))


async def test_a_name_that_is_taken(do, user, make):
    home = make("装修")
    known = "本来就有"
    for name, why in (("财务", known), ("身边的人", known), ("装修", home), (" ", "名字")):
        with pytest.raises(NotDone, match=why):
            make(name)
    do(lambda s: service.remove(s, None, service.by_ref(s, user, home)))
    make("装修")
    with pytest.raises(NotDone, match="已经有"):
        do(take_back(user, "topics.removed"))
    for n in range(service.MOST - 1):
        make(f"第{n}件")
    with pytest.raises(NotDone, match="最多"):
        make("再来")


def test_of_someone_else(db, do, user, note, make):
    home, ref = make("装修"), note("装修预算八万")
    with db.begin() as session:
        other = accounts.add_user(session, "小周").id
        lock_user(session, other)
        with pytest.raises(NotDone):
            service.by_ref(session, other, home)
        with pytest.raises(NotDone):
            service.move(session, other, None, SOURCES, ref, "money")
        assert service.look(session, other, SOURCES).places == {}


@pytest.mark.parametrize("seed", range(10))
async def test_whatever_happens_it_comes_to_rest_where_it_belongs(
    do, user, note, plan, remind, make, model, sort, where, seed
):
    """Words, sides and hands at random, some of it while the model thinks. In the end nothing
    waits, and all that the user did not place is where its words say, if there is such a place."""
    pick = random.Random(seed)
    words = ["甲", "乙", "丙", "财务", "健康"]
    refs = []

    def step():
        text = "".join(pick.sample(words, 2)) + str(pick.randrange(1000))
        try:
            match pick.randrange(9):
                case 0:
                    refs.append(note(text))
                case 1:
                    note(text, replaces=pick.choice(refs))
                case 2:
                    refs.append(pick.choice([plan, remind])(text))
                case 3 | 4:
                    make(pick.choice(words[:3]))
                case 5:
                    own = do(lambda s: [one.key for one in service.sides(s, user) if one.own])
                    gone, name = pick.random() < 0.5, pick.choice(words[:3])

                    def work(s):
                        topic = service.by_ref(s, user, own[0])
                        if gone:
                            return service.remove(s, None, topic)
                        return service.save(s, user, None, name, topic=topic)

                    do(work)
                case 6:
                    sides = do(lambda s: [one.key for one in service.sides(s, user)])
                    do(move(user, pick.choice(refs), pick.choice([*sides, None])))
                case _:

                    def back(s):
                        ids = s.scalars(select(Change.id).where(Change.undone_at.is_(None))).all()
                        changes.undo(s, user, pick.choice(ids), UNDO)

                    do(back)
        except (NotDone, IndexError):
            pass

    for _ in range(60):
        step()
        if pick.random() < 0.4:
            model.during = pick.choice([None, step])
            await sort()
    model.during = None
    await sort()
    assert await sort() == 0

    def check(s):
        there = service.sides(s, user)
        placed = service._placements(s, user)
        by_key = {side.key: side for side in there}
        for thing in service._things(s, user, SOURCES):
            row = placed[thing.key]
            if row.by == "user":
                continue
            fits = {side.key for side in there if side.name in thing.text}
            assert (row.topic in fits) if fits else (row.topic not in by_key), thing.text

    do(check)


# --- in the chat ---


@pytest.fixture
def asking(user):
    return Asking(user, "Asia/Shanghai", clock.now())


async def test_the_tools(do, user, asking, note, plan, make, where):
    def use(tool, wanted):
        return do(lambda s: tool(s, asking, wanted)).data

    ref, other = note("预算八万"), plan("学钢琴")
    made = use(tools.save_topic, tools.SaveTopic(name="装修", id="null", about=""))
    assert made["id"].startswith("t") and "还不知道" in made["note"]
    assert do(lambda s: tools.brief(s, asking)) == f"［单独放的］\n- {made['id']} 装修"
    move_ = tools.tools(SOURCES)[1].work
    assert use(move_, tools.MoveToTopic(ids=[ref, other], to="装修")) == {"in": "装修"}
    assert where() == {"预算八万": "装修", "学钢琴": "装修"}
    use(move_, tools.MoveToTopic(ids=[ref.upper()], to=""))
    use(move_, tools.MoveToTopic(ids=[other], to="健康"))
    assert where() == {"学钢琴": "健康"}
    with pytest.raises(NotDone, match="装修、财务、健康"):
        use(move_, tools.MoveToTopic(ids=[ref], to="搬家"))
    with pytest.raises(NotDone, match="n999"):
        use(move_, tools.MoveToTopic(ids=["n999"], to="装修"))
    # The name said again is no description.
    use(tools.save_topic, tools.SaveTopic(id=made["id"], name="装修", about="跟装修相关的事"))
    assert do(lambda s: tools.brief(s, asking)) == f"［单独放的］\n- {made['id']} 装修"
    told = use(tools.save_topic, tools.SaveTopic(id=made["id"], about="厨房和卫生间"))
    assert told["about"] == "厨房和卫生间"
    assert "装修（厨房和卫生间）" in do(lambda s: tools.brief(s, asking))
    with pytest.raises(NotDone, match="哪一块"):
        use(tools.save_topic, tools.SaveTopic(name="装修", remove=True))
    use(tools.save_topic, tools.SaveTopic(id=made["id"], remove=True))
    assert do(lambda s: tools.brief(s, asking)) == ""


# --- on the page ---


def often(kit):
    return [replace(chore, every=0.05) for chore in sorter.chores(SOURCES, kit)]


async def test_on_the_page(serve, db):
    made = call("save_topic", {"name": "装修"})
    model = Reads(Says("", made), Says("建好了，有关的会自己放进去。"))
    parts = [plans.domain({}), reminders.domain(), replace(memory.domain(), chores=None)]
    async with serve(model, [*parts, replace(domain(SOURCES), chores=often)]) as device:
        http = device.http
        with db.begin() as session:
            user = accounts.find(session, "小林").id
            lock_user(session, user)
            notes.add(session, user, None, "装修预算八万", said_at=clock.now())
            [one] = notes.current(session, user, clock.now().date())
            ref = notes.ref(one)
        await device.ask("给装修单开一块")

        async def until(true):
            async with asyncio.timeout(5):
                while not true(all_ := (await http.get("/api/topics")).json()):
                    await asyncio.sleep(0.03)
            return all_

        all_ = await until(lambda all_: all_["places"])
        home, money, health = all_["topics"]
        assert (home["name"], home["number"], home["looking"]) == ("装修", 0, False)
        assert (money["key"], health["key"], health["number"]) == ("money", "health", None)
        assert all_["places"] == {ref: home["key"]}

        async def ok(method, at, body=None):
            answer = await http.request(method, f"/api/topics{at}", json=body)
            assert answer.status_code == 200, answer.text
            return answer.json()

        trip = await ok("POST", "", {"name": "旅行"})
        assert re.fullmatch(r"t\d+", trip["key"]) and trip["receipt"]["can_undo"]
        assert (await http.post("/api/topics", json={"name": "旅行"})).status_code == 409
        assert (await http.post("/api/topics", json={"name": "字" * 13})).status_code == 422
        moved = await ok("PUT", f"/things/{ref}", {"topic": trip["key"]})
        assert moved["receipt"]["text"] == "“装修预算八万”放到了“旅行”"
        assert (await ok("PUT", f"/things/{ref}", {"topic": trip["key"]}))["receipt"] is None
        assert (
            await http.put(f"/api/topics/things/{ref}", json={"topic": "t0"})
        ).status_code == 409
        renamed = await ok("PATCH", f"/{trip['key']}", {"name": "云南", "about": "去大理"})
        assert renamed["receipt"]["text"] == "“旅行”改名为“云南”：去大理"
        await ok("DELETE", f"/{trip['key']}")
        assert (await http.delete(f"/api/topics/{trip['key']}")).status_code == 409
        assert (await ok("GET", ""))["places"] == {}


def test_a_day_has_no_part_in_it(do, user, note):
    """A thing that is over is not sorted for ever, only because nobody ended it."""
    long_ago = clock.now() - timedelta(days=400)
    with clock.moved_to(long_ago):
        note("明天的事", until=(long_ago + timedelta(days=1)).date())
        assert len(do(lambda s: service.waiting(s, user, SOURCES))) == 1
    assert do(lambda s: service.waiting(s, user, SOURCES)) == []
