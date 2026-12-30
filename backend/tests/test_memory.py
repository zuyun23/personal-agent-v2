"""Notes and people: what is kept, what a receipt takes back, and what the background reads."""

import ast
import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select

from app.accounts import service
from app.accounts.models import User
from app.chat.models import Turn
from app.core import clock
from app.core.dates import Yearly, written
from app.core.db import lock_user
from app.core.errors import NotDone
from app.domains.memory import finding, keeper, notes, people, tools
from app.domains.memory.domain import domain
from app.domains.memory.models import Note, Person, PersonDay, Portrait, Reading
from app.domains.memory.reader import (
    Ending,
    Kept,
    Material,
    NewNote,
    Outcome,
    Passage,
    _rest,
    read,
)
from app.kernel import changes
from app.kernel.changes import Change
from app.kernel.domain import Asking
from app.llm.model import ModelError
from tests.conftest import FakeModel, Says, call

pytestmark = pytest.mark.anyio
TODAY = date(2026, 12, 23)
UNDO = domain().undo


@pytest.fixture
def user(db):
    with db.begin() as session:
        return service.add_user(session, "小林").id


def add(session, user, text, **more):
    more.setdefault("said_at", clock.now())
    return notes.add(session, user, None, text, **more)


def brief(session, user, at=None):
    return notes.brief(session, Asking(user, "Asia/Shanghai", at or clock.now()))


def texts(session, user):
    return [note.text for note in notes.current(session, user, clock.now().date())]


# --- people ---


@pytest.mark.parametrize(
    "words",
    [
        ("我妈", "老妈"),
        ("老婆", "女朋友"),
        ("女朋友", "我对象"),
        ("外婆", "姥姥"),
        ("老公", "男友"),
    ],
)
def test_two_words_for_the_same_person(db, user, words):
    with db.begin() as session:
        first = people.someone(session, user, words[0])
        assert people.someone(session, user, words[1]) is first


def test_different_people_stay_different(db, user):
    with db.begin() as session:
        found = {
            people.someone(session, user, name).id for name in ("妈妈", "爸爸", "小禾", "姐姐")
        }
        assert len(found) == 4
        assert people.someone(session, user, "朋友") is None
        assert people.someone(session, user, "我") is None


def test_a_name_told_later_goes_to_the_person_known_by_a_word(db, user):
    with db.begin() as session:
        wife = people.someone(session, user, "女朋友")
        same, change = people.introduce(session, user, None, "小禾", "老婆")
        assert same is wife and same.name == "小禾" and same.relation == "老婆"
        assert "小禾" in change.text
        assert people.find(session, user, "我女朋友") is wife
        assert people.find(session, user, "对象") is wife
        # Told once more, it is no news.
        assert people.introduce(session, user, None, "小禾", "女朋友")[1] is None
    with db.begin() as session:
        changes.undo(session, user, change.id, UNDO)
        assert session.get(Person, wife.id).name == "女朋友"


def test_a_mother_is_a_mother(db, user):
    with db.begin() as session:
        people.introduce(session, user, None, "妈妈", None)
        assert people.introduce(session, user, None, "我妈", "母亲")[1] is None


def test_a_relation_that_changed(db, user):
    with db.begin() as session:
        person, _ = people.introduce(session, user, None, "小王", "同事")
        change = people.introduce(session, user, None, "小王", "老板")[1]
        assert change.text == "改了：小王，同事 → 老板" and person.relation == "老板"
        changes.undo(session, user, change.id, UNDO)
        assert person.relation == "同事"


def test_the_next_date_of_a_lunar_day_is_told_at_once(db, user):
    asking = Asking(user, "Asia/Shanghai", datetime(2027, 3, 14, 1, 30, tzinfo=UTC))
    [save] = [tool for tool in domain().tools if tool.name == "save_person"]
    wife = {"name": "老伴", "days": [{"month": 2, "day": 16, "lunar": True}]}
    with db.begin() as session:
        lock_user(session, user)
        done = save.work(session, asking, save.arguments(**wife)).data["done"]
    assert done[-1] == "老伴的生日（农历二月十六）下一次是2027年3月23日（9天后，星期二）"


def test_a_day_that_is_corrected_is_not_removed_as_well(db, user):
    asking = Asking(user, "Asia/Shanghai", datetime(2027, 3, 14, 1, 30, tzinfo=UTC))
    [save] = [tool for tool in domain().tools if tool.name == "save_person"]

    def told(**wanted):
        with db.begin() as session:
            lock_user(session, user)
            return save.work(session, asking, save.arguments(name="外婆", **wanted)).data["done"]

    told(days=[{"month": 4, "day": 8}, {"what": "金婚", "month": 10, "day": 2}])
    corrected = told(days=[{"month": 4, "day": 18}], remove_days=["外婆的生日", "金婚"])
    assert corrected == ["改了：外婆的生日，4月8日 → 4月18日", "删了：外婆的金婚（10月2日）"]
    with db.begin() as session:
        days = [
            (day.what, str(day.yearly))
            for day in session.scalars(select(PersonDay))
            if not day.ended_at
        ]
    assert days == [("生日", "4月18日")]
    assert told(remove_days=["生日"]) == ["删了：外婆的生日（4月18日）"]


def test_a_day_goes_by_any_word_for_the_person(db, user):
    with db.begin() as session:
        mum, _ = people.introduce(session, user, None, "老妈", None, ("方阿姨",))
        wife, _ = people.introduce(session, user, None, "阿青", "老婆")
        named = [
            (mum, ("妈妈的生日", "妈的 生日", "方阿姨生日", "生日", None)),
            (wife, ("媳妇的生日", "阿青生日", "老婆生日")),
        ]
        for person, words in named:
            assert {people.day_name(session, person, w) for w in words} == {"生日"}
        assert people.day_name(session, mum, "妈祖诞辰") == "妈祖诞辰"


def test_a_note_that_is_replaced_may_be_named_twice(db, user):
    asking = Asking(user, "Asia/Shanghai", datetime(2027, 3, 14, 1, 30, tzinfo=UTC))
    [update] = [tool for tool in domain().tools if tool.name == "update_notes"]
    with db.begin() as session:
        lock_user(session, user)
        old = f"n{add(session, user, '每月存2000').before['id']}"
        # The second time without the n.
        wanted = update.arguments(add=[{"text": "每月存3000", "replaces": old}], end=[old[1:]])
        assert update.work(session, asking, wanted).data["done"] == [
            "改了：每月存2000 → 每月存3000"
        ]
        assert texts(session, user) == ["每月存3000"]


def test_a_name_that_was_wrong_makes_no_second_person(db, user):
    with db.begin() as session:
        person, _ = people.introduce(session, user, None, "陈静怡", "同学")
        people.set_day(session, user, None, person, "生日", Yearly(6, 3))
        same, change = people.introduce(session, user, None, "陈静仪", "同学", was="陈静怡")
        assert same is person and person.name == "陈静仪"
        assert change.text == "改了名字：陈静怡 → 陈静仪（同学）"
        assert people.find(session, user, "陈静怡") is None
        changes.undo(session, user, change.id, UNDO)
        assert person.name == "陈静怡" and person.relation == "同学"
        # Nobody of that name, or the right one is there as well: nothing else is touched.
        other, _ = people.introduce(session, user, None, "周岚", None, was="周兰")
        assert other is not person
        with pytest.raises(NotDone, match="两个人"):
            people.introduce(session, user, None, "周岚", None, was="陈静怡")
        assert person.name == "陈静怡"


def test_the_notes_get_the_right_name_as_well(db, user):
    def noted():
        with db.begin() as session:
            return texts(session, user)

    def pictured():
        with db.begin() as session:
            return [one["text"] for one in session.get(Portrait, user).sentences]

    at = datetime(2027, 3, 14, 1, 30, tzinfo=UTC)
    with db.begin() as session:
        people.introduce(session, user, None, "方晓林", "客户")
        notes.add(session, user, None, "方晓林在宁波做灯具", said_at=at, about="方晓林")
        long = "方晓林" + "很" * 197
        notes.add(session, user, None, long, said_at=at, about="方晓林")
        notes.add(session, user, None, "方晓林是一家店的名字", said_at=at)
        first, _, shop = notes.current(session, user, at.date())
        sentences = [
            {"text": "方晓林在宁波。", "notes": [first.id]},
            {"text": "你常去方晓林。", "notes": [shop.id]},
        ]
        session.add(Portrait(user_id=user, sentences=sentences, of="", made_at=at))
        session.flush()
        _, change = people.introduce(session, user, None, "方小琳琳", "客户", was="方晓林")
    # Not where there is no room for it, nor where it is not about them.
    assert noted() == ["方小琳琳在宁波做灯具", long, "方晓林是一家店的名字"]
    assert pictured() == ["方小琳琳在宁波。", "你常去方晓林。"]
    with db.begin() as session:
        changes.undo(session, user, change.id, UNDO)
    assert noted() == ["方晓林在宁波做灯具", long, "方晓林是一家店的名字"]
    assert pictured() == ["方晓林在宁波。", "你常去方晓林。"]


def test_a_name_is_put_right_and_nothing_that_looks_like_it(db, user):
    at = datetime(2027, 3, 14, 1, 30, tzinfo=UTC)

    def corrected(was, name, *others, texts, also=()):
        """What the notes and the portrait say then, and that taking it back leaves no trace."""
        with db.begin() as session:
            session.execute(delete(Portrait))
            session.execute(delete(Note))
            session.execute(delete(Person))
            person, _ = people.introduce(session, user, None, also[0] if also else was, None, also)
            if also:
                people.introduce(session, user, None, also[0], None, (was,))
            for other in others:
                people.introduce(session, user, None, other)
            for text in texts:
                notes.add(session, user, None, text, said_at=at, about=was)

            def said():
                kept = [n.text for n in notes.current(session, user, at.date())]
                return kept, [one["text"] for one in session.get(Portrait, user).sentences]

            ids = [note.id for note in notes.current(session, user, at.date())]
            pictured = [{"text": f"{text}。", "notes": [ids[0]]} for text in texts]
            session.add(Portrait(user_id=user, sentences=pictured, of="", made_at=at))
            session.flush()
            before = said()
            _, change = people.introduce(session, user, None, name, None, was=was)
            now = said()
            assert now[1] == [f"{text}。" for text in now[0]]
            changes.undo(session, user, change.id, UNDO)
            assert said() == before
            return now[0]

    both = ["李明明和李明都来"]
    assert corrected("李明", "李明明", texts=both) == ["李明明和李明明都来"]
    assert corrected("李明", "李铭", "李明明", texts=both) == ["李明明和李铭都来"]
    assert corrected("林", "琳", texts=["林在园林局上班"]) == ["林在园林局上班"]
    # The wrong one was only another name.
    texts = ["陈静仪爱跳舞"]
    assert corrected("陈静仪", "陈静怡", texts=texts, also=("阿静",)) == ["陈静怡爱跳舞"]


def test_the_portrait_names_people_their_notes_do_not(db, user):
    at = datetime(2027, 3, 14, 1, 30, tzinfo=UTC)
    with db.begin() as session:
        people.introduce(session, user, None, "方晓林", "客户")
        notes.add(session, user, None, "在宁波做灯具", said_at=at, about="方晓林")
        [note] = notes.current(session, user, at.date())
        sentences = [{"text": "方晓林在宁波做灯具。", "notes": [note.id]}]
        session.add(Portrait(user_id=user, sentences=sentences, of="", made_at=at))
        session.flush()
        people.introduce(session, user, None, "方小琳", "客户", was="方晓林")
        assert session.get(Portrait, user).sentences[0]["text"] == "方小琳在宁波做灯具。"


def test_a_wrong_name_among_several(db, user):
    def names(person):
        return people.called(session, person)

    with db.begin() as session:
        # The right one was known as another name; the wrong one was the main name.
        person, _ = people.introduce(session, user, None, "小王", "同事", ("小汪", "老王"))
        _, change = people.introduce(session, user, None, "小汪", None, was="小王")
        assert names(person) == "小汪（同事，也叫老王）"
        changes.undo(session, user, change.id, UNDO)
        assert person.name == "小王" and people.find(session, user, "小汪") is person
        # Only one of the other names was wrong.
        person, _ = people.introduce(session, user, None, "阿青", "老婆", ("青青",))
        _, change = people.introduce(session, user, None, "清清", None, was="青青")
        assert names(person) == "阿青（老婆，也叫清清）"
        assert change.text == "改了名字：青青 → 阿青是老婆，也叫清清"
        changes.undo(session, user, change.id, UNDO)
        assert names(person) == "阿青（老婆，也叫青青）"


def test_other_names_are_kept_as_they_can_be_undone(db, user):
    names = ("Amy", "amy", "长" * 60)
    with db.begin() as session:
        person, change = people.introduce(session, user, None, "艾米", None, names)
        assert people.find(session, user, "AMY") is person
        assert len(change.before["added"]) == 2
        people.set_day(session, user, None, person, "生日", Yearly(6, 3))
        changes.undo(session, user, change.id, UNDO)
        assert people.find(session, user, "amy") is None


def test_two_with_the_same_relation_are_not_guessed(db, user):
    with db.begin() as session:
        people.introduce(session, user, None, "大宝", "女儿")
        people.introduce(session, user, None, "二宝", "女儿")
        assert people.find(session, user, "闺女") is None


def test_a_day_dropped_and_told_again_undoes_in_order(db, user):
    with db.begin() as session:
        mother = people.someone(session, user, "妈妈")

        def tell(month, day):
            return people.set_day(session, user, None, mother, "生日", Yearly(month, day))

        first = tell(6, 3)
        assert tell(6, 3) is None
        dropped = people.drop_day(session, user, None, mother, "生日")
        again = tell(6, 5)
        assert first.subject == dropped.subject == again.subject
    for change, left in ((dropped, None), (again, []), (dropped, [3])):
        with db.begin() as session:
            if left is None:
                with pytest.raises(NotDone):
                    changes.undo(session, user, change.id, UNDO)
            else:
                changes.undo(session, user, change.id, UNDO)
                assert [d.day for _, d, _ in people.coming(session, user, TODAY)] == left


def test_a_day_that_does_not_exist_is_refused(db, user):
    with db.begin() as session:
        person = people.someone(session, user, "妈妈")
        with pytest.raises(NotDone):
            people.set_day(session, user, None, person, "生日", Yearly(2, 30))
        people.set_day(session, user, None, person, "生日", Yearly(2, 30, lunar=True))


def test_the_days_of_the_user_are_nobody_elses(db, user):
    """There was a person called 对方本人, and on the day a notice about somebody's birthday."""
    asking = Asking(user, "Asia/Shanghai", clock.now())
    undo = []
    with db.begin() as session:
        for name in ("对方本人", "我", "用户自己"):
            wanted = tools.SavePerson(name=name, days=[tools.Day(month=3, day=5)])
            done = tools.save_person(session, asking, wanted).data["done"]
            assert done == [["记下：你的生日是3月5日"], ["已经记着，没有变化"]][name != "对方本人"]
        both = tools.SavePerson(
            name="阿凯", relation="本人", days=[tools.Day(what="我的生日", month=3, day=6)]
        )
        assert tools.save_person(session, asking, both).data["done"] == [
            "改了：你的生日，3月5日 → 3月6日"
        ]
        assert session.scalars(select(Person)).all() == []
        text = brief(session, user)
        assert "身边的人" not in text and "关于对方：\n- 生日3月6日（" in text
        [day] = people.agenda(session, user, date(2027, 3, 1), date(2027, 3, 9))
        assert (day.text, day.title, day.body) == ("对方的生日", "今天是你的生日", "生日快乐！")
        assert people.known(session, user, TODAY, set()) == ["我（用户自己）生日3月6日"]
        with pytest.raises(NotDone, match="update_notes"):
            tools.save_person(session, asking, tools.SavePerson(name="对方", relation="本人"))
        with pytest.raises(NotDone, match="没有记过你的结婚纪念日"):
            people.drop_day(session, user, None, None, "结婚纪念日")
        undo.append(people.drop_day(session, user, None, None, "生日").id)
        assert people.coming(session, user, TODAY) == []
        changes.undo(session, user, undo[0], UNDO)
        # Another user's own days are others.
        other = service.add_user(session, "小周").id
        assert people.coming(session, other, TODAY) == []
        people.set_day(session, other, None, None, "生日", Yearly(1, 2))
        assert [str(d.yearly) for _, d, _ in people.coming(session, user, TODAY)] == ["3月6日"]


# --- notes ---


@pytest.mark.parametrize(
    ("kept", "said", "twice"),
    [
        (("对花生过敏", "妈妈"), ("对花生过敏", None), False),
        (("对花生过敏", None), ("对花生过敏", "妈妈"), False),
        (("对花生过敏", "妈妈"), ("对花生过敏", "我老妈"), True),
        (("对花生过敏", "妈妈"), ("妈妈对花生过敏", None), True),
        (("妈妈对花生过敏", None), ("我妈对花生过敏", "妈妈"), True),
        (("老婆不吃香菜", "老婆"), ("不吃香菜", "阿青"), True),
        (("老婆的膝盖不好", None), ("膝盖不好", "媳妇"), True),
        (("不吃香菜", "老婆"), ("不吃香菜", "小李"), False),
        (("小李不吃香菜", None), ("不吃香菜", "小李"), True),
        (("爱喝酒", "老板"), ("爱喝酒", None), False),
        (("爱喝酒", "老板"), ("爱喝酒", "领导"), False),
        (("爱喝酒", "对方本人"), ("爱喝酒", None), True),
        (("哥德堡住过两年", None), ("德堡住过两年", "哥哥"), False),
    ],
)
def test_the_same_of_someone_else_is_another_note(db, user, kept, said, twice):
    with db.begin() as session:
        people.introduce(session, user, None, "妈妈")
        people.introduce(session, user, None, "哥哥")
        people.introduce(session, user, None, "阿青", "老婆")
        add(session, user, kept[0], about=kept[1])
        assert (add(session, user, said[0], about=said[1]) is None) is twice


def test_somebody_without_a_name_is_named_in_the_words(db, user):
    with db.begin() as session:
        people.introduce(session, user, None, "妈妈")
        old = session.get(Note, add(session, user, "爱喝酒", about="妈妈").before["id"])
        assert add(session, user, "周一要汇报", about="老板").text == "记下：老板：周一要汇报"
        assert add(session, user, "爸妈住在老家", about="爸妈").text == "记下：爸妈住在老家"
        boss = notes.current(session, user, TODAY)[1]
        assert add(session, user, "周二要汇报", replaces=boss).text.endswith("→ 老板：周二要汇报")
        # A friend on record is not every friend.
        people.introduce(session, user, None, "小高", "朋友")
        add(session, user, "对虾过敏", about="小高")
        assert add(session, user, "对虾过敏", about="朋友").text == "记下：朋友：对虾过敏"
        # What takes the place of a note is about the same person, unless it says otherwise.
        changed = add(session, user, "爱喝茶", replaces=old)
        new = session.get(Note, changed.before["id"])
        assert new.person_id == old.person_id
        assert (
            session.get(
                Note, add(session, user, "爱喝汤", about="老板", replaces=new).before["id"]
            ).person_id
            is None
        )


def test_what_is_owed_does_not_go_with_its_day(db, user):
    said, due = clock.now(), (clock.now() + timedelta(days=16)).date()
    much_later = said + timedelta(days=400)
    with db.begin() as session:
        lent = add(session, user, "借给老赵3500，说好1月10日还", until=due, stays=True)
        add(session, user, "去看牙", until=due)
        text = brief(session, user, much_later)
        assert "老赵" in text and "后来怎样不知道" in text and "看牙" not in text
        note = session.get(Note, lent.before["id"])
        # Put another way, it is owed all the same.
        less = add(session, user, "老赵还欠1500，说好1月10日还", until=due, replaces=note)
        assert "1500" in brief(session, user, much_later)
        assert add(session, user, "老赵还欠1500，说好1月10日还") is None
        ended = notes.end(session, user, None, session.get(Note, less.before["id"]))
        assert "老赵" not in brief(session, user, much_later)
        assert ended.text == "不再记着：老赵还欠1500，说好1月10日还"


def test_told_again_it_may_turn_out_to_stay(db, user):
    until = (clock.now() + timedelta(days=9)).date()
    with db.begin() as session:
        add(session, user, "周六学画画", until=until)
        again = add(session, user, "周六学画画", stays=True)
        assert again.text.startswith("还是这样：周六学画画（到")
        [note] = notes.current(session, user, until + timedelta(days=300))
        changes.undo(session, user, again.id, UNDO)
        assert not note.stays and not notes.current(session, user, until + timedelta(days=300))
        # The receipts of before know nothing of it.
        notes.undo_confirm(
            session, Change(before={"id": note.id, "doubted_at": None, "until": None})
        )
        assert not note.stays


def test_only_the_day_of_a_note_changes(db, user):
    until = (clock.now() + timedelta(days=9)).date()
    with db.begin() as session:
        note = session.get(Note, add(session, user, "学画画", until=until).before["id"])
        assert add(session, user, "学画画", until=until, replaces=note) is None
        later = until + timedelta(days=1)
        changed = add(session, user, "学画画", until=later, replaces=note)
        assert changed.text == f"改了：学画画，到{written(until)} → 到{written(later)}"
        note = session.get(Note, changed.before["id"])
        changed = add(session, user, "学画画", replaces=note)
        assert changed.text == f"改了：学画画，到{written(later)} → 没有期限"
        assert texts(session, user) == ["学画画"]


def test_what_was_long_over_when_it_was_told(db, user):
    """A day in the past is when it was, not until when it is worth knowing."""
    at = clock.now()
    with db.begin() as session:
        add(session, user, "2015年做过阑尾手术", until=date(2015, 6, 1), stays=True)
        add(session, user, "上周去了大理", until=(at - timedelta(days=5)).date())
        assert texts(session, user) == ["2015年做过阑尾手术", "上周去了大理"]
        # Told once more, it is the same.
        assert add(session, user, "2015年做过阑尾手术", until=date(2015, 6, 1), stays=True) is None
        text = brief(session, user, at + timedelta(days=400))
        assert "阑尾" in text and "已经过了" not in text and "大理" not in text


def test_a_changed_note_undoes_back_to_the_first(db, user):
    with db.begin() as session:
        one = add(session, user, "每月给父母3000")
        note = session.get(Note, one.before["id"])
        two = add(session, user, "每月给父母2000", replaces=note)
        assert two.text == "改了：每月给父母3000 → 每月给父母2000"
        assert texts(session, user) == ["每月给父母2000"]
    with db.begin() as session, pytest.raises(NotDone):
        changes.undo(session, user, one.id, UNDO)
    for change, left in ((two, ["每月给父母3000"]), (one, [])):
        with db.begin() as session:
            changes.undo(session, user, change.id, UNDO)
            assert texts(session, user) == left


def test_nothing_changes_without_a_receipt(db, user):
    with db.begin() as session:
        one = add(session, user, "晚上不喝咖啡")
        note = session.get(Note, one.before["id"])
        assert add(session, user, "晚上不喝咖啡。") is None
        notes.doubt(session, user, None, note)
        again = add(session, user, "晚上不喝咖啡", until=date(2027, 1, 31))
        assert note.doubted_at is None and note.until == date(2027, 1, 31)
        assert again.text == "还是这样：晚上不喝咖啡（到2027年1月31日）"
    with db.begin() as session:
        changes.undo(session, user, again.id, UNDO)
        note = session.get(Note, note.id)
        assert note.doubted_at is not None and note.until is None


def crowd(session, user, many=600):
    """So many everyday notes that not all fit."""
    at = clock.now() - timedelta(days=20)
    session.add_all(
        Note(user_id=user, text=f"在第{i}家小店买过一只蓝色的杯子", said_at=at) for i in range(many)
    )
    session.flush()


def test_what_matters_is_seen_among_many(db, user):
    def seen(question="", before=""):
        asking = Asking(user, "Asia/Shanghai", clock.now(), None, question, before)
        return notes.brief(session, asking)

    long_ago = clock.now() - timedelta(days=30)
    with db.begin() as session:
        for text in ("对花生过敏", "尤克里里会四个和弦", "常去城西的泳池"):
            add(session, user, text, said_at=long_ago)
        few = seen()
        assert "没有列出" not in few and seen("尤克里里怎么调音") == few
        crowd(session, user)
        assert "对花生过敏" in seen() and "尤克里里" not in seen()
        assert "尤克里里会四个和弦" in seen("尤克里里怎么调音")
        assert "尤克里里会四个和弦" in seen("那弦呢", "尤克里里怎么调音")
        assert "条没有列出" in seen() and len(seen()) < notes.BRIEF_CHARS * 1.1
        # Told once more it is among the newest, without a receipt, and as old as it was.
        assert "城西的泳池" not in seen()
        assert add(session, user, "常去城西的泳池") is None
        assert "城西的泳池" in seen()
        pool = session.scalars(select(Note).where(Note.text == "常去城西的泳池")).one()
        assert pool.said_at == long_ago


def test_so_much_that_matters_leaves_room_for_the_rest(db, user):
    with db.begin() as session:
        at = clock.now() - timedelta(days=9)
        rows = [Note(user_id=user, text=f"对第{i}种花粉过敏", said_at=at) for i in range(700)]
        session.add_all(rows)
        add(session, user, "养了一只乌龟", said_at=at - timedelta(days=1))
        add(session, user, "周末常去钓鱼")
        asking = Asking(user, "Asia/Shanghai", clock.now(), None, "乌龟吃什么")
        text = notes.brief(session, asking)
        assert "乌龟" in text and "钓鱼" in text


def test_an_illness_is_seen_before_debts_and_lent_books(db, user):
    with db.begin() as session:
        add(session, user, "爸爸有痛风", said_at=clock.now() - timedelta(days=300))
        at = clock.now() - timedelta(days=9)
        for text in ("把第{}本书借给了小周", "借给第{}个朋友三百块"):
            session.add_all(Note(user_id=user, text=text.format(i), said_at=at) for i in range(300))
        session.flush()
        text = notes.brief(session, Asking(user, "Asia/Shanghai", clock.now()))
        assert "痛风" in text and "三百块" in text


def test_what_was_confirmed_is_as_new(db, user):
    with db.begin() as session:
        add(session, user, "常去城西的泳池", said_at=clock.now() - timedelta(days=60))
        note = session.scalars(select(Note).where(Note.user_id == user)).one()
        note.doubted_at = clock.now()
        crowd(session, user)
        asking = Asking(user, "Asia/Shanghai", clock.now())
        assert "泳池" not in notes.brief(session, asking)
        notes.still(session, None, note)
        assert "泳池" in notes.brief(session, asking)


@pytest.mark.parametrize(
    "one, other, are",
    [
        ("喜欢吃辣", "喜欢看电影", False),
        ("最近在看房", "最近在学吉他", False),
        ("养了一只乌龟", "买过一只杯子", False),
        ("去过上海", "去过北京", False),
        ("改成晚上跑了，不晨跑了", "每天早上去晨跑", True),
        ("不喝咖啡了", "每天下午喝咖啡", True),
    ],
)
def test_a_common_word_makes_nothing_alike(one, other, are):
    assert finding.alike(one, other) is are


@pytest.mark.parametrize(
    "text, level",
    [
        ("对花生过敏", 2),
        ("医生不让跑步", 2),
        ("欠姐姐八千块", 1),
        ("把台灯借给了小周", 0),
        ("打哈欠会流眼泪", 0),
        ("那家店花了两千万，后来不在了", 0),
        ("表哥是医生", 0),
    ],
)
def test_how_bad_it_is_to_forget(text, level):
    assert finding.weight(text) == level


def test_a_new_note_brings_up_the_old_one_that_was_not_seen(db, user):
    def remember(text, **more):
        asking = Asking(user, "Asia/Shanghai", clock.now(), None, "记一下")
        wanted = tools.UpdateNotes.model_validate({"add": [{"text": text} | more]})
        return tools.update_notes(session, asking, wanted).data

    with db.begin() as session:
        people.introduce(session, user, None, "妈妈", None)
        add(session, user, "每天早上去晨跑", said_at=clock.now() - timedelta(days=40))
        add(session, user, "每天早上去晨跑", about="妈妈", said_at=clock.now() - timedelta(days=40))
        assert "older" not in remember("在学做木工")
        crowd(session, user)
        [older] = remember("改成晚上跑了，不晨跑了")["older"]
        assert "每天早上去晨跑" in older
        # As the notice says to: the new one stays, and the old one ends because of it.
        number = older.split()[0]
        remember("改成晚上跑了，不晨跑了", replaces=number)
        old = session.get(Note, int(number[1:]))
        assert old.ended_at and session.get(Note, old.replaced_by).text == "改成晚上跑了，不晨跑了"
        assert "older" not in remember("养了一只乌龟")


def test_what_is_made_or_ended_together_is_nothing_older(db, user):
    def update(**wanted):
        asking = Asking(user, "Asia/Shanghai", clock.now(), None, "记一下")
        return tools.update_notes(session, asking, tools.UpdateNotes.model_validate(wanted)).data

    with db.begin() as session:
        run = add(session, user, "每天早上去晨跑").before["id"]
        few = update(add=[{"text": "每天早上不去晨跑了"}])
        assert "older" not in few  # All of them were shown.
        crowd(session, user)
        both = [{"text": "在学尤克里里"}, {"text": "尤克里里每周三上课"}]
        assert "older" not in update(add=both)
        done = update(add=[{"text": "改成晚上跑了，不晨跑了"}], end=[f"n{run}"])
        assert not any(f"n{run} " in line for line in done.get("older", []))


@pytest.mark.parametrize(
    "said, text, again",
    [
        ("我花生过敏，这个沙茶酱能吃吗", "对花生过敏", True),
        ("城西那个泳池今天关门了", "常去城西的泳池", True),
        ("我家也养猫", "养猫", True),
        ("上海天气怎么样", "在上海", False),
        ("今天喝咖啡了", "不喝咖啡", False),
        ("我都说了不喝咖啡", "不喝咖啡", True),
        ("买点花生回来", "对花生过敏", False),
        ("最近每天晚上都喜欢看电影", "喜欢晚上去跑步", False),
        ("妈妈生日送什么", "妈妈对青霉素过敏", False),
    ],
)
def test_what_counts_as_spoken_of_once_more(said, text, again):
    assert finding.speaks_of(said, [text]) == ([0] if again else [])


def test_what_the_user_comes_back_to_is_as_new(db, user):
    at = clock.now()
    today, told = at.date(), at - timedelta(days=30)
    with db.begin() as session:
        rows = ("常去城西的泳池", "在学尤克里里", "住在南京鼓楼")
        refs = [f"n{add(session, user, t, said_at=told).before['id']}" for t in rows]
    seen = dict(zip(refs, rows, strict=True))
    passages = (
        Passage("u1", "城西的泳池今天关门，我也不住南京鼓楼了", today),
        Passage("a1", "那就练练尤克里里，你在学尤克里里", today),
    )
    unread = keeper._Unread(
        user, Material(today, passages), (0, 0), (5, 0), {"u1": (None, at)}, seen
    )
    with db.begin() as session:
        keeper.write(session, unread, Outcome(end=(Ending(note=refs[2], state="ended", ref="u1"),)))
        found = {n.text: n for n in session.scalars(select(Note).where(Note.user_id == user))}
        assert found["常去城西的泳池"].last_said_at == at
        assert found["常去城西的泳池"].said_at == told
        # Said by the assistant only, and no longer so.
        assert found["在学尤克里里"].last_said_at is None
        assert found["住在南京鼓楼"].ended_at and found["住在南京鼓楼"].last_said_at is None


def ending(session, change, which="id"):
    note = session.get(Note, change.before[which])
    return note.ended_as, note.replaced_by, note.end_quote


def test_why_a_note_ended_is_kept_when_it_is_known(db, user):
    with db.begin() as session:
        people.introduce(session, user, None, "阿青", "老婆")
        home = add(session, user, "住在东湖路")
        first = session.get(Note, home.before["id"])
        moved = add(session, user, "住在南山", quote="我搬到南山了", replaces=first)
        # Moved or put right: that is not known.
        assert ending(session, home) == (None, moved.before["id"], "我搬到南山了")
        changes.undo(session, user, moved.id, UNDO)
        assert ending(session, home) == (None, None, "")
        assert ending(session, moved) == ("undone", None, "")

        cold = add(session, user, "怕冷")
        hers = add(
            session, user, "怕冷", about="阿青", replaces=session.get(Note, cold.before["id"])
        )
        assert ending(session, cold)[:2] == (None, hers.before["id"])

        tea, green = add(session, user, "爱喝茶"), add(session, user, "爱喝绿茶")
        add(session, user, "爱喝绿茶", replaces=session.get(Note, tea.before["id"]))
        # Something else that is kept already is no reason either.
        assert ending(session, tea)[:2] == (None, green.before["id"])
        mine = add(session, user, "我爱喝绿茶", until=date(2027, 5, 1))
        assert mine.text.startswith("还是这样")

        struck = notes.end(
            session, user, None, session.get(Note, green.before["id"]), how="removed"
        )
        assert ending(session, green) == ("removed", None, "")
        changes.undo(session, user, struck.id, UNDO)
        assert ending(session, green) == (None, None, "")


def test_the_same_again_is_kept_once_and_ends_what_it_replaces(db, user):
    with db.begin() as session:
        one = session.get(Note, add(session, user, "在星海上班").before["id"])
        add(session, user, "在云帆上班")
        ended = add(session, user, "在云帆上班", replaces=one)
        assert ended.text == "不再记着：在星海上班"
        assert texts(session, user) == ["在云帆上班"]
        assert add(session, user, "每月还1.5万") and add(session, user, "每月还15万")


def test_what_is_no_longer_shown_can_be_told_again(db, user):
    long_ago = clock.now() - timedelta(days=200)
    with db.begin() as session:
        add(session, user, "学手语", said_at=long_ago, until=(long_ago + timedelta(days=9)).date())
        assert texts(session, user) == []
        assert add(session, user, "学手语").text == "记下：学手语"


def test_a_plan_past_its_day_is_asked_about_and_then_goes(db, user):
    said = clock.now()
    with db.begin() as session:
        add(session, user, "去复查膝盖", until=(said + timedelta(days=10)).date(), said_at=said)
        assert "已经过了" not in brief(session, user)
        assert "后来怎样不知道" in brief(session, user, said + timedelta(days=12))
        assert "复查" not in brief(session, user, said + timedelta(days=60))


def test_the_brief_holds_people_days_and_notes(db, user):
    with db.begin() as session:
        person, _ = people.introduce(session, user, None, "小禾", "老婆", ("禾禾",))
        people.set_day(session, user, None, person, "生日", Yearly(8, 15, lunar=True))
        add(session, user, "对海鲜过敏", about="老婆")
        add(session, user, "在找工作")
        text = brief(session, user)
    assert "- 小禾（老婆，也叫禾禾）：生日农历八月十五（下次2027年9月15日，" in text
    assert text.index("对海鲜过敏") < text.index("关于对方：") < text.index("在找工作")


def test_one_user_cannot_touch_the_notes_of_another(db, user):
    with db.begin() as session:
        other = service.add_user(session, "小周").id
        change = add(session, user, "在找工作")
        assert changes.undo(session, other, change.id, UNDO) is None
        with pytest.raises(NotDone):
            notes.by_ref(session, other, f"n{change.before['id']}")


# --- in the chat ---


def receipts(message):
    return [(r["text"], r["undone"], r["can_undo"]) for r in message["receipts"]]


async def test_what_the_user_asks_to_remember_shows_a_receipt(serve, db):
    fact = {"add": [{"text": "不吃香菜"}]}
    model = FakeModel(Says("", call("update_notes", fact)), Says("好。"), Says("嗯。"))
    async with serve(model, [domain()]) as device:
        done = (await device.ask("记住我不吃香菜"))[-1]["message"]
        assert receipts(done) == [("记下：不吃香菜", False, True)]
        assert done["steps"][0]["verb"] == "改记忆"
        await device.ask("晚饭吃什么")
        assert "不吃香菜" in model.asked[-1][-2]["content"]
        response = await device.http.post(f"/api/changes/{done['receipts'][0]['id']}/undo")
        assert response.status_code == 200 and response.json()["undone"]
        shown = (await device.chat())["messages"][1]
        assert receipts(shown) == [("记下：不吃香菜", True, False)]
        assert (await device.http.post("/api/changes/999999/undo")).status_code == 404
    with db.begin() as session:
        assert not texts(session, session.scalar(select(User.id)))


async def test_a_refused_change_leaves_nothing_behind(serve, db):
    wrong = {"add": [{"text": "不吃香菜"}], "end": ["n999"]}
    model = FakeModel(Says("", call("update_notes", wrong)), Says("没有做成。"))
    async with serve(model, [domain()]) as device:
        done = (await device.ask("记住我不吃香菜，忘掉那条"))[-1]["message"]
        assert done["receipts"] == [] and not done["steps"][0]["ok"]
    with db.begin() as session:
        assert session.scalar(select(Note.id)) is None


async def test_a_refusal_after_something_was_stored_does_not_do_it_again(serve, db):
    fact = {"add": [{"text": "不吃香菜"}]}
    refused = ModelError("HTTP 400", again=False)
    model = FakeModel(Says("", call("update_notes", fact)), refused, Says("记好了。"))
    async with serve(model, [domain()]) as device:
        asked = await device.say("记住我不吃香菜")
        assert (await device.events(asked))[-1]["kind"] == "failed"
        shown = (await device.chat())["messages"][0]
        assert receipts(shown) == [("记下：不吃香菜", False, True)]
        await device.http.post(f"/api/turns/{asked['turn']['id']}/retry")
        done = (await device.events(asked, after=2))[-1]
        assert done["kind"] == "done" and done["message"]["text"] == "记好了。"
        # The second time it was told what is done, and could do nothing more.
        assert "记下：不吃香菜" in model.asked[-1][-2]["content"] and not model.may_call[-1]
    with db.begin() as session:
        assert len(session.scalars(select(Note)).all()) == 1


async def test_notes_from_reading_a_turn_are_not_what_it_did(serve, db):
    refused = ModelError("HTTP 400", again=False)
    model = FakeModel(refused, Says("可以。"))
    async with serve(model, [domain()]) as device:
        asked = await device.say("我不吃香菜，晚饭吃什么")
        await device.events(asked)
        with db.begin() as session:
            user, turn = session.execute(select(Turn.user_id, Turn.id)).one()
            lock_user(session, user)
            notes.add(session, user, turn, "不吃香菜", said_at=clock.now())
        await device.http.post(f"/api/turns/{asked['turn']['id']}/retry")
        assert (await device.events(asked, after=2))[-1]["message"]["text"] == "可以。"
        assert model.may_call[-1]


# --- what they would like to do some day ---


def test_an_idea_is_forgotten_unless_it_comes_up_again(db, user):
    def there(days):
        return [n.text for n in notes.current(session, user, today + timedelta(days=days))]

    at, zone = clock.now(), ZoneInfo("Asia/Shanghai")
    today = at.astimezone(zone).date()
    with db.begin() as session:
        change = add(session, user, "想哪天去试试老码头火锅", idea=True)
        assert change.text == "记下：想哪天去试试老码头火锅（90 天里没再提起，就不再记着）"
        note = session.get(Note, change.before["id"])
        assert "随口说的，没定" in notes.line(note, zone, today)
        assert there(90) and not there(91)
        # It is not who they are, or what they are busy with.
        assert notes.holding(session, user, today) == []
        notes.came_up(note, at + timedelta(days=60))
        assert there(150) and not there(151)
        assert add(session, user, "想哪天去试试老码头火锅", idea=True) is None and note.idea


def test_an_idea_that_is_settled_is_none_any_more(db, user):
    day = clock.now().date() + timedelta(days=9)
    with db.begin() as session:
        note = session.get(Note, add(session, user, "想学陶艺", idea=True).before["id"])
        # At the user's word, or as something they have decided on.
        change = add(session, user, "想学陶艺")
        assert change.kind == "memory.note_confirmed" and not note.idea
        # What is settled is no mere idea because they speak of it lightly.
        assert add(session, user, "想学陶艺", idea=True) is None and not note.idea
        notes.undo_confirm(session, change)
        assert note.idea
        # Nor when it is said in other words.
        search = session.get(Note, add(session, user, "在考虑换工作").before["id"])
        new = add(session, user, "想试试换个工作", idea=True, replaces=search)
        assert not session.get(Note, new.before["id"]).idea
        more = add(session, user, "想学陶艺和版画", replaces=note)
        more = session.get(Note, more.before["id"])
        assert more.idea
        told = add(session, user, "去学陶艺", replaces=more, until=day)
        assert not session.get(Note, told.before["id"]).idea


def test_what_they_have_noted_themselves_is_no_idea(db, user):
    with db.begin() as session:
        note = session.get(Note, add(session, user, "想学陶艺", idea=True).before["id"])
        asking = Asking(user, "Asia/Shanghai", clock.now(), None, "记一下，我报了陶艺班")
        fact = {"text": "报了陶艺班", "replaces": f"n{note.id}"}
        tools.update_notes(session, asking, tools.UpdateNotes.model_validate({"add": [fact]}))
        assert not session.get(Note, note.replaced_by).idea


def test_an_idea_they_want_back_is_there_again(db, user):
    at = clock.now()
    with db.begin() as session:
        old = add(session, user, "想去泡温泉", said_at=at - timedelta(days=95), idea=True)
        note = session.get(Note, old.before["id"])
        change = add(session, user, "去泡温泉", replaces=note, until=at.date() + timedelta(days=9))
        assert note not in notes.current(session, user, at.date())
        notes.undo_add(session, change)
        assert note in notes.current(session, user, at.date())


async def test_what_is_said_in_passing_is_kept_as_an_idea(serve, db, quickly):
    model = FakeModel(Says("好呀。"), Says("冬天去正好。"))
    said = {"ref": "u1", "quote": "哪天想去看极光"}
    model.finds["read notes"] = [
        {"end": [], "add": [{"text": "想去看极光", "until": "2027-02-28"} | said], "people": []}
    ]
    model.finds["check new notes"] = [fine("idea")]
    async with serve(model, [quickly]) as device:
        await device.ask("哪天想去看极光")
        await until(lambda: reading(db))
        with db.begin() as session:
            [note] = session.scalars(select(Note)).all()
            assert note.text == "想去看极光" and note.idea
            assert note.until is None and not note.stays
            note.said_at = heard = note.said_at - timedelta(days=80)
            number = note.id
        # In words of its own, which only the model can tell.
        model.finds["read notes"] = [
            {"still": [{"note": f"n{number}", "ref": "u2", "quote": "还没看成呢"}]}
        ]
        await device.ask("那个绿光还没看成呢")
        [_, read] = await until(
            lambda: (found := [m for p, m in model.judged if p == "read notes"])[1:] and found
        )
        assert read["notes"][0]["idea"] is True

        def later():
            with db.begin() as session:
                return session.scalars(select(Note.last_said_at)).one()

        assert await until(later) > heard + timedelta(days=79)


# --- in the background ---

NOTHING = {"end": [], "add": [], "people": []}


def fine(*uses):
    """The second look agrees with everything."""
    details = [{"text": "x", "from": "user", "ref": "u1"}]
    return {
        "notes": [
            {"id": n, "details": details, "fits": True, "use": use}
            for n, use in enumerate(uses or ["lasting"] * 9, 1)
        ]
    }


@pytest.fixture
def quickly(monkeypatch):
    monkeypatch.setattr(keeper, "QUIET", timedelta(0))
    chores = keeper.chores

    def often(kit):
        return [replace(chore, every=0.05) for chore in chores(kit)]

    return replace(domain(), chores=often)


async def until(true, seconds=5):
    async with asyncio.timeout(seconds):
        while not (found := true()):
            await asyncio.sleep(0.03)
    return found


def reading(db):
    with db.begin() as session:
        row = session.scalar(select(Reading))
        return (row.exchange, row.failures) if row else None


async def test_the_chat_is_read_afterwards(serve, db, quickly):
    model = FakeModel(Says("恭喜！"), Says("好。"))
    model.finds["read notes"] = [
        {
            "end": [],
            "add": [
                {"text": "在星海上班", "ref": "u1", "quote": "我入职星海了"},
                {"text": "月薪两万", "ref": "u1", "quote": "月薪两万"},  # never said
            ],
            "people": [
                {
                    "name": "小禾",
                    "relation": "老婆",
                    "days": [{"what": "生日", "month": 1, "day": 1}],
                    "ref": "u1",
                    "quote": "我老婆小禾1月1日生日",
                }
            ],
        },
        NOTHING,
    ]
    model.finds["check new notes"] = [fine()]
    async with serve(model, [quickly]) as device:
        await device.ask("我入职星海了，我老婆小禾1月1日生日")
        await until(lambda: reading(db))
        message = (await device.chat())["messages"][1]
        assert [text for text, *_ in receipts(message)] == [
            "记下：小禾是老婆",
            "记下：小禾的生日是1月1日",
            "记下：在星海上班",
        ]
        await device.ask("好的")
        await until(lambda: len([p for p, _ in model.judged if p == "read notes"]) == 2)
        second = [material for purpose, material in model.judged if purpose == "read notes"][1]
        assert [p["text"] for p in second["passages"]] == ["好的", "好。"]
        assert [p["text"] for p in second["before"]][0].startswith("我入职星海了")
        assert [n["text"] for n in second["notes"]] == ["在星海上班"]
        assert second["people"] == ["小禾（老婆）生日1月1日"]


async def test_days_nobody_should_bring_up_any_more(serve, db, quickly):
    model = FakeModel(Says("节哀。"))
    async with serve(model, [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            lock_user(session, user)
            grandma = people.someone(session, user, "外婆")
            people.set_day(session, user, None, grandma, "生日", Yearly(11, 2))
        over = {"ref": "u1", "quote": "外婆走了"}
        model.finds["read notes"] = [
            {
                "over": [
                    {"name": "外婆", "what": "生日", **over},
                    {"name": "外婆", "what": "结婚纪念日", **over},  # There is none.
                    {"name": "妈妈", "what": "生日", **over},
                ]
            },
            NOTHING,
        ]
        await device.ask("外婆走了")
        await until(lambda: reading(db))
        receipt = (await device.chat())["messages"][1]["receipts"][0]
        assert receipt["text"] == "以后不再提起：外婆的生日（11月2日）" and receipt["can_undo"]
        with db.begin() as session:
            assert not people.agenda(session, user, date(2026, 1, 1), date(2027, 1, 1))


async def test_what_no_longer_holds_is_put_aside(serve, db, quickly):
    model = FakeModel(Says("恭喜！"))
    async with serve(model, [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            lock_user(session, user)
            old = [
                add(session, user, t).before["id"] for t in ("在找工作", "每月存3000", "会弹吉他")
            ]
        model.finds["read notes"] = [
            {
                "end": [
                    {"note": f"n{old[0]}", "state": "ended", "ref": "u1", "quote": "签了offer"},
                    {"note": f"n{old[1]}", "state": "doubtful", "ref": "u1", "quote": "签了offer"},
                    {"note": f"n{old[2]}", "state": "ended", "ref": "u1", "quote": "签了offer"},
                ]
            },
            NOTHING,
        ]
        shows = [{"id": 1, "shows": True}, {"id": 2, "shows": True}, {"id": 3, "shows": False}]
        model.finds["check ended notes"] = [{"claims": shows}]
        await device.ask("我签了 offer 了")
        await until(lambda: reading(db))
        message = (await device.chat())["messages"][1]
        assert [text for text, *_ in receipts(message)] == [
            "不再记着：在找工作",
            "可能已经变了：每月存3000",
        ]
        with db.begin() as session:
            assert texts(session, user) == ["每月存3000", "会弹吉他"]


async def test_the_words_a_note_comes_from_do_not_end_it(serve, db, quickly):
    class Ends(FakeModel):
        """Every note it is shown, by the last words of the user."""

        def judge(self, purpose, material):
            if purpose == "read notes":
                last = [p for p in material["passages"] if p["who"] == "用户"][-1]
                end = {"state": "ended", "ref": last["ref"], "quote": last["text"]}
                self.finds[purpose] = [
                    {"end": [{"note": n["id"]} | end for n in material["notes"]]}
                ]
            if purpose == "check ended notes":
                shows = [{"id": claim["id"], "shows": True} for claim in material["claims"]]
                self.finds[purpose] = [{"claims": shows}]
            return super().judge(purpose, material)

    wish = "换工作的事不想被追问"
    model = Ends(
        Says("", call("update_notes", {"add": [{"text": wish}]})),
        Says("好，不问了。"),
        Says("恭喜！"),
    )
    async with serve(model, [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
        await device.ask("换工作的事别老问我")
        first = await until(lambda: reading(db))
        with db.begin() as session:
            assert texts(session, user) == [wish]
        await device.ask("我换好工作了，随便问")
        await until(lambda: reading(db) != first)
        with db.begin() as session:
            assert texts(session, user) == []


async def test_nor_does_another_note_from_the_same_words(db, user):
    """Not in its place, but beside it. What is said later takes its place."""
    said = datetime(2027, 3, 14, 1, 30, tzinfo=UTC)
    for later, left in ((0, ["别追问换工作", "在换工作"]), (1, ["在换工作"])):
        with db.begin() as session:
            session.execute(delete(Note))
            session.execute(delete(Reading))
            lock_user(session, user)
            change = notes.add(session, user, None, "别追问换工作", said_at=said)
            ref = f"n{change.before['id']}"
        sources = {"u1": (None, said + timedelta(days=later))}
        unread = keeper._Unread(
            user, Material(TODAY, ()), (0, 0), (5, 0), sources, {ref: "别追问换工作"}
        )
        found = Outcome(
            add=(NewNote(text="在换工作", ref="u1", replaces=ref),),
            end=(Ending(note=ref, state="ended", ref="u1"),),
        )
        with db.begin() as session:
            keeper.write(session, unread, found)
            assert texts(session, user) == left


@pytest.mark.parametrize(
    ("lasts", "add", "now", "goes"),
    [
        # Carried out, and nothing says what came of it: the old plan is all there is.
        (True, False, None, False),
        (True, True, None, True),
        # Another note says it already. It has to be there, and not to go as well.
        (True, False, "n2", True),
        (True, False, "n9", False),
        (True, False, "n1", False),
        # One trip leaves nothing.
        (False, False, None, True),
        (None, False, None, True),
    ],
)
async def test_a_plan_carried_out_goes_only_for_what_came_of_it(lasts, add, now, goes):
    today, said = date(2026, 12, 23), "河西那边的邻居挺好"
    kept = (Kept("n1", "定下九月搬去河西", today), Kept("n2", "住在河西", today))
    end = {"note": "n1", "state": "ended", "ref": "u1", "quote": said, "now": now}
    new = {"text": "搬去了河西", "ref": "u1", "quote": said, "replaces": "n1"}
    model = FakeModel()
    model.finds["read notes"] = [{"end": [end], "add": [new] if add else []}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True, "lasts": lasts}]}]
    model.finds["check new notes"] = [fine()]
    outcome = await read(model, Material(today, (Passage("u1", said, today),), kept))
    assert [e.note for e in outcome.end] == (["n1"] if goes else [])


async def test_nor_does_it_go_when_the_new_one_was_cut_down():
    today, said = date(2026, 12, 23), "他在河西那边认识了不少人"
    new = {"text": "住在河西，认识了不少人", "ref": "u1", "quote": said, "replaces": "n1"}
    model = FakeModel()
    model.finds["read notes"] = [{"add": [new]}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True, "lasts": True}]}]
    found = fine()
    nowhere = [{"text": "住在河西", "from": "none", "ref": None}]
    found["notes"][0] |= {"details": nowhere, "fixed": "认识了不少人"}
    model.finds["check new notes"] = [found]
    kept = (Kept("n1", "定下九月搬去河西", today),)
    outcome = await read(model, Material(today, (Passage("u1", said, today),), kept))
    assert [n.text for n in outcome.add] == ["认识了不少人"] and not outcome.end


@pytest.mark.parametrize(
    ("new", "listed", "checked", "left"),
    [
        # The new one was refused: the old one is only in doubt.
        ("住在苏州", False, {"fits": False}, ["住在南京？", "养猫"]),
        ("住在苏州", False, {}, ["养猫", "住在苏州"]),
        # That it is over the model said by itself.
        ("住在苏州", True, {"fits": False}, ["养猫"]),
        # What takes its place is there already, or is the same.
        ("养猫", False, {"fits": False}, ["养猫"]),
        ("住在南京。", False, {"fits": False}, ["住在南京", "养猫"]),
    ],
)
async def test_nothing_goes_for_something_that_does_not_come(db, user, new, listed, checked, left):
    with db.begin() as session:
        refs = [f"n{add(session, user, t).before['id']}" for t in ("住在南京", "养猫")]
        today = clock.now().date()
        kept = tuple(Kept(ref, t, today) for ref, t in zip(refs, ("住在南京", "养猫"), strict=True))
    said = "我搬家了"
    model = FakeModel()
    end = {"note": refs[0], "state": "ended", "ref": "u1", "quote": said}
    note = {"text": new, "ref": "u1", "quote": said, "replaces": refs[0]}
    model.finds["read notes"] = [{"end": [end] if listed else [], "add": [note]}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True}]}]
    found = fine()
    found["notes"][0] |= checked
    model.finds["check new notes"] = [found]
    material = Material(today, (Passage("u1", said, today),), kept)
    outcome = await read(model, material)
    seen = dict(zip(refs, ("住在南京", "养猫"), strict=True))
    sources = {"u1": (None, clock.now() + timedelta(minutes=1))}
    unread = keeper._Unread(user, material, (0, 0), (5, 0), sources, seen)
    with db.begin() as session:
        keeper.write(session, unread, outcome)
        rows = notes.current(session, user, today)
        assert [n.text + ("？" if n.doubted_at else "") for n in rows] == left


@pytest.mark.parametrize("sure", [True, False])
async def test_it_was_about_someone_else(db, user, sure):
    with db.begin() as session:
        people.introduce(session, user, None, "妈妈")
        ref = f"n{add(session, user, '对花生过敏').before['id']}"
    today, said = clock.now().date(), "不是我，是我妈对花生过敏"
    model = FakeModel()
    note = {"text": "对花生过敏", "about": "妈妈", "ref": "u1", "quote": said, "replaces": ref}
    model.finds["read notes"] = [{"add": [note]}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True}]}]
    found = fine()
    found["notes"][0]["fits"] = sure
    model.finds["check new notes"] = [found]
    kept = (Kept(ref, "对花生过敏", today),)
    material = Material(today, (Passage("u1", said, today),), kept)
    outcome = await read(model, material)
    sources = {"u1": (None, clock.now() + timedelta(minutes=1))}
    unread = keeper._Unread(user, material, (0, 0), (5, 0), sources, {ref: "对花生过敏"})
    with db.begin() as session:
        keeper.write(session, unread, outcome)
        [note] = notes.current(session, user, today)
        assert bool(note.person_id) is sure and bool(note.doubted_at) is not sure
        if sure:
            done = session.scalars(select(Change).order_by(Change.id.desc())).first()
            assert done.text == "改了：对花生过敏，说的不是你，是妈妈"


@pytest.mark.parametrize(
    ("quote", "claim", "told", "mark"),
    [
        ("左撇子的不是我，是我弟", {"shows": True}, False, "［用户刚说这条不对了］"),
        # Its place is to be taken, which is the same.
        (None, {"shows": True}, False, "［用户刚说这条不对了］"),
        # Not shown by what was said, it still holds.
        ("左撇子的不是我，是我弟", {"shows": False}, False, ""),
        # Only a part of it is wrong.
        (
            "左撇子的不是我，是我弟",
            {"shows": True, "left": "爱打球"},
            False,
            "［用户刚说这条不对了，只有“爱打球”还成立］",
        ),
        # Noted in this very talk: the keeper lets no word of it end the note.
        ("左撇子的不是我，是我弟", {"shows": True}, True, ""),
    ],
)
async def test_what_is_new_is_not_held_against_what_was_wrong(quote, claim, told, mark):
    today, said = clock.now().date(), "左撇子的不是我，是我弟"
    words = {"ref": "u1", "quote": said}
    model = FakeModel()
    add = {"text": "左撇子", "about": "弟弟", "replaces": "n1"} | words
    end = [{"note": "n1", "state": "ended", "ref": "u1", "quote": quote}] if quote else []
    model.finds["read notes"] = [{"add": [add], "end": end}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1} | claim]}]
    model.finds["check new notes"] = [fine()]
    kept = (Kept("n1", "左撇子，爱打球", today, told=told), Kept("n2", "养猫", today))
    await read(model, Material(today, (Passage("u1", said, today),), kept))
    [asked] = [m for purpose, m in model.judged if purpose == "check new notes"]
    assert [line.split("：")[1] for line in asked["record"]] == [f"左撇子，爱打球{mark}", "养猫"]


@pytest.mark.parametrize(
    ("text", "left", "stays"),
    [
        ("周一练字，周五下棋", "周五下棋", "周五下棋"),
        ("猫毛过敏；牛奶喝了会拉肚子。不吃香菜", "猫毛过敏，不吃香菜", "猫毛过敏，不吃香菜"),
        # Not whole parts of it: one word less can turn it round.
        ("不能吃海鲜，花生也不行", "能吃海鲜", None),
        ("对虾、蟹过敏", "对蟹过敏", None),
        ("周一练字，周五下棋", "周五下象棋", None),
        ("周一练字，周五下棋", "周一练字，周五下棋", None),
        # What is left leans on what goes.
        ("除了周末，每天跑步", "每天跑步", None),
        ("要是升职，就换车", "就换车", None),
        ("妈妈膝盖不好，爱吃甜的", "爱吃甜的", None),
        ("朵朵学画画，每周六上课", "每周六上课", None),
        ("豆豆爱游泳，爱吃甜的", "爱吃甜的", None),  # That is 朵朵 as well.
        ("小王不吃辣，对花生过敏", "对花生过敏", None),
        ("室友怕冷，对猫毛过敏", "对猫毛过敏", None),
        ("海鲜过敏，花生也是", "花生也是", None),
        ("在星海上班，但想换工作", "但想换工作", None),
        ("房贷每月还6,200，在学车", "房贷每月还6,200", "房贷每月还6,200"),
        ("老唐管采购，小顾管报关", "小顾管报关", "小顾管报关"),
        ("朵朵学画画，朵朵周日游泳", "朵朵周日游泳", "朵朵周日游泳"),
    ],
)
def test_what_is_left_of_a_note(text, left, stays):
    material = Material(TODAY, (), people=("朵朵（女儿，也叫豆豆）生日3月8日",))
    assert _rest(Kept("n1", text, TODAY), left, material) == stays
    # Of someone it is about there is no doubt who is meant.
    if stays is None and "膝盖" in text:
        assert _rest(Kept("n1", "膝盖不好，爱吃甜的", TODAY, "妈妈"), left, material) == left


@pytest.mark.parametrize(
    ("add", "left", "want", "receipts"),
    [
        (
            [],
            "女儿学芭蕾",
            {"女儿学芭蕾": "家里"},
            ["改了：女儿学芭蕾，儿子学击剑 → 女儿学芭蕾"],
        ),
        # What takes the place of the part that is over is a note of its own.
        (
            ["儿子学打鼓"],
            "女儿学芭蕾",
            {"女儿学芭蕾": "家里", "儿子学打鼓": "说"},
            ["改了：女儿学芭蕾，儿子学击剑 → 女儿学芭蕾", "记下：儿子学打鼓"],
        ),
        # The new one says all of it.
        (
            ["女儿学芭蕾，儿子学打鼓"],
            "女儿学芭蕾",
            {"女儿学芭蕾，儿子学打鼓": "说"},
            ["改了：女儿学芭蕾，儿子学击剑 → 女儿学芭蕾，儿子学打鼓"],
        ),
        (
            [],
            "儿子学剑",
            {"女儿学芭蕾，儿子学击剑": "家里"},
            ["可能已经变了：女儿学芭蕾，儿子学击剑"],
        ),
    ],
)
async def test_only_a_part_is_over(db, user, add, left, want, receipts):
    old, said = "女儿学芭蕾，儿子学击剑", "儿子不学击剑了，改学打鼓"
    today = clock.now().date()
    with db.begin() as session:
        lock_user(session, user)
        made = notes.add(session, user, None, old, said_at=clock.now(), quote="家里")
        ref = f"n{made.before['id']}"
    model = FakeModel()
    end = {"note": ref, "state": "ended", "ref": "u1", "quote": said}
    new = [{"text": text, "ref": "u1", "quote": said, "replaces": ref} for text in add]
    model.finds["read notes"] = [{"end": [end], "add": new}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True, "left": left}]}]
    model.finds["check new notes"] = [fine()]
    material = Material(today, (Passage("u1", said, today),), (Kept(ref, old, today),))
    outcome = await read(model, material)
    [claim] = next(asked for purpose, asked in model.judged if purpose == "check ended notes")[
        "claims"
    ]
    assert claim.get("new") == (add[0] if add else None)
    sources = {"u1": (None, clock.now() + timedelta(minutes=1))}
    unread = keeper._Unread(user, material, (0, 0), (5, 0), sources, {ref: old})
    with db.begin() as session:
        keeper.write(session, unread, outcome)
        rows = notes.current(session, user, today)
        assert {n.text: "家里" if n.quote == "家里" else "说" for n in rows} == want
        assert len({notes.root(n) for n in rows}) == len(rows)
        written = session.scalars(select(Change).order_by(Change.id)).all()[1:]
        assert [change.text for change in written] == receipts
        for change in reversed(written):
            changes.undo(session, user, change.id, UNDO)
        [note] = notes.current(session, user, today)
        assert note.text == old and note.doubted_at is None


@pytest.mark.parametrize(
    ("odd", "left"),
    [(["周五下棋"], "周五下棋"), (False, None), ("null", None), ("无", None), ({"text": ""}, None)],
)
@pytest.mark.parametrize("still", [None, "n5", ["n5"], [{"note": "n1", "quote": None}, 3]])
async def test_an_odd_answer_does_not_lose_the_rest(odd, left, still):
    said = "字我不练了"
    end = {"note": "n1", "state": "ended", "ref": "u1", "quote": said}
    model = FakeModel()
    model.finds["read notes"] = [{"end": [end], "still": still}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True, "left": odd}]}]
    kept = (Kept("n1", "周一练字，周五下棋", TODAY, doubted=True),)
    outcome = await read(model, Material(TODAY, (Passage("u1", said, TODAY),), kept))
    [ending] = outcome.end
    assert (ending.state, ending.left, outcome.still) == ("ended", left, ())


async def test_what_the_check_cuts_from_the_new_one_is_not_lost_with_the_old_one():
    said = "周一改画画了"
    new = {"text": "周一画画，周五下棋", "ref": "u1", "quote": said, "replaces": "n1"}
    model = FakeModel()
    model.finds["read notes"] = [{"add": [new]}]
    model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": True, "left": None}]}]
    found = fine()
    found["notes"][0] |= {"fits": False, "fixed": "周一画画"}
    model.finds["check new notes"] = [found]
    kept = (Kept("n1", "周一练字，周五下棋", TODAY),)
    outcome = await read(model, Material(TODAY, (Passage("u1", said, TODAY),), kept))
    assert [(e.note, e.state) for e in outcome.end] == [("n1", "doubtful")]
    assert [n.text for n in outcome.add] == ["周一画画"]


@pytest.mark.parametrize(
    ("what", "kept"),
    [
        ("农历生日", "生日农历三月初五"),
        ("我的生日", "生日3月5日"),
        ("儿子的生日", "儿子的生日3月5日"),
    ],
)
async def test_what_a_birthday_is_called(what, kept):
    model = FakeModel()
    day = {"what": what, "month": 3, "day": 5}
    found = {"name": "阿青", "days": [day], "ref": "u1", "quote": "三月初五"}
    model.finds["read notes"] = [{"people": [found]}]
    model.finds["check new notes"] = [fine()]
    outcome = await read(model, Material(TODAY, (Passage("u1", "三月初五", TODAY),)))
    [day] = outcome.people[0].days
    assert f"{day.what}{day.yearly}" == kept


def test_a_part_keeps_whom_it_is_about_and_its_day_if_it_names_it(db, user):
    until = (clock.now() + timedelta(days=9)).date()
    with db.begin() as session:
        people.introduce(session, user, None, "妈妈")
        text = f"每天吃中药，{until.month}月{until.day}日体检"
        made = add(session, user, text, about="妈妈", until=until)
        note = session.get(Note, made.before["id"])
        day = session.get(Note, notes.cut(session, user, None, note, text[6:]).before["id"])
        assert (day.until, day.person_id) == (until, note.person_id)
        other = session.get(Note, add(session, user, text, about="妈妈", until=until).before["id"])
        # 1月 is in 11月 as well.
        lessons = add(session, user, "2027年1月9日换药，2026年11月起学琴", until=date(2027, 1, 9))
        lessons = session.get(Note, lessons.before["id"])
        lessons = notes.cut(session, user, None, lessons, "2026年11月起学琴")
        assert session.get(Note, lessons.before["id"]).until is None
        every = session.get(Note, notes.cut(session, user, None, other, "每天吃中药").before["id"])
        assert (every.until, every.person_id) == (None, note.person_id)


async def test_nor_for_something_the_user_took_back(db, user):
    with db.begin() as session:
        ref = f"n{add(session, user, '住在南京').before['id']}"
    today = clock.now().date()
    material = Material(today, (), taken_back=("记下：住在苏州",))
    sources = {"u1": (None, clock.now() + timedelta(minutes=1))}
    unread = keeper._Unread(user, material, (0, 0), (5, 0), sources, {ref: "住在南京"})
    found = Outcome(
        add=(NewNote(text="住在苏州", ref="u1", replaces=ref),),
        end=(Ending(note=ref, state="ended", ref="u1", implied=True),),
    )
    with db.begin() as session:
        keeper.write(session, unread, found)
        [note] = notes.current(session, user, today)
        assert note.text == "住在南京" and note.doubted_at


async def test_a_note_changed_meanwhile_is_left_alone(db, user):
    with db.begin() as session:
        lock_user(session, user)
        change = add(session, user, "每月存3000")
        ref = f"n{change.before['id']}"
    unread = keeper._Unread(user, Material(TODAY, ()), (0, 0), (5, 0), {}, {ref: "每月存2000"})
    with db.begin() as session:
        keeper.write(session, unread, Outcome(end=(Ending(note=ref, state="ended"),)))
        assert texts(session, user) == ["每月存3000"]
    with db.begin() as session:  # And read once only.
        keeper.write(session, unread, Outcome(end=(Ending(note=ref, state="ended"),)))
        assert session.get(Reading, user).exchange == 5


async def test_what_the_user_says_is_still_so_is_not_in_doubt(serve, db, quickly):
    model = FakeModel(Says("那挺好。"))
    async with serve(model, [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            lock_user(session, user)
            texts_ = ("在星海上班", "住在苏州", "养猫", "在学车")
            ids = [add(session, user, text).before["id"] for text in texts_]
            for id in (ids[0], ids[1], ids[3]):
                notes.doubt(session, user, None, session.get(Note, id))
        said = {"ref": "u1", "quote": "还在星海呢"}
        still = [{"note": f"n{id}"} | said for id in ids[:3]]
        still.append({"note": f"n{ids[3]}", "ref": "u1", "quote": "还在学车"})  # Not their words.
        end = {"note": f"n{ids[1]}", "state": "ended"} | said
        model.finds["read notes"] = [{"still": still, "end": [end]}, NOTHING]
        model.finds["check ended notes"] = [{"claims": [{"id": 1, "shows": False}]}]
        await device.ask("我还在星海呢")
        await until(lambda: reading(db))
        shown = {n["text"]: n.get("doubted") for n in model.judged[0][1]["notes"]}
        assert shown == {"在星海上班": True, "住在苏州": True, "养猫": None, "在学车": True}
        with db.begin() as session:
            rows = notes.current(session, user, TODAY)
            assert [bool(n.doubted_at) for n in rows] == [False, True, False, True]
        message = (await device.chat())["messages"][1]
        [(text, *_)] = receipts(message)
        assert text == "还是这样：在星海上班"


async def test_what_is_told_with_a_day_may_matter_after_it(serve, db, quickly):
    day = (clock.now() + timedelta(days=16)).date()
    told = [
        {"text": "借给老赵3500，说好还", "until": day.isoformat()},
        {"text": "去看牙", "until": day.isoformat()},
        {"text": "不吃香菜"},
    ]
    model = FakeModel(Says("", call("update_notes", {"add": told})), Says("记下了。"), Says("嗯。"))
    model.finds["read notes"] = [NOTHING, NOTHING]
    model.finds["check new notes"] = [fine("lasting", "event")]
    async with serve(model, [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            lock_user(session, user)
            add(session, user, "交报告", until=day)  # Told before.
        await device.ask("记一下，老赵借了我3500，还有看牙，我不吃香菜")
        first = await until(lambda: reading(db))
        asked = [n["text"] for n in model.judged[1][1]["notes"]]
        assert asked == ["借给老赵3500，说好还", "去看牙"]
        with db.begin() as session:
            rows = notes.current(session, user, day + timedelta(days=400))
            assert [note.text for note in rows] == ["借给老赵3500，说好还", "不吃香菜"]
        # Asked once.
        await device.ask("好的")
        await until(lambda: reading(db) != first)
        assert [purpose for purpose, _ in model.judged].count("check new notes") == 1


async def test_the_birthday_of_the_user_is_kept_from_the_chat(serve, db, quickly):
    model = FakeModel(Says("生日快乐！"), Says("好，以后不提了。"))
    days = [{"month": 3, "day": 5}, {"what": "结婚纪念日", "month": 5, "day": 2}]
    said = {"ref": "u1", "quote": "3月5号我生日"}
    model.finds["read notes"] = [
        {"people": [{"name": "我", "relation": "本人", "days": days} | said]},
        {"over": [{"name": "我", "what": "生日", "ref": "u2", "quote": "别提我生日"}]},
    ]
    model.finds["check new notes"] = [fine()]
    async with serve(model, [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
        await device.ask("3月5号我生日")
        first = await until(lambda: reading(db))
        [asked] = model.judged[1][1]["notes"]
        assert asked["text"] == "用户自己的生日是3月5日，用户自己的结婚纪念日是5月2日"
        with db.begin() as session:
            coming = people.coming(session, user, TODAY)
            assert {(d.what, str(d.yearly), p) for _, d, p in coming} == {
                ("生日", "3月5日", None),
                ("结婚纪念日", "5月2日", None),
            }
        await device.ask("以后别提我生日了")
        await until(lambda: reading(db) != first)
        [own] = model.judged[2][1]["people"]
        assert own.startswith("我（用户自己）") and "生日3月5日" in own
        with db.begin() as session:
            assert [d.what for _, d, _ in people.coming(session, user, TODAY)] == ["结婚纪念日"]


async def test_what_was_done_in_the_app_is_read_too(serve, db, quickly):
    model = FakeModel()
    model.finds["read notes"] = [NOTHING]
    async with serve(model, [quickly]):
        with db.begin() as session:
            user = session.scalar(select(User.id))
            lock_user(session, user)
            made = changes.record(
                session, user, None, "other.thing", "thing:1", "取消了提醒：体检", {}
            )
        await until(lambda: model.judged)
        assert model.judged[0][1]["done"] == ["取消了提醒：体检"]
        with db.begin() as session:
            changes.undo(session, user, made.id, {"other.thing": lambda s, c: None})
        await until(lambda: len(model.judged) == 2)
        assert model.judged[1][1]["done"] == ["撤销了：取消了提醒：体检"]
        await asyncio.sleep(0.3)
        assert len(model.judged) == 2


async def test_what_was_undone_is_not_done_again(serve, db, monkeypatch, quickly):
    monkeypatch.setattr(keeper, "QUIET", timedelta(seconds=30))
    fact = {"add": [{"text": "不吃香菜"}]}
    model = FakeModel(Says("", call("update_notes", fact)), Says("好。"))
    again = {"text": "不吃香菜", "ref": "u1", "quote": "我不吃香菜"}
    model.finds["read notes"] = [{"add": [again]}]
    model.finds["check new notes"] = [fine()]
    async with serve(model, [quickly]) as device:
        done = (await device.ask("记住我不吃香菜"))[-1]["message"]
        await device.http.post(f"/api/changes/{done['receipts'][0]['id']}/undo")
        monkeypatch.setattr(keeper, "QUIET", timedelta(0))
        await until(lambda: reading(db))
        assert model.judged[0][1]["taken_back"] == ["记下：不吃香菜"]
    with db.begin() as session:
        assert texts(session, session.scalar(select(User.id))) == []


@pytest.mark.parametrize(("again", "left"), [(None, []), ("说错了，我真的不吃香菜", ["不吃香菜"])])
async def test_what_is_to_be_forgotten_is_not_noted_from_those_words(
    serve, db, quickly, monkeypatch, again, left
):
    monkeypatch.setattr(keeper, "QUIET", timedelta(seconds=30))
    async with serve(model := FakeModel(), [quickly]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            lock_user(session, user)
            note = add(session, user, "不吃香菜").before["id"]
        forget = "忘掉我不吃香菜这件事"
        model.script += [Says("", call("update_notes", {"end": [f"n{note}"]})), Says("好。")]
        await device.ask(forget)
        if again:
            model.script.append(Says("明白。"))
            await device.ask(again)
        ref, quote = ("u2", again) if again else ("u1", forget)
        model.finds["read notes"] = [{"add": [{"text": "不吃香菜", "ref": ref, "quote": quote}]}]
        model.finds["check new notes"] = [fine()]
        monkeypatch.setattr(keeper, "QUIET", timedelta(0))
        await until(lambda: reading(db))
    with db.begin() as session:
        assert texts(session, user) == left
        assert session.get(Note, note).end_quote == forget


def test_what_counts_as_forgotten(db, user):
    turn, at = uuid4(), clock.now()
    with db.begin() as session:
        people.introduce(session, user, None, "妈妈", None)
        for text, day in (("不吃香菜", None), ("去看牙", date(2027, 1, 8))):
            note = session.get(Note, add(session, user, text, until=day).before["id"])
            notes.end(session, user, turn, note)
        asked = notes.forgotten(session, user, {turn: at})
        assert asked("我不吃香菜", None, None, at)
        assert not asked("不吃香菜", "妈妈", None, at)
        assert not asked("不吃香菜", "小顾", None, at)
        assert not asked("不吃香菜", None, None, at + timedelta(seconds=1))
        assert asked("去看牙", None, date(2027, 1, 8), at)
        assert not asked("去看牙", None, date(2027, 1, 15), at)


async def test_a_model_that_is_away_loses_nothing(serve, db, quickly, monkeypatch):
    monkeypatch.setattr("app.kernel.loop.FIRST_REST", 0.004)
    model = FakeModel(Says("好。"))
    away = [ModelError("HTTP 402", again=False), ModelError("HTTP 503", again=True)] * 4
    model.finds["read notes"] = [*away, NOTHING]
    async with serve(model, [quickly]) as device:
        await device.ask("一")
        assert await until(lambda: reading(db)) and reading(db)[1] == 0
        assert len(model.finds["read notes"]) == 1


async def test_a_piece_that_cannot_be_read_is_passed_over(serve, db, quickly, monkeypatch):
    monkeypatch.setattr("app.kernel.loop.FIRST_REST", 0.004)
    model = FakeModel(Says("好。"), Says("嗯。"))
    model.finds["read notes"] = [
        *[ModelError("HTTP 400", again=False, its_own=True)] * keeper.TRIES,
        NOTHING,
    ]
    async with serve(model, [quickly]) as device:
        await device.ask("一")
        first = await until(lambda: (r := reading(db)) and r[0] and r)
        assert first[1] == 0
        await device.ask("二")
        await until(lambda: reading(db)[0] > first[0])


async def test_nothing_is_read_while_the_chat_goes_on(db, user):
    with db.begin() as session:
        session.add(Turn(user_id=user, key="x", status="done", closed_seq=1))
    with db.begin() as session:
        assert keeper.due(session, clock.now()) == []
        assert keeper.due(session, clock.now() + keeper.QUIET + timedelta(seconds=1)) == [user]


def test_all_receipts_can_be_undone(db):
    """Every kind this domain writes has a way back."""
    folder = Path(notes.__file__).parent
    written = {
        node.value
        for path in folder.glob("*.py")
        if path.name != "domain.py"
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("memory.")
    }
    assert written == set(UNDO)
    assert Change.__table__.c.kind.type.length >= max(map(len, written))


async def test_the_page_shows_it_and_strikes_out(serve, db):
    async with serve(FakeModel(), [domain()]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            people.introduce(session, user, None, "阿青", "老婆", ("青青",))
            people.set_day(
                session, user, None, people.find(session, user, "老婆"), "生日", Yearly(5, 4)
            )
            add(session, user, "不吃香菜", quote="我不吃香菜的")
            add(session, user, "在学游泳", about="阿青")
            people.set_day(session, user, None, None, "生日", Yearly(3, 5))
        page = (await device.http.get("/api/memory")).json()
        [person], [note] = page["people"], page["notes"]
        assert (person["name"], person["other_names"]) == ("阿青", ["青青"])
        assert person["days"][0]["date"] == "5月4日" and person["notes"][0]["text"] == "在学游泳"
        assert (note["text"], note["quote"], note["doubted"]) == ("不吃香菜", "我不吃香菜的", False)
        [own] = page["days"]
        assert (own["what"], own["date"]) == ("生日", "3月5日")
        days = (own["id"], person["days"][0]["id"])
        for url in (f"notes/{note['id']}", *(f"days/{id}" for id in days)):
            done = await device.http.delete(f"/api/memory/{url}")
            assert done.json()["receipt"]["can_undo"]
            assert (await device.http.delete(f"/api/memory/{url}")).status_code == 409
        page = (await device.http.get("/api/memory")).json()
        assert page["notes"] == page["days"] == page["people"][0]["days"] == []
        receipt = done.json()["receipt"]["id"]
        assert (await device.http.post(f"/api/changes/{receipt}/undo")).status_code == 200
        assert (await device.http.get("/api/memory")).json()["people"][0]["days"]
    async with serve(FakeModel(), [domain()], name="小周") as other:
        page = (await other.http.get("/api/memory")).json()
        assert page["people"] == page["notes"] == page["portrait"] == []
        assert (await other.http.delete(f"/api/memory/notes/{note['id']}")).status_code == 409


async def test_what_is_in_doubt_can_be_said_to_be_still_so(serve, db):
    async with serve(FakeModel(), [domain()]) as device:
        with db.begin() as session:
            user = session.scalar(select(User.id))
            id = add(session, user, "在星海上班").before["id"]
            notes.doubt(session, user, None, session.get(Note, id))
        done = await device.http.post(f"/api/memory/notes/n{id}/still")
        receipt = done.json()["receipt"]
        assert receipt["text"] == "还是这样：在星海上班" and receipt["can_undo"]
        [note] = (await device.http.get("/api/memory")).json()["notes"]
        assert not note["doubted"]
        assert (await device.http.post(f"/api/memory/notes/n{id}/still")).status_code == 409
        await device.http.post(f"/api/changes/{receipt['id']}/undo")
        [note] = (await device.http.get("/api/memory")).json()["notes"]
        assert note["doubted"]
    async with serve(FakeModel(), [domain()], name="小周") as other:
        assert (await other.http.post(f"/api/memory/notes/n{id}/still")).status_code == 409


def test_cut_down_it_keeps_when_it_was_last_told_and_why_the_rest_ended(db, user):
    with db.begin() as session:
        note = session.get(Note, add(session, user, "周一练字，周五下棋").before["id"])
        note.last_said_at = heard = clock.now() - timedelta(hours=1)
        change = notes.cut(session, user, None, note, "周五下棋", quote="字我不练了")
        left = session.get(Note, change.before["id"])
        assert (left.text, left.last_said_at) == ("周五下棋", heard)
        assert (note.replaced_by, note.end_quote) == (left.id, "字我不练了")
