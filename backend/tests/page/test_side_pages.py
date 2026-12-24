"""The pages beside the chat: reminders, the book, and what is remembered."""

import asyncio
import re
from datetime import timedelta

import pytest

from app.core import clock
from app.domains.memory import domain as memory
from app.domains.money import book
from app.domains.money import domain as money
from app.domains.reminders import domain as reminders
from tests.conftest import FakeModel, Says, call
from tests.page import life
from tests.page.screen import expect, say

pytestmark = pytest.mark.anyio
NARROW = {"width": 390, "height": 780}


@pytest.fixture(autouse=True)
def one_o_clock():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return [memory.domain(), money.domain(), reminders.domain()]


async def go(page, name):
    await page.get_by_role("navigation").get_by_role("link", name=name).click()


# --- reminders ---


async def test_reminders_in_their_order(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            parts = page.locator("#reminders h2")
            await expect(parts).to_have_text(
                ["提醒过了，还没完成", "明天", "周一（12月28日）", "没有定时间", "助手定时做的事"]
            )
            await expect(page.locator("#reminders .both .note").last).to_have_text(
                "每周的周五 18:00，下次 后天 18:00"
            )
            # Nothing to tick off about what comes again and is not told yet, or is the assistant's.
            await expect(page.locator("#reminders .circle")).to_have_count(4)


async def test_ticked_off_and_taken_back(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            phone = page.locator("#reminders .lines li", has_text="回电话")
            await page.get_by_role("button", name="完成：给阿青的妈妈回电话").click()
            await expect(page.locator("#reminders .told")).to_contain_text("做完了：给阿青的妈妈")
            await expect(phone).to_have_count(0)
            # What was told of it on top of the page is dealt with too.
            await expect(page.locator("#notices")).not_to_contain_text("回电话")
            await page.locator("#reminders .told").get_by_role("button", name="撤销").click()
            await expect(phone).to_be_visible()
            await expect(page.locator("#reminders .told")).to_contain_text("已撤销")


async def test_a_double_click_ticks_off_one(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            await page.locator("#reminders .circle").first.dblclick()
            await expect(page.locator("#reminders .told")).to_contain_text("做完了")
            await expect(page.locator("#reminders .circle")).to_have_count(3)


async def test_put_off_and_cancelled(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            await page.click("#reminders >> text=回电话")
            await page.locator("#sheet").get_by_role("button", name="一小时后再提醒").click()
            await expect(page.locator("#sheet")).to_be_hidden()
            await expect(page.locator("#reminders h2").nth(1)).to_have_text("今天")
            await expect(page.locator("#reminders .end").first).to_have_text("14:00")
            await page.click("#reminders >> text=周末天气")
            await expect(page.locator("#sheet")).to_contain_text("查苏州这个周末的天气，写两句")
            await expect(page.locator("#sheet")).to_contain_text("下次：后天 18:00")
            await page.locator("#sheet").get_by_role("button", name="以后都不用了").click()
            await expect(page.locator("#reminders h2").last).to_have_text("没有定时间")


async def test_what_was_on_screen_is_what_is_ticked_off(serve, open_page, db, domains):
    """The page is a day old: what it shows as told is not what was told last."""
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            await page.click("#reminders >> text=吃维生素")
            await page.route("**/api/updates", lambda route: route.abort())
            life.ring(db, life.NOW + timedelta(days=1))
            with clock.moved_to(life.NOW + timedelta(days=1)):
                await page.locator("#sheet").get_by_role("button", name="这次做完了").click()
                # It stays open and says so.
                await expect(page.locator("#sheet .problem")).not_to_be_empty()
                await page.locator("#sheet").get_by_role("button", name="关闭").click()
                await expect(page.locator("#reminders")).to_contain_text("吃维生素")


class Held:
    """Requests of one kind get their answer only when they are let go."""

    def __init__(self) -> None:
        self.go = asyncio.Event()
        self.held = 0

    async def __call__(self, route) -> None:
        self.held += 1
        await self.go.wait()
        await route.continue_()


async def test_a_double_click_only_opens(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device, viewport=NARROW) as page:
            await go(page, "记忆")
            row = page.locator("#memory .open", has_text="不吃香菜")
            await row.click()
            button = await page.locator("#sheet .main").bounding_box()
            await page.keyboard.press("Escape")
            at = button["x"] + button["width"] / 2, button["y"] + button["height"] / 2
            # The list as it happens to lie: the button comes up right under the mouse.
            await row.evaluate(
                "(e, [x, y]) => Object.assign(e.style, {position: 'fixed', top: `${y - 9}px`,"
                " left: `${x - 9}px`, width: '20px', height: '20px'})",
                at,
            )
            sent = []
            page.on("request", lambda request: sent.append(request.method))
            await page.mouse.dblclick(*at)
            await page.locator("#sheet").get_by_role("button", name="关闭").click()
            await expect(page.locator("#sheet")).to_be_hidden()
            assert "DELETE" not in sent


async def test_a_slow_change_leaves_the_next_sheet_alone(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device) as page:
            held = Held()
            await page.route("**/api/memory/notes/*", held)
            await go(page, "记忆")
            await page.click("#memory >> text=不吃香菜")
            await page.click("#sheet .main")
            await page.keyboard.press("Escape")
            await page.click("#memory >> text=在准备一月的驾照考试")
            held.go.set()
            await expect(page.locator("#memory .told")).to_contain_text("不吃香菜")
            await expect(page.locator("#sheet-name")).to_have_text("在准备一月的驾照考试")
            # And one that fails after it was closed says so on the page.
            await page.unroute("**/api/memory/notes/*")
            late = asyncio.Event()

            async def fails(route):
                await late.wait()
                await route.fulfill(status=409, json={"detail": "这条已经改过了"})

            await page.route("**/api/memory/notes/*", fails)
            await page.click("#sheet .main")
            await page.keyboard.press("Escape")
            late.set()
            await expect(page.locator("#memory .told")).to_contain_text("这条已经改过了")


async def test_taken_back_before_the_list_was_read_again(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            circle = page.get_by_role("button", name="完成：买猫粮")
            await expect(circle).to_be_visible()
            held = Held()
            await page.route("**/api/reminders", held)
            await circle.click()
            await page.locator("#reminders .told").get_by_role("button", name="撤销").click()
            await expect(page.locator("#reminders .told")).to_contain_text("已撤销")
            held.go.set()
            await circle.click()
            await expect(page.locator("#reminders .told")).to_contain_text("做完了：买猫粮")


# --- the book ---


async def test_the_month_and_the_one_before(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.money(db)
        async with open_page(device) as page:
            await go(page, "账本")
            await expect(page.locator("#money .sum")).to_have_text("3,527.90 元")
            await expect(page.locator("#money .months")).to_contain_text("12月")
            await expect(page.get_by_role("button", name="下个月")).to_be_disabled()
            await expect(page.locator("#money .bars .note").first).to_have_text("住房")
            await page.get_by_role("button", name="上个月").click()
            await expect(page.locator("#money .sum")).to_have_text("88 元")
            await page.get_by_role("button", name="上个月").click()
            await expect(page.locator("#money")).to_contain_text("这个月还没有记账")
            await page.get_by_role("button", name="下个月").click()
            await expect(page.locator("#money .sum")).to_have_text("88 元")


async def test_only_what_was_changed_is_sent(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            lunch = book.ref(life.say(session, "午饭", 25))
        async with open_page(device) as page:
            await go(page, "账本")
            await page.click("#money >> text=午饭")
            save = page.locator("#sheet").get_by_role("button", name="保存")
            await expect(save).to_be_disabled()
            await page.fill("#sheet input[inputmode=decimal]", "2.5.0")
            await page.locator("#sheet").get_by_text("购物").click()
            await expect(save).to_be_disabled()
            await page.fill("#sheet input[inputmode=decimal]", "26.50")
            # Meanwhile it is changed in the chat.
            url = f"/api/money/entries/{lunch}"
            assert (await device.http.patch(url, json={"text": "和小周吃饭"})).is_success
            await page.keyboard.press("Enter")
            await expect(page.locator("#sheet")).to_be_hidden()
            row = page.locator("#money .open")
            await expect(row).to_have_text("和小周吃饭购物26.50")
            await page.locator("#money .told").get_by_role("button", name="撤销").click()
            await expect(row).to_have_text("和小周吃饭餐饮25")


async def test_what_was_paid_is_fixed_and_an_entry_goes(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            life.pay(session, 36, "老街面馆", 12)
        async with open_page(device) as page:
            await go(page, "账本")
            await page.click("#money >> text=老街面馆")
            await expect(page.locator("#sheet-name")).to_have_text("今天 12:00，老街面馆")
            await expect(page.locator("#sheet input[inputmode=decimal]")).to_be_disabled()
            await page.locator("#sheet").get_by_text("收入", exact=True).click()
            await expect(page.locator("#sheet").get_by_text("分类")).to_be_hidden()
            await page.locator("#sheet").get_by_role("button", name="删掉这一笔").click()
            await expect(page.locator("#money")).to_contain_text("这个月还没有记账")
            await page.locator("#money .told").get_by_role("button", name="撤销").click()
            await expect(page.locator("#money .sum")).to_have_text("36 元")


@pytest.mark.parametrize("answer, spent", [("^是同一笔", "28.50 元"), ("^不是", "58.50 元")])
async def test_perhaps_the_same_payment(serve, open_page, db, domains, answer, spent):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            life.say(session, "午饭", 30)
            life.pay(session, 28.5, "老街面馆", 12, 59)
        async with open_page(device) as page:
            await go(page, "账本")
            await expect(page.locator("#money .totals")).to_contain_text("可能记重了")
            await page.click("#money >> text=可能和另一笔是同一笔")
            await page.locator("#sheet").get_by_role("button", name=re.compile(answer)).click()
            await expect(page.locator("#money .sum")).to_have_text(spent)
            await expect(page.locator("#money .totals")).not_to_contain_text("可能记重了")


async def test_told_in_the_chat_and_there_beside_it(serve, open_page, domains):
    entry = {"amount": "18", "kind": "spent", "category": "餐饮", "text": "咖啡"}
    entry["day"] = "2026-12-23"
    model = FakeModel(Says("", call("save_entries", {"entries": [entry]})), Says("记好了。"))
    async with serve(model, domains) as device, open_page(device) as page:
        await go(page, "账本")
        await expect(page.locator("#money")).to_contain_text("这个月还没有记账")
        await say(page, "咖啡 18")
        await expect(page.locator("#money .sum")).to_have_text("18 元")
        await expect(page.locator(".answer")).to_have_text("记好了。")


# --- what is remembered ---


async def test_what_is_known_and_struck_out(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device) as page:
            await go(page, "记忆")
            parts = page.locator("#memory h2")
            await expect(parts).to_have_text(["阿青，老婆，也叫青青", "小周，大学室友", "关于你"])
            await page.click("#memory >> text=不吃香菜")
            await expect(page.locator("#sheet")).to_contain_text("今天说的：“我不吃香菜的”")
            await page.locator("#sheet").get_by_role("button", name="不用记着这条").click()
            await expect(page.locator("#memory .lines")).not_to_contain_text(["不吃香菜"] * 3)
            await page.click("#memory >> text=生日 5月4日")
            await page.locator("#sheet").get_by_role("button", name="删掉这个日子").click()
            await expect(page.locator("#memory .content")).not_to_contain_text("生日")
            await page.locator("#memory .told").get_by_role("button", name="撤销").click()
            await expect(page.locator("#memory .content")).to_contain_text("生日 5月4日")


# --- getting around ---


async def test_one_page_at_a_time_on_a_narrow_screen(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        for number in range(12):
            await device.ask(f"第{number}句\n\n\n\n")
        async with open_page(device, viewport=NARROW) as page:
            await expect(page.locator("#side")).to_be_hidden()
            scroll = page.locator("#scroll")
            await scroll.evaluate("e => e.scrollTo(0, 300)")
            await go(page, "记忆")
            await expect(page.locator("#chat")).to_be_hidden()
            await page.click("#memory >> text=不吃香菜")
            await expect(page.locator("#sheet")).to_be_visible()
            await page.go_back()
            await expect(page.locator("#sheet")).to_be_hidden()
            await expect(page.locator("#text")).to_be_visible()
            assert await scroll.evaluate("e => e.scrollTop") == 300
            # Who was at the end sees what was said meanwhile.
            await page.click("#to-end")
            await go(page, "提醒")
            await device.ask("最后一句")
            await go(page, "对话")
            await expect(page.locator(".said").last).to_have_text("最后一句")
            await expect(page.locator(".answer").last).to_be_in_viewport()
            await go(page, "记忆")
            await page.reload()
            await expect(page.locator("#memory")).to_contain_text("不吃香菜")
            await page.set_viewport_size({"width": 1000, "height": 700})
            await expect(page.locator("#text")).to_be_visible()
            await expect(page.locator("#memory")).to_be_visible()


async def test_without_a_connection_the_pages_stay(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        port = device.http.base_url.port
        life.memory(db)
        opened = open_page(device)
        page = await opened.__aenter__()
        await go(page, "记忆")
        await page.click("#memory >> text=不吃香菜")
    await page.locator("#sheet").get_by_role("button", name="不用记着这条").click()
    await expect(page.locator("#sheet .problem")).to_contain_text("没等到服务器回应")
    await page.keyboard.press("Escape")
    await expect(page.locator("#memory")).to_contain_text("连不上服务器，正在重试")
    await expect(page.locator("#memory")).to_contain_text("不吃香菜")
    async with serve(FakeModel(), domains, port=port):
        await expect(page.locator("#memory")).not_to_contain_text("连不上")
        await opened.__aexit__(None, None, None)


async def test_words_of_others_are_shown_never_run(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            life.remind(session, "<img src=x onerror=alert(1)>", 1)
            life.say(session, "<b>饭</b>", 25)
        async with open_page(device) as page:
            await expect(page.locator("#reminders .open")).to_contain_text("<img src=x")
            await go(page, "账本")
            await expect(page.locator("#money .open")).to_contain_text("<b>饭</b>")
            await expect(page.locator("#side img, #side b")).to_have_count(0)
