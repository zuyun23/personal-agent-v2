"""Plans: seen wherever they belong, and moved on with a hand."""

import pytest

from app.core import clock
from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.plans import domain as plans
from tests.conftest import FakeModel, Says, call
from tests.page import life
from tests.page.screen import expect, go, say

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def one_o_clock():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return [memory.domain(), money.domain(), plans.domain({"money": money.gauges})]


def rows(page, where):
    return page.locator(f"#{where} .plans li")


def sheet(page):
    return page.locator("#sheet")


def told(page):
    return page.locator(".told:visible")


async def test_said_in_the_chat_and_there(serve, open_page, domains):
    plan = {
        "name": "存够三万",
        "topic": "财务",
        "until": "2027-05-31",
        "target": 30000,
        "unit": "元",
    }
    model = FakeModel(Says("", call("save_plan", plan)), Says("定好了，算到5月31日。"))
    async with serve(model, domains) as device, open_page(device) as page:
        await go(page, "关于我")
        await page.locator("#about").get_by_role("button", name="明年六月前存三万").click()
        await expect(page.locator("#text")).to_have_value("明年六月前存三万")
        await say(page, "我要在明年六月前存够三万")
        words = "存够三万 目标 30,000 元 还没说现在是多少"
        await expect(rows(page, "about")).to_have_text([words])
        await expect(page.locator("#about").get_by_role("button", name="每周跑三次")).to_have_count(
            0
        )
        # No bar where nothing is known.
        await expect(page.locator("#about .plan .track")).to_have_count(0)
        # Taken back in the chat, it is gone here.
        await page.locator(".assistant .receipts").get_by_role("button", name="撤销").click()
        await expect(rows(page, "about")).to_have_count(0)


async def test_each_in_its_place(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.plans(db)
        async with open_page(device) as page:
            await go(page, "关于我")
            # The nearest first, and no more than a few.
            await expect(rows(page, "about")).to_have_text(
                [
                    "去日本 12,500 / 30,000 元 每月约 3,400 元，到2027年5月31日",
                    "存钱买相机 4,200 / 9,000 元 每月约 590 元，到2027年8月31日",
                    "减到 65 公斤 69.5 → 65 公斤 还差 4.5 公斤",
                    "每周跑三次 这周 2 / 3 次 上周 2 次",
                ]
            )
            bar = page.locator("#about .plan .bar").first
            assert await bar.evaluate("bar => bar.style.width.slice(0, 5)") == "41.66"
            # The dots say nothing that is not there in words.
            week = page.locator("#about .week")
            await expect(week).to_have_attribute("aria-hidden", "true")
            await expect(week.locator(".done")).to_have_count(2)
            await expect(page.locator(".area.health")).to_contain_text("2 个计划")
            await page.locator("#about").get_by_role("link", name="健康").click()
            await expect(rows(page, "topic")).to_have_count(2)
            await go(page, "关于我", "财务")
            await expect(rows(page, "money")).to_have_count(2)
            await expect(page.locator("#money")).to_contain_text(
                "有期限的 2 个，合起来每月约要存 3,990 元"
            )
            await go(page, "关于我", "全部计划 5 个")
            await expect(rows(page, "plans")).to_have_count(5)


async def test_moved_on(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.plans(db)
        async with open_page(device) as page:
            await go(page, "关于我", "全部计划")

            async def look(name):
                await page.locator("#plans .lines").get_by_role("button", name=name).click()

            await look("减到 65")
            await expect(sheet(page).get_by_role("button", name="记下")).to_be_disabled()
            await sheet(page).get_by_label("现在多少公斤").fill("68.80")
            await page.keyboard.press("Enter")
            await expect(told(page)).to_contain_text("减到 65 公斤：69.5 → 68.8 公斤")
            await expect(rows(page, "plans").nth(2)).to_contain_text("68.8 → 65 公斤")
            await told(page).get_by_role("button", name="撤销").click()
            await expect(rows(page, "plans").nth(2)).to_contain_text("69.5 → 65 公斤")

            await look("每周跑")
            await sheet(page).get_by_role("button", name="今天做了").click()
            await expect(rows(page, "plans").nth(3)).to_contain_text("这周 3 / 3 次 这周够了")
            await look("每周跑")
            await expect(sheet(page).get_by_role("button", name="今天记过了")).to_be_disabled()
            await sheet(page).get_by_role("button", name="去掉昨天记的").click()
            await expect(rows(page, "plans").nth(3)).to_contain_text("这周 2 / 3 次")

            # One step after the other, without opening it again.
            await look("考驾照")
            await sheet(page).get_by_label("科目二").check()
            await sheet(page).get_by_label("科目三").check()
            await expect(sheet(page).get_by_label("科目三")).to_be_focused()
            await sheet(page).get_by_label("科目一").uncheck()
            await expect(sheet(page).get_by_label("科目一")).to_be_enabled()
            await page.keyboard.press("Escape")
            await expect(rows(page, "plans").nth(4)).to_have_text("考驾照 2 / 4 步 下一步：科目一")

            # What the money is stands in one place only.
            await look("去日本")
            await expect(sheet(page).get_by_role("textbox")).to_have_count(0)
            await sheet(page).get_by_role("link", name="去财务改余额").click()
            await expect(page.locator("#money")).to_be_visible()
            await expect(sheet(page)).to_be_hidden()


async def test_changed_ended_and_begun_again(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.plans(db)
        async with open_page(device) as page:
            await go(page, "关于我", "全部计划")
            await page.locator("#plans .lines").get_by_role("button", name="存钱买相机").click()
            await sheet(page).get_by_role("button", name="改一改").click()
            await sheet(page).get_by_label("名字").fill("买镜头")
            await sheet(page).get_by_label("到多少元算做到").fill("一万")
            await expect(sheet(page).get_by_role("button", name="保存")).to_be_disabled()
            await sheet(page).get_by_label("到多少元算做到").fill("10,000")
            await sheet(page).get_by_label("期限").fill("")
            await sheet(page).get_by_text("不归类").click()
            await sheet(page).get_by_role("button", name="保存").click()
            await expect(told(page)).to_contain_text(
                "改叫“买镜头”，没有期限了，目标 9,000 → 10,000"
            )
            lens = page.locator("#plans .lines").get_by_role("button", name="买镜头")
            await expect(lens).to_have_text("买镜头 4,200 / 10,000 元 还差 5,800 元")
            # Counted in money, it stays with the money.
            await go(page, "关于我", "财务")
            await expect(rows(page, "money")).to_have_count(2)
            await go(page, "关于我", "全部计划")
            await lens.click()
            await sheet(page).get_by_role("button", name="做到了").click()
            await expect(rows(page, "plans")).to_have_count(4)
            over = page.locator("#plans .lines").get_by_role("button", name="买镜头")
            await expect(over).to_contain_text("做到了，今天")
            await over.click()
            await sheet(page).get_by_role("button", name="重新开始").click()
            await expect(rows(page, "plans")).to_have_count(5)
            await expect(page.get_by_role("heading", name="结束的")).to_have_count(0)


async def test_what_cannot_be_is_said(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.plans(db)
        async with open_page(device) as page:
            await go(page, "关于我", "全部计划")
            await page.locator("#plans .lines").get_by_role("button", name="考驾照").click()
            await page.route("**/api/plans/steps/*", lambda route: route.abort())
            # Not `check`: it goes back to what it was.
            await sheet(page).get_by_label("科目二").click()
            await expect(sheet(page)).to_contain_text("没等到服务器回应")
            await expect(sheet(page).get_by_label("科目二")).not_to_be_checked()
            await page.keyboard.press("Escape")
            await page.locator("#plans .lines").get_by_role("button", name="每周跑").click()
            with db.begin() as session:
                run = life.planning.look(session, life.someone(session), life.TODAY, {})[3].plan
                life.told(session, run)
            await sheet(page).get_by_role("button", name="今天做了").click()
            await expect(sheet(page)).to_contain_text("12月23日已经记过了，一天算一次")
