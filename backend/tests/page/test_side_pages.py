"""The pages beside the chat: reminders, 关于我, and what belongs to it."""

import asyncio
import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.dates import Yearly
from app.domains.memory import notes
from app.domains.memory.models import Note
from app.domains.money import book
from tests.conftest import FakeModel, Says, call
from tests.page import life
from tests.page.screen import expect, go, say

pytestmark = pytest.mark.anyio
NARROW = {"width": 390, "height": 780}


@pytest.fixture(autouse=True)
def one_o_clock():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return life.domains()


def forget(page):
    return page.locator("#sheet").get_by_role("button", name="不用记着这条")


# --- reminders ---


async def test_reminders_in_their_order(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            await go(page, "提醒")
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
            await go(page, "提醒")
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
            await go(page, "提醒")
            await page.locator("#reminders .circle").first.dblclick()
            await expect(page.locator("#reminders .told")).to_contain_text("做完了")
            await expect(page.locator("#reminders .circle")).to_have_count(3)


async def test_put_off_and_cancelled(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            await go(page, "提醒")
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
            await go(page, "提醒")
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
            await go(page, "关于我", "全部记忆")
            row = page.locator("#memory .open", has_text="不吃香菜")
            await row.click()
            button = await forget(page).bounding_box()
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


async def test_closed_and_opened_at_once_it_is_not_empty(serve, open_page, db, domains):
    """That it was closed is told a moment later, and then it is open again."""
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device, viewport=NARROW) as page:
            await go(page, "关于我", "全部记忆")
            row = page.locator("#memory .open", has_text="不吃香菜")
            await row.click()
            await expect(forget(page)).to_be_visible()
            at_once = """e => new Promise((told) => {
                const sheet = document.getElementById("sheet");
                sheet.addEventListener("close", () => setTimeout(told), { once: true });
                sheet.close();
                e.click();
            })"""
            await row.evaluate(at_once)
            await expect(forget(page)).to_be_visible()
            await page.keyboard.press("Escape")
            await expect(page.locator("#sheet > *")).to_have_count(0)


async def test_a_slow_change_leaves_the_next_sheet_alone(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device) as page:
            held = Held()
            await page.route("**/api/memory/notes/*", held)
            await go(page, "关于我", "全部记忆")
            await page.click("#memory >> text=不吃香菜")
            await forget(page).click()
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
            await forget(page).click()
            await page.keyboard.press("Escape")
            late.set()
            await expect(page.locator("#memory .told")).to_contain_text("这条已经改过了")


async def test_taken_back_before_the_list_was_read_again(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        async with open_page(device) as page:
            await go(page, "提醒")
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
            await go(page, "关于我", "财务", "账目")
            await expect(page.locator("#book .big")).to_have_text("3,527.90元")
            await expect(page.locator("#book .months")).to_contain_text("12月")
            await expect(page.get_by_role("button", name="下个月")).to_be_disabled()
            await expect(page.locator("#book .bars .note").first).to_have_text("住房")
            await page.get_by_role("button", name="上个月").click()
            await expect(page.locator("#book .big")).to_have_text("88元")
            await page.get_by_role("button", name="上个月").click()
            await expect(page.locator("#book")).to_contain_text("这个月还没有记账")
            await page.get_by_role("button", name="下个月").click()
            await expect(page.locator("#book .big")).to_have_text("88元")


async def test_only_what_was_changed_is_sent(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            lunch = book.ref(life.say(session, "午饭", 25))
        async with open_page(device) as page:
            await go(page, "关于我", "财务", "账目")
            await page.click("#book >> text=午饭")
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
            row = page.locator("#book .open")
            await expect(row).to_have_text("和小周吃饭购物26.50")
            await page.locator("#book .told").get_by_role("button", name="撤销").click()
            await expect(row).to_have_text("和小周吃饭餐饮25")


async def test_what_was_paid_is_fixed_and_an_entry_goes(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            life.pay(session, 36, "老街面馆", 12)
        async with open_page(device) as page:
            await go(page, "关于我", "财务", "账目")
            await page.click("#book >> text=老街面馆")
            await expect(page.locator("#sheet-name")).to_have_text("今天 12:00，老街面馆")
            await expect(page.locator("#sheet input[inputmode=decimal]")).to_be_disabled()
            await page.locator("#sheet").get_by_text("收入", exact=True).click()
            await expect(page.locator("#sheet").get_by_text("分类")).to_be_hidden()
            await page.locator("#sheet").get_by_role("button", name="删掉这一笔").click()
            await expect(page.locator("#book")).to_contain_text("这个月还没有记账")
            await page.locator("#book .told").get_by_role("button", name="撤销").click()
            await expect(page.locator("#book .big")).to_have_text("36元")


@pytest.mark.parametrize("answer, spent", [("^是同一笔", "28.50元"), ("^不是", "58.50元")])
async def test_perhaps_the_same_payment(serve, open_page, db, domains, answer, spent):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            life.say(session, "午饭", 30)
            life.pay(session, 28.5, "老街面馆", 12, 59)
        async with open_page(device) as page:
            await go(page, "关于我", "财务", "账目")
            await expect(page.locator("#book .totals")).to_contain_text("可能记重了")
            await page.click("#book >> text=可能和另一笔是同一笔")
            await page.locator("#sheet").get_by_role("button", name=re.compile(answer)).click()
            await expect(page.locator("#book .big")).to_have_text(spent)
            await expect(page.locator("#book .totals")).not_to_contain_text("可能记重了")


async def test_told_in_the_chat_and_there_beside_it(serve, open_page, domains):
    entry = {"amount": "18", "kind": "spent", "category": "餐饮", "text": "咖啡"}
    entry["day"] = "2026-12-23"
    model = FakeModel(Says("", call("save_entries", {"entries": [entry]})), Says("记好了。"))
    async with serve(model, domains) as device, open_page(device) as page:
        await go(page, "关于我", "财务", "账目")
        await expect(page.locator("#book")).to_contain_text("这个月还没有记账")
        await say(page, "咖啡 18")
        await expect(page.locator("#book .big")).to_have_text("18元")
        await expect(page.locator(".assistant .answer")).to_have_text("记好了。")


# --- what is remembered ---


async def test_a_few_sentences_and_the_sides_of_a_life(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.money(db)
        life.known(db)
        async with open_page(device) as page:
            await go(page, "关于我")
            about = page.locator("#about")
            await expect(about.locator(".sentence")).to_have_count(4)
            await expect(about.locator(".area h2")).to_have_text(["财务", "身边的人", "健康"])
            await expect(about.locator(".area.money .big")).to_have_text("3,527.90元")
            await expect(about.locator(".area.people .big")).to_have_text("7天后是阿青的结婚纪念日")
            await expect(about.locator(".area.health")).to_contain_text("还有 1 条")
            await about.get_by_role("button", name="你想改成十一点半前睡").click()
            await expect(page.locator("#sheet .sources li")).to_have_text(
                ["想改成十一点半前睡今天说的：“这个月想十一点半前睡”", "每周跑步两次今天说的"]
            )
            await page.keyboard.press("Escape")
            # A sentence goes when what it was made of does.
            await about.get_by_role("link", name="全部记忆 11 条").click()
            await page.click("#memory >> text=在苏州做室内设计")
            await forget(page).click()
            await page.locator("#memory").get_by_role("link", name="关于我").click()
            await expect(about.locator(".sentence")).to_have_count(3)


async def test_what_is_known_by_its_side_and_struck_out(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.known(db)
        async with open_page(device) as page:
            await go(page, "关于我", "全部记忆")
            lines = page.locator("#memory .lines li")
            await expect(lines).to_have_count(11)
            await page.get_by_role("button", name="健康", exact=True).click()
            await expect(lines).to_have_count(4)
            await page.get_by_role("button", name="其他", exact=True).click()
            await expect(lines).to_have_count(3)
            await page.click("#memory >> text=不吃香菜")
            await expect(page.locator("#sheet")).to_contain_text("今天说的：“我不吃香菜的”")
            await forget(page).click()
            await expect(lines).to_have_count(2)
            await page.locator("#memory .told").get_by_role("button", name="撤销").click()
            await expect(lines).to_have_count(3)


async def test_a_note_is_put_elsewhere(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.known(db)
        async with open_page(device) as page:
            await go(page, "关于我", "健康")
            topic = page.locator("#topic")
            await expect(topic.locator("h1")).to_have_text("健康")
            await topic.get_by_role("button", name="去年体检血压正常").click()
            sheet = page.locator("#sheet")
            await sheet.get_by_role("button", name="放在：健康").click()
            await expect(sheet.locator(".place li")).to_have_text(
                ["财务", "健康在这里", "哪儿也不放"]
            )
            await expect(sheet.get_by_role("button", name="财务")).to_be_focused()
            await sheet.get_by_role("button", name="财务").click()
            await expect(topic.locator(".told")).to_contain_text("“去年体检血压正常”放到了“财务”")
            await expect(topic.locator(".lines li")).to_have_count(3)
            await topic.get_by_role("link", name="关于我").click()
            await page.locator("#about").get_by_role("link", name="财务").click()
            await expect(page.locator("#money")).to_contain_text("去年体检血压正常")


async def test_whose_day_comes_next_is_first(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device) as page:
            await go(page, "关于我", "身边的人")
            people = page.locator("#people")
            await expect(people.locator("h2")).to_have_text(["阿青老婆，也叫青青", "小周大学室友"])
            await page.click("#people >> text=生日 5月4日")
            await page.locator("#sheet").get_by_role("button", name="删掉这个日子").click()
            await expect(people.locator(".body")).not_to_contain_text("生日")
            await people.locator(".told").get_by_role("button", name="撤销").click()
            await expect(people.locator(".body")).to_contain_text("生日 5月4日")


async def test_the_days_of_the_user_are_with_what_is_known(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            life.people.set_day(session, life.someone(session), None, None, "生日", Yearly(3, 5))
        async with open_page(device) as page:
            await go(page, "关于我", "身边的人")
            await expect(page.locator("#people .body")).to_contain_text("还没有记下谁")
            await go(page, "关于我", "全部记忆")
            known = page.locator("#memory")
            await expect(known.locator(".lines li")).to_have_text(
                [re.compile("^生日 3月5日.*天后")]
            )
            await page.click("#memory >> text=生日 3月5日")
            await expect(page.locator("#sheet")).to_contain_text("你的生日：3月5日")
            await page.locator("#sheet").get_by_role("button", name="删掉这个日子").click()
            await expect(known.locator(".body")).to_contain_text("还没有记下什么")
            await known.locator(".told").get_by_role("button", name="撤销").click()
            await expect(known.locator(".lines li")).to_have_count(1)
            with db.begin() as session:
                notes.add(session, life.someone(session), None, "不吃香菜", said_at=clock.now())
            await page.reload()
            await expect(known.locator("h2")).to_have_text(["你的日子", "常聊到的", "记着的事"])


@pytest.mark.parametrize("viewport", [NARROW, {"width": 1280, "height": 720}])
async def test_who_is_new_gets_words_to_begin_with(serve, open_page, db, domains, viewport):
    async with serve(FakeModel(), domains) as device, open_page(device, viewport=viewport) as page:
        await go(page, "关于我")
        await expect(page.locator("#about")).to_contain_text("我还不太了解你")
        await page.get_by_role("button", name="最近想早点睡").click()
        await expect(page.locator("#text")).to_have_value("最近想早点睡")
        await expect(page.locator("#text")).to_be_focused()
        await expect(page.locator("#send")).to_be_enabled()
        # Nothing was sent, and what is being written is not written over.
        await expect(page.locator(".said")).to_have_count(0)
        await go(page, "关于我")
        await page.get_by_role("button", name="午饭 25").click()
        await expect(page.locator("#text")).to_have_value("最近想早点睡")


async def test_with_little_known_it_is_listed(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        async with open_page(device) as page:
            await go(page, "关于我")
            await expect(page.locator("#about h2").first).to_have_text("刚记下的")
            await expect(page.locator("#about .lines li")).to_have_count(3)


# --- getting around ---


async def test_one_page_at_a_time_on_a_narrow_screen(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        for number in range(12):
            await device.ask(f"第{number}句\n\n\n\n")
        async with open_page(device, viewport=NARROW) as page:
            await expect(page.locator("#side")).to_be_hidden()
            await expect(page.locator("#open-account")).to_be_visible()
            scroll = page.locator("#scroll")
            await scroll.evaluate("e => e.scrollTo(0, 300)")
            await go(page, "关于我", "全部记忆")
            await expect(page.locator("#chat")).to_be_hidden()
            await page.click("#memory >> text=不吃香菜")
            await expect(page.locator("#sheet")).to_be_visible()
            await page.go_back()
            await expect(page.locator("#sheet")).to_be_hidden()
            await expect(page.locator("#about h1")).to_be_focused()
            await page.go_back()
            await expect(page.locator("#text")).to_be_visible()
            assert await scroll.evaluate("e => e.scrollTop") == 300
            # Who was at the end sees what was said meanwhile.
            await page.click("#to-end")
            await go(page, "提醒")
            await device.ask("最后一句")
            await go(page, "对话")
            await expect(page.locator(".said").last).to_have_text("最后一句")
            await expect(page.locator(".answer").last).to_be_in_viewport()
            await go(page, "关于我", "全部记忆")
            await page.reload()
            await expect(page.locator("#memory")).to_contain_text("不吃香菜")
            await page.set_viewport_size({"width": 1000, "height": 700})
            await expect(page.locator("#text")).to_be_hidden()
            # Only with much room both are there, and the chat has all of it when it is meant.
            await page.set_viewport_size({"width": 1300, "height": 700})
            await expect(page.locator("#text")).to_be_visible()
            await expect(page.locator("#memory")).to_be_visible()
            await expect(page.locator(".answer").last).to_be_in_viewport()
            await go(page, "对话")
            await expect(page.locator("#side")).to_be_hidden()


async def test_the_chat_stays_at_its_end_beside_a_page(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.reminders(db)
        for number in range(12):
            await device.ask(f"第{number}句，说得长一点，好让它在窄的地方占两行。" * 3)
        async with open_page(device, viewport={"width": 1300, "height": 600}) as page:
            end = page.locator(".answer").last
            await expect(end).to_be_in_viewport()
            for name in ("提醒", "关于我", "对话", "关于我"):
                await go(page, name)
                await expect(end).to_be_in_viewport()
                await expect(page.locator("#to-end")).to_be_hidden()
            await device.ask("最后一句")
            await expect(page.locator(".said").last).to_have_text("最后一句")
            await expect(page.locator(".answer").last).to_be_in_viewport()
            # And a page is found where it was left, also after the chat was in front.
            content = page.locator("#reminders .content")
            await go(page, "提醒")
            await expect(content).to_be_visible()
            await content.evaluate("e => e.scrollTo(0, 80)")
            await go(page, "对话")
            await expect(content).to_be_hidden()
            await go(page, "提醒")
            await expect(content).to_be_visible()
            assert await content.evaluate("e => e.scrollTop") == 80


async def test_what_is_in_doubt_is_not_told_as_a_fact(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.known(db)
        with db.begin() as session:
            [one] = session.scalars(select(Note).where(Note.text == "对芒果过敏"))
            one.doubted_at = clock.now()
            [run] = session.scalars(select(Note).where(Note.text == "每周跑步两次"))
            run.idea = True
        async with open_page(device) as page:
            await go(page, "关于我")
            health = page.locator(".area.health")
            await expect(health.locator("li")).to_have_text(
                ["去年体检血压正常", "每周跑步两次", "想改成十一点半前睡"]
            )
            await expect(health).to_contain_text("还有 1 条")
            await health.get_by_role("link").click()
            await expect(page.locator("#topic h1")).to_be_focused()
            await expect(page.locator("#topic")).to_contain_text("可能已经变了")
            await expect(page.locator("#topic")).to_contain_text("随口说的，没定")
            await page.click("#topic >> text=对芒果过敏")
            await page.locator("#sheet").get_by_role("button", name="还是这样").click()
            await expect(page.locator("#topic .told")).to_contain_text("还是这样：对芒果过敏")
            await expect(page.locator("#topic .body")).not_to_contain_text("可能已经变了")
            await page.click("#topic >> .lines >> text=对芒果过敏")
            await expect(forget(page)).to_be_visible()
            await expect(
                page.locator("#sheet").get_by_role("button", name="还是这样")
            ).to_have_count(0)


async def test_without_a_connection_the_pages_stay(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        port = device.http.base_url.port
        life.memory(db)
        opened = open_page(device)
        page = await opened.__aenter__()
        await go(page, "关于我", "全部记忆")
        await page.click("#memory >> text=不吃香菜")
    await forget(page).click()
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
            await go(page, "提醒")
            await expect(page.locator("#reminders .open")).to_contain_text("<img src=x")
            await go(page, "关于我", "财务", "账目")
            await expect(page.locator("#book .open")).to_contain_text("<b>饭</b>")
            await expect(page.locator("#side img, #side b")).to_have_count(0)
