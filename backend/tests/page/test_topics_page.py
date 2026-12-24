"""What the user puts by itself: making it, what comes there, moving, another name, and gone."""

import asyncio

import pytest
from playwright.async_api import expect
from sqlalchemy import select

from app.core import clock
from app.domains.memory import notes, people
from app.domains.memory.models import Note
from app.domains.topics import service
from tests.conftest import FakeModel, Reads
from tests.page import life
from tests.page.screen import go

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def one_o_clock():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return life.domains()


def sheet(page):
    return page.locator("#sheet")


def told(page):
    return page.locator(".told:visible")


def renovation(db):
    """Something the user is in the middle of, of which nobody knows yet that it is one thing."""
    with clock.moved_to(life.NOW), db.begin() as session:
        user = life.someone(session)
        people.introduce(session, user, None, "阿青", "老婆")
        for text, about in (
            ("装修预算八万", None),
            ("装修队姓王，下周一进场", None),
            ("装修想要浅色地板", "阿青"),
            ("在苏州做室内设计", None),
        ):
            notes.add(session, user, None, text, said_at=clock.now(), about=about)
        life.remind(session, "去看装修样板", 3, 10)
        life.planning.save(
            session,
            user,
            None,
            life.TODAY,
            {},
            life.planning.Wanted({"name": "装修完工"}, steps=["水电", "贴砖"]),
        )


async def make(page, name):
    await page.locator("#about").get_by_role("button", name="新建一块").click()
    await expect(sheet(page).get_by_role("button", name="建好")).to_be_disabled()
    await sheet(page).get_by_label("叫什么").fill(name)
    await sheet(page).get_by_role("button", name="建好").click()


async def test_made_and_filled_by_itself(serve, open_page, db, domains):
    renovation_, topic = "装修", "#topic"
    async with serve(Reads(), domains) as device:
        renovation(db)
        async with open_page(device) as page:
            await go(page, "关于我")
            await make(page, renovation_)
            await expect(page.locator(f"{topic} h1")).to_have_text("装修")
            await expect(page.locator(f"{topic} h1")).to_be_focused()
            await expect(told(page)).to_contain_text("新建了“装修”")
            # What waits first, then what is planned, then what is known, others' wishes too.
            await expect(page.locator(f"{topic} h2")).to_have_text(
                ["提醒", "计划", "记着的事"], timeout=15000
            )
            await expect(page.locator(topic)).to_contain_text("去看装修样板周六（12月26日） 10:00")
            await expect(page.locator(f"{topic} section:last-of-type li")).to_have_text(
                ["装修想要浅色地板阿青", "装修队姓王，下周一进场", "装修预算八万"]
            )
            await go(page, "关于我")
            first = page.locator("#about .area").first
            await expect(first.locator("h2")).to_have_text("装修")
            await expect(first.locator(".facts li")).to_have_count(3)
            await expect(first.locator(".note").last).to_have_text("1 个计划 · 还有 1 条")
            # Among other plans it says where it belongs.
            await expect(page.locator("#about .plan")).to_contain_text("放在“装修”里")
            # It is still hers as well.
            await page.locator("#about").get_by_role("link", name="身边的人").click()
            await expect(page.locator("#people")).to_contain_text("装修想要浅色地板")


async def test_nothing_there_yet(serve, open_page, domains):
    async with serve(Reads(), domains) as device, open_page(device) as page:
        await go(page, "关于我")
        await make(page, "备婚")
        topic = page.locator("#topic")
        await expect(topic).to_contain_text("还没有和“备婚”有关的事")
        await topic.get_by_role("button", name="说一件有关的事").click()
        await expect(page.locator("#text")).to_have_value("备婚：")
        await go(page, "关于我")
        cards = page.locator("#about .area")
        await expect(cards.first).to_contain_text("备婚还没有东西")
        # Those everyone has are there from the beginning.
        await expect(cards.locator("h2")).to_have_text(["备婚", "财务", "身边的人", "健康"])
        await expect(cards.nth(2)).to_contain_text("还没有记下谁")
        await expect(cards.nth(3)).to_contain_text("还没有记下什么")
        await make(page, "备婚")
        await expect(sheet(page)).to_contain_text("已经有“备婚”了")
        await expect(sheet(page).get_by_label("叫什么")).to_have_value("备婚")


async def test_a_new_one_is_not_said_to_be_missing(serve, open_page, domains):
    """The page has shown another before, and what it knows is from then."""
    async with serve(Reads(), domains) as device, open_page(device) as page:
        topic = page.locator("#topic")
        await page.evaluate("location.hash = 'topic/t99'")
        await expect(topic.locator("h1")).to_have_text("没有这一块")
        await go(page, "关于我")
        await expect(page.locator("#about .another")).to_be_visible()
        waits = asyncio.Event()

        async def slowly(route):
            await waits.wait()
            await route.continue_()

        await page.route("**/api/memory", slowly)
        await make(page, "备婚")
        await expect(topic).to_contain_text("正在读…")
        await expect(topic).not_to_contain_text("没有这一块")
        waits.set()
        await expect(topic.locator("h1")).to_have_text("备婚")
        await expect(topic.locator("h1")).to_be_focused()


async def test_another_name_and_gone(serve, open_page, db, domains):
    async with serve(Reads(), domains) as device:
        renovation(db)
        with db.begin() as session:
            topic, _ = service.save(session, life.someone(session), None, "装修")
            at = f"topic/{service.ref(topic)}"
        async with open_page(device) as page:
            await page.evaluate("at => (location.hash = at)", at)
            topic = page.locator("#topic")
            await expect(topic.locator("h2")).to_have_count(3, timeout=15000)
            await topic.get_by_role("button", name="改名、去掉").click()
            await sheet(page).get_by_label("放什么").fill("厨房和卫生间")
            async with page.expect_response(lambda r: r.request.method == "GET"):
                await sheet(page).get_by_role("button", name="保存").click()
                await expect(told(page)).to_contain_text("改了“装修”里放什么：厨房和卫生间")
            await page.wait_for_load_state("networkidle")
            await topic.get_by_role("button", name="改名、去掉").click()
            await expect(sheet(page).get_by_label("放什么")).to_have_value("厨房和卫生间")
            await sheet(page).get_by_role("button", name="不要这一块了").click()
            await expect(topic.locator("h1")).to_have_text("没有这一块")
            await expect(told(page)).to_contain_text("去掉了“装修”，里面的东西都还在")
            await told(page).get_by_role("button", name="撤销").click()
            await expect(topic.locator("h1")).to_have_text("装修")
            await expect(topic.locator("h2")).to_have_count(3)


async def test_moved_by_hand(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        renovation(db)
        with db.begin() as session:
            service.save(session, life.someone(session), None, "装修")
            service.save(session, life.someone(session), None, "买房")
            life.into(session, "装修完工", "health")
        async with open_page(device) as page:
            place = sheet(page).locator(".place")
            # What someone else wants is not the user's health.
            await go(page, "关于我", "身边的人")
            await page.locator("#people").get_by_role("button", name="装修想要浅色地板").click()
            await place.get_by_role("button", name="放在：没有放在哪儿").click()
            await expect(place.locator("li")).to_have_text(["买房", "装修", "哪儿也不放在这里"])
            await place.get_by_role("button", name="装修").click()
            await expect(told(page)).to_contain_text("放到了“装修”")
            # A reminder, and a plan.
            await go(page, "提醒")
            await (
                page.locator("#reminders").get_by_role("button", name="去看装修样板 10:00").click()
            )
            await place.get_by_role("button").click()
            await place.get_by_role("button", name="买房").click()
            await expect(told(page)).to_contain_text("“去看装修样板”放到了“买房”")
            await go(page, "关于我", "全部计划")
            await page.locator("#plans .plan button").click()
            await place.get_by_role("button", name="放在：健康").click()
            await place.get_by_role("button", name="哪儿也不放").click()
            await expect(told(page)).to_contain_text("“装修完工”不再放在“健康”")
            await expect(page.locator("#plans .plan.health")).to_have_count(0)
            await told(page).get_by_role("button", name="撤销").click()
            await expect(page.locator("#plans .plan.health")).to_have_count(1)
            await page.locator("#plans .plan button").click()
            await expect(place).to_have_text("放在：健康")
            await page.keyboard.press("Escape")
            await go(page, "关于我")
            cards = page.locator("#about .area")
            await expect(cards.locator("h2")).to_have_text(
                ["买房", "装修", "财务", "身边的人", "健康"]
            )
            await expect(cards.first).to_contain_text("去看装修样板周六（12月26日） 10:00")


async def test_a_reminder_is_ticked_off_where_it_belongs(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with clock.moved_to(life.NOW), db.begin() as session:
            life.remind(session, "买降压药")
            life.into(session, "买降压药", "health")
        async with open_page(device) as page:
            await go(page, "关于我", "健康")
            await page.get_by_role("button", name="完成：买降压药").click()
            await expect(told(page)).to_contain_text("做完了：买降压药")
            await expect(page.locator("#topic")).to_contain_text("这里还没有记下什么")


async def test_a_long_list_is_not_all_shown_at_once(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with clock.moved_to(life.NOW), db.begin() as session:
            user = life.someone(session)
            for n in range(20):
                notes.add(session, user, None, f"第{n}件健康的事", said_at=clock.now())
            for note in session.scalars(select(Note)).all():
                life.into(session, notes.ref(note), "health")
        async with open_page(device) as page:
            await go(page, "关于我", "健康")
            lines = page.locator("#topic .lines li")
            await expect(lines).to_have_count(12)
            await page.get_by_role("button", name="还有 8 条").click()
            await expect(lines).to_have_count(20)
            await expect(lines.nth(12).get_by_role("button")).to_be_focused()
            # Whoever tidies up goes on where they were.
            await lines.nth(14).get_by_role("button").click()
            await sheet(page).get_by_role("button", name="放在：健康").click()
            await sheet(page).get_by_role("button", name="哪儿也不放").click()
            await expect(lines).to_have_count(19)
            await go(page, "关于我", "健康")
            await expect(lines).to_have_count(19)
