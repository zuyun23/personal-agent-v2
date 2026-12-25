from datetime import datetime, timedelta

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, func, select, text

from alembic import command
from app.accounts import service as accounts
from app.core.dates import Yearly
from app.core.db import Base
from app.domains.memory import notes, people
from app.domains.memory.models import Note
from app.domains.money import bill_files, bills, book, notices
from app.domains.money.models import CHINA, Entry
from app.domains.money.notices import Told
from tests.bill_samples import wechat, wechat_csv

NOON = datetime(2026, 11, 10, 12, tzinfo=CHINA)


def test_the_migrations_make_the_tables_the_code_uses(database_url):
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    engine.dispose()


def test_the_bills_can_be_taken_out_of_the_tables_again(db, database_url):
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        told = Told("phone-0001", "wechat", 500, True, NOON - timedelta(days=1), "地铁", "已支付")
        notices.notice(session, user, told)
        lines = [wechat(f"2026-11-10 {hour}:00:00", f"店{hour}", "9.00") for hour in range(10, 13)]
        bills.take_in(session, user, bill_files.read(wechat_csv(lines)))
        first = session.scalars(select(Entry).where(Entry.payee == "店10")).one()
        book.change(session, user, None, first, text="早饭")
    config = Config("alembic.ini")
    config.attributes["url"] = database_url
    command.downgrade(config, "0008")
    command.upgrade(config, "head")
    with db.begin() as session:
        left = session.execute(select(Entry.text, Entry.payee, Entry.at).order_by(Entry.id)).all()
        assert [(words, payee, at is not None) for words, payee, at in left] == [
            (None, "地铁", True),
            ("早饭", "店10", False),
        ]
        bills.take_in(session, user, bill_files.read(wechat_csv(lines)))
        assert session.scalar(select(func.sum(Entry.cents))) == 500 + 3 * 900


def test_a_day_of_the_user_goes_to_somebody_in_the_tables_of_before(db, database_url):
    """And comes back, also when it was told once more in the meantime."""
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        people.set_day(session, user, None, None, "生日", Yearly(3, 5))
    config = Config("alembic.ini")
    config.attributes["url"] = database_url
    command.downgrade(config, "0013")
    try:
        command.upgrade(config, "head")
        with db.begin() as session:
            [(_, day, person)] = people.coming(session, user, NOON.date())
            assert (str(day.yearly), person) == ("3月5日", None)
            people.set_day(session, user, None, None, "生日", Yearly(3, 6))
            [(_, day, _)] = people.coming(session, user, NOON.date())
            assert str(day.yearly) == "3月6日"
        command.downgrade(config, "0013")
        with db.begin() as session:
            query = "SELECT p.name, d.month FROM person_days d JOIN people p ON p.id = d.person_id"
            assert session.execute(text(query)).all() == [("本人", 3)]
    finally:
        command.upgrade(config, "head")


def test_those_who_were_the_user_become_the_user(db, database_url):
    config = Config("alembic.ini")
    config.attributes["url"] = database_url
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        people.introduce(session, user, None, "阿青", "老婆")
    command.downgrade(config, "0013")
    with db.begin() as session:
        for name, day, at in (("对方本人", 5, "2026-01-01"), ("对方", 6, "2026-02-01")):
            values = {"user": user, "name": name, "day": day, "at": at}
            session.execute(
                text(
                    "WITH p AS (INSERT INTO people (id, user_id, name, relation, created_at) "
                    "VALUES (gen_random_uuid(), :user, :name, '本人', :at) RETURNING id) "
                    "INSERT INTO person_days "
                    "(id, user_id, person_id, what, month, day, lunar, created_at) "
                    "SELECT gen_random_uuid(), :user, id, '生日', 3, :day, false, :at FROM p"
                ),
                values,
            )
    command.upgrade(config, "head")
    with db.begin() as session:
        [(_, day, person)] = people.coming(session, user, NOON.date())
        assert (str(day.yearly), person) == ("3月6日", None)
        assert people.known(session, user, NOON.date(), set()) == [
            "我（用户自己）生日3月6日",
            "阿青（老婆）",
        ]


def test_notes_live_through_the_version_without_reasons(db, database_url):
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        change = notes.add(session, user, None, "爱喝茶", said_at=NOON)
        note = session.get(Note, change.before["id"])
        notes.end(session, user, None, note, how="removed")
    config = Config("alembic.ini")
    config.attributes["url"] = database_url
    command.downgrade(config, "0014")
    command.upgrade(config, "head")
    with db.begin() as session:
        note = session.scalars(select(Note)).one()
        # Not known any more, which is never shown as something that was so.
        assert note.ended_at is not None and (note.ended_as, note.end_quote) == (None, "")


def test_ideas_do_not_become_settled_in_the_version_before(db, database_url):
    with db.begin() as session:
        user = accounts.add_user(session, "小林").id
        notes.add(session, user, None, "爱喝茶", said_at=NOON)
        notes.add(session, user, None, "想学陶艺", said_at=NOON, idea=True)
    config = Config("alembic.ini")
    config.attributes["url"] = database_url
    command.downgrade(config, "0018")
    command.upgrade(config, "head")
    with db.begin() as session:
        still = select(Note.text).where(Note.ended_at.is_(None))
        assert session.scalars(still).all() == ["爱喝茶"]
