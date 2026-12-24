"""What the server tells unasked, on top of the page."""

import asyncio

import pytest

from app.core import clock
from app.domains.reminders import domain as reminders
from app.kernel import notices
from tests.conftest import FakeModel
from tests.page import life
from tests.page.screen import expect

pytestmark = pytest.mark.anyio

# A browser never hides a page in a test. This is what the page would see.
HIDE = """hidden => {
  Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}"""


def tell(db, key, kind, title, body=""):
    with db.begin() as session:
        notices.notify(session, life.someone(session), key, kind, title, body)


async def news(device):
    """Any makes the page look again."""
    await device.ask("在吗")


async def looked(page):
    """A browser that is new here is told what comes from now on, not what was before."""
    await page.wait_for_function("Object.keys(localStorage).some(k => k.startsWith('notices'))")


async def test_it_stays_until_it_is_closed(serve, open_page, db):
    async with serve(FakeModel(), []) as device, open_page(device) as page:
        await looked(page)
        tell(db, "a", "day", "今天是阿青的生日")
        tell(db, "b", "chat", "天气")
        await news(device)
        line = page.locator("#notices li")
        await expect(line).to_have_count(1)
        await expect(line).to_contain_text("今天是阿青的生日")
        await expect(line.get_by_role("button")).to_have_text(["知道了"])
        await expect(page).to_have_title("(1) 个人助手")
        await page.reload()
        await line.get_by_role("link").click()
        await expect(page.locator("#people")).to_be_visible()
        await line.get_by_role("button", name="知道了").click()
        await expect(line).to_have_count(0)
        await expect(page).to_have_title("个人助手")
        await page.reload()
        await expect(page.locator(".answer")).to_have_count(1)
        await expect(line).to_have_count(0)


async def test_the_newest_is_in_front_of_the_others(serve, open_page, db):
    async with serve(FakeModel(), []) as device, open_page(device) as page:
        await looked(page)
        for key in "abc":
            tell(db, key, "day", f"第{key}件")
        await news(device)
        line = page.locator("#notices li")
        await expect(line).to_have_count(1)
        await expect(line).to_contain_text("第c件")
        await page.get_by_role("button", name="还有 2 条").click()
        await expect(line).to_have_count(3)
        await page.get_by_role("button", name="收起").click()
        await expect(line).to_have_count(1)


async def test_ticked_off_right_there(serve, open_page, db):
    with clock.moved_to(life.NOW):
        async with serve(FakeModel(), [reminders.domain()]) as device, open_page(device) as page:
            await page.get_by_role("navigation").get_by_role("link", name="提醒").click()
            await looked(page)
            life.reminders(db)
            await news(device)
            top = page.locator("#notices")
            await page.get_by_role("button", name="还有 1 条").click()
            await expect(top.locator("li")).to_have_count(2)
            phone = top.locator("li", has_text="回电话")
            await phone.get_by_role("button", name="一小时后再提醒").click()
            await expect(top).to_contain_text("14:00")
            await expect(phone.get_by_role("button", name="完成")).to_have_count(0)
            await expect(page.locator("#reminders h2").nth(1)).to_have_text("今天")
            await top.get_by_role("button", name="完成").click()
            await expect(top.locator("> li")).to_have_count(1)
            await expect(top).to_contain_text("吃维生素")
            await top.get_by_role("button", name="撤销").click()
            await expect(top).to_contain_text("已撤销")
            await expect(page.locator("#reminders h2").first).to_have_text("提醒过了，还没完成")


async def test_dealt_with_elsewhere_already(serve, open_page, db):
    with clock.moved_to(life.NOW):
        async with serve(FakeModel(), [reminders.domain()]) as device, open_page(device) as page:
            await looked(page)
            with clock.moved_to(life.NOW.replace(hour=8)), db.begin() as session:
                life.remind(session, "关火", 0, 12)
            life.ring(db)
            await news(device)
            top = page.locator("#notices")
            await expect(top).to_contain_text("关火")
            [reminder] = (await device.http.get("/api/reminders")).json()["reminders"]
            end = {"why": "done", "told": reminder["told"]}
            url = f"/api/reminders/{reminder['id']}/end"
            assert (await device.http.post(url, json=end)).is_success
            await top.get_by_role("button", name="完成").click()
            # Says why, and the line that can do nothing any more is gone.
            await expect(top.locator(".problem")).not_to_be_empty()
            await expect(top.get_by_role("button", name="完成")).to_have_count(0)


async def test_while_another_tab_is_in_front(serve, open_page, db):
    async with serve(FakeModel(), []) as device, open_page(device) as page:
        await expect(page.locator("#empty")).to_be_visible()
        await page.clock.install()
        await page.reload()
        await expect(page.locator("#empty")).to_be_visible()
        await page.evaluate(HIDE, True)
        tell(db, "a", "day", "今天是阿青的生日")
        tell(db, "b", "chat", "天气")
        await page.clock.run_for(61_000)
        await expect(page).to_have_title("(2) 个人助手")
        await page.evaluate(HIDE, False)
        # What was said is in the chat now.
        await expect(page).to_have_title("(1) 个人助手")


async def test_a_button_waits_for_its_answer(serve, open_page, db):
    with clock.moved_to(life.NOW):
        async with serve(FakeModel(), [reminders.domain()]) as device, open_page(device) as page:
            await looked(page)
            with clock.moved_to(life.NOW.replace(hour=8)), db.begin() as session:
                life.remind(session, "关火", 0, 12)
            life.ring(db)
            await news(device)
            lost = asyncio.Event()

            async def nothing(route):
                await lost.wait()
                await route.abort()

            await page.route("**/api/reminders/*/end", nothing)
            line = page.locator("#notices > li")
            await line.get_by_role("button", name="完成").click()
            # News meanwhile does not make it a fresh line.
            await news(device)
            await expect(page.locator(".answer")).to_have_count(2)
            assert await line.evaluate("e => e.inert")
            lost.set()
            await expect(line).to_contain_text("没等到服务器回应")
            await page.unroute("**/api/reminders/*/end")
            await line.get_by_role("button", name="完成").click()
            await expect(line).to_contain_text("做完了：关火")
