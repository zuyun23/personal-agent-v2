"""A day in an invented life, for the pages beside the chat to show."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.accounts.models import User
from app.core import clock
from app.core.dates import Yearly
from app.core.db import lock_user
from app.domains.memory import notes, people
from app.domains.memory.models import Note, Portrait
from app.domains.money import book, notices
from app.domains.reminders import due, service
from app.domains.reminders.schedule import Schedule

ZONE = ZoneInfo("Asia/Shanghai")
TODAY = date(2026, 12, 23)
NOW = datetime(2026, 12, 23, 13, tzinfo=ZONE)


def someone(session):
    user = session.scalar(select(User.id))
    lock_user(session, user)
    return user


def remind(session, text, day=None, hour=9, instruction=None, **more):
    when = Schedule(TODAY + timedelta(days=day), time(hour), **more) if day is not None else None
    return service.save(session, someone(session), None, text, when, instruction, None)[0]


def ring(db, at=NOW):
    """The time has come for all that was set before it."""
    with clock.moved_to(at):
        with db.begin() as session:
            ready = list(due._due(session, clock.now()))
        for id in ready:
            with db.begin() as session:
                due.fire(session, id)


def reminders(db):
    with clock.moved_to(NOW - timedelta(hours=5)), db.begin() as session:
        remind(session, "给阿青的妈妈回电话", 0, 12)
        remind(session, "吃维生素", 0, 9, repeat="daily")
        remind(session, "带身份证去取护照", 1, 10)
        remind(session, "交房租", 5, 9, repeat="monthly")
        remind(session, "买猫粮")
        weather = "查苏州这个周末的天气，写两句"
        remind(session, "周末天气", 2, 18, instruction=weather, repeat="weekly", weekdays="5")
    ring(db)


def say(session, text, amount, category="餐饮", kind="spent", day=TODAY):
    said = book.Said(round(amount * 100), kind, category, text, day, frozenset())
    return book.save(session, someone(session), None, said).entry


def pay(session, amount, payee, hour, minute=0, out=True):
    at = datetime(2026, 12, 23, hour, minute, tzinfo=ZONE)
    key = f"{payee}-{hour}-{minute}".encode().hex()[:60]
    told = notices.Told(key, "wechat", round(amount * 100), out, at, payee, "已支付")
    return notices.notice(session, someone(session), told)[0]


def money(db):
    with clock.moved_to(NOW), db.begin() as session:
        say(session, "工资", 12000, None, "earned", date(2026, 12, 10))
        say(session, "房租", 3200, "住房", day=date(2026, 12, 5))
        say(session, "和同学聚餐", 268.5, day=date(2026, 12, 20))
        pay(session, 23.4, "滴滴出行", 8, 40)
        pay(session, 36, "老街面馆", 12, 10)
        say(session, "毛衣", 199, "购物", day=date(2026, 12, 22))
        say(session, "退掉的毛衣", 199, "购物", "refund")
        say(session, "电影票", 88, "娱乐", day=date(2026, 11, 28))


def memory(db):
    with clock.moved_to(NOW), db.begin() as session:
        user = someone(session)

        def note(text, quote="", **more):
            more.setdefault("said_at", clock.now())
            notes.add(session, user, None, text, quote=quote, **more)

        people.introduce(session, user, None, "阿青", "老婆", ("青青",))
        people.introduce(session, user, None, "小周", "大学室友", ())
        wife = people.find(session, user, "老婆")
        people.set_day(session, user, None, wife, "生日", Yearly(5, 4))
        people.set_day(session, user, None, wife, "结婚纪念日", Yearly(12, 30, year=2024))
        note("在学游泳，每周二晚上去", "她最近在学游泳，每周二晚上", about="阿青")
        note("下个月搬去杭州", about="小周")
        note("不吃香菜", "我不吃香菜的")
        note("在准备一月的驾照考试", "一月要考科目三", until=date(2027, 1, 16))


def known(db):
    """More of the same person: every note in its place, and a few sentences made of them."""
    memory(db)
    with clock.moved_to(NOW), db.begin() as session:
        user = someone(session)

        def note(text, topic=None, quote=""):
            notes.add(session, user, None, text, quote=quote, said_at=clock.now())
            session.flush()
            added = session.scalars(select(Note).order_by(Note.id.desc()).limit(1)).one()
            added.topic, added.sorted_by = topic, "model"
            return added.id

        work = note("在苏州做室内设计", quote="我在苏州做室内设计")
        note("每月 5 号交房租", "money")
        saving = note("在攒钱买相机", "money", "想攒钱买个相机")
        early = note("想改成十一点半前睡", "health", "这个月想十一点半前睡")
        run = note("每周跑步两次", "health")
        note("对芒果过敏", "health")
        note("去年体检血压正常", "health")
        swim = session.scalar(select(Note.id).where(Note.text.startswith("在学游泳")))
        sentences = [
            ("你在苏州做室内设计。", [work]),
            ("阿青最近在学游泳，每周二晚上去。", [swim]),
            ("你想改成十一点半前睡，每周跑步两次。", [early, run]),
            ("在攒钱买相机。", [saving]),
        ]
        made = [{"text": text, "notes": ids} for text, ids in sentences]
        session.add(Portrait(user_id=user, sentences=made, of="", made_at=clock.now()))
