"""How things stand with money: the figures, the two charts, and the way into the book."""

from datetime import date, timedelta

import pytest

from app.core import clock
from app.domains.memory import domain as memory
from app.domains.money import balances
from app.domains.money import domain as money
from app.domains.plans import domain as plans
from tests.bill_samples import alipay, alipay_csv, wechat, wechat_csv
from tests.conftest import FakeModel, Says, call
from tests.page import life
from tests.page.screen import expect, go, say

pytestmark = pytest.mark.anyio
NARROW = {"width": 360, "height": 780}


@pytest.fixture(autouse=True)
def one_o_clock():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return [memory.domain(), money.domain(), plans.domain({"money": money.gauges})]


def held(db, *places):
    with db.begin() as session:
        user = life.someone(session)
        for name, amount, owed, ago in places:
            day = life.TODAY - timedelta(days=ago)
            more = {"name": name, "cents": round(amount * 100), "owed": owed, "day": day}
            balances.tell(session, user, None, life.TODAY, **more)


def months(db):
    """Two dinners a month since September, and what came in."""
    with db.begin() as session:
        for month, dinner in ((9, 700), (10, 800), (11, 900), (12, 650.5)):
            life.say(session, "工资", 9000, None, "earned", date(2026, month, 10))
            life.say(session, "房租", 3000, "住房", day=date(2026, month, 5))
            life.say(session, "请客", dinner, day=date(2026, month, 20))


def figures(page):
    return page.locator("#money .figures li")


async def test_from_nothing_to_a_first_figure(serve, open_page, domains):
    place = {"name": "招商卡", "amount": "32000", "owed": False}
    model = FakeModel(Says("", call("save_balances", {"places": [place]})), Says("记下了。"))
    async with serve(model, domains) as device, open_page(device) as page:
        await go(page, "关于我", "财务")
        await expect(page.locator("#money")).to_contain_text("还没有记过账")
        await expect(figures(page)).to_have_count(0)
        await expect(page.locator("#money .card")).to_have_count(0)
        # It is put into the message box, not sent.
        await page.locator("#money").get_by_role("button", name="招商卡里有 32000").click()
        await expect(page.locator("#text")).to_have_value("招商卡里有 32000")
        await say(page, "招商卡里有 32000")
        await expect(figures(page)).to_have_text(["现在有32,000元今天说的"])
        await expect(page.locator(".assistant .answer")).to_have_text("记下了。")


async def test_how_things_stand(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        months(db)
        held(db, ("招商卡", 32000, False, 40), ("余额宝", 512.3, False, 0), ("花呗", 1800, True, 0))
        async with open_page(device) as page:
            await go(page, "关于我")
            card = page.locator(".area.money")
            await expect(card.locator(".big")).to_have_text("3,650.50元")
            await expect(card).to_contain_text("比11月同期少 249.50")
            await expect(card).to_contain_text("现在有 32,512.30 元 · 欠 1,800 元")
            await page.locator("#about").get_by_role("link", name="财务").click()
            # The book was begun in September: that month may lack its beginning.
            await expect(figures(page)).to_have_text(
                [
                    "现在有32,512.30元11月13日说的，可能变了",
                    "欠着1,800元今天说的",
                    "这个月花掉3,650.50元比11月同期少 249.50",
                    "平均每月剩下5,150元收入 9,000，花掉 3,850按10月、11月的账",
                ]
            )


async def test_nothing_told_of_what_there_is(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.money(db)
        with db.begin() as session:
            life.say(session, "书", 50, "学习", day=date(2026, 10, 20))
        async with open_page(device) as page:
            await go(page, "关于我", "财务")
            hint = figures(page).first
            await expect(hint).to_contain_text("现在有多少")
            await hint.get_by_role("button").click()
            await expect(page.locator("#text")).to_have_value("招商卡里有 32000")
            # One month before is no average, and without an income nothing is left of it.
            await expect(figures(page).last).to_contain_text("11月花掉88元说了收入，就能看到剩多少")


async def test_along_the_line_and_from_month_to_month(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        months(db)
        async with open_page(device) as page:
            await go(page, "关于我", "财务")
            day = page.get_by_label("看到哪一天")
            readout = page.locator("#money .readout")
            # Today is not over.
            await expect(readout.first).to_have_text("到 22 日12月 3,65111月 3,900")
            await day.focus()
            for _ in range(3):
                await page.keyboard.press("ArrowLeft")
            await expect(readout.first).to_have_text("到 19 日12月 3,00011月 3,000")
            await expect(day).to_have_attribute(
                "aria-valuetext", "到19日，12月花了3,000元，11月花了3,000元"
            )
            # This month is not over: there is only the other one.
            await page.keyboard.press("End")
            await expect(readout.first).to_have_text("到 30 日11月 3,900")

            await expect(readout.last).to_have_text("11月花掉 3,900收入 9,000剩下 5,100")
            october = page.locator("#money").get_by_role("button", name="10月：花掉 3,800 元")
            await october.press("Enter")
            await expect(readout.last).to_have_text("10月花掉 3,800收入 9,000剩下 5,200")
            await expect(october).to_be_focused()
            await expect(october).to_have_attribute("aria-pressed", "true")
            # And the day that was looked at is still there.
            await expect(readout.first).to_have_text("到 30 日11月 3,900")


async def test_into_the_book_and_back(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        months(db)
        async with open_page(device, viewport=NARROW) as page:
            await go(page, "关于我", "财务")
            sides = page.locator("#money").get_by_role("navigation", name="财务")
            await expect(sides.locator("[aria-current]")).to_have_text("总览")
            await expect(sides.locator("[aria-current]")).to_be_focused()
            await page.locator("#money").get_by_role("button", name="9月：").click()
            await page.locator("#money").get_by_role("button", name="9月的账目").click()
            book = page.locator("#book")
            await expect(book.locator(".months strong")).to_have_text("9月")
            await expect(book.locator(".big")).to_have_text("3,700元")
            await expect(book.locator("[aria-current]")).to_be_focused()
            await book.get_by_role("link", name="总览").click()
            # Where it was left.
            await expect(page.locator("#money .readout").last).to_contain_text("9月")
            where = "e => e.scrollTop"
            assert await page.locator("#money .content").evaluate(where) > 0
            await page.locator("#money .bars button", has_text="餐饮").click()
            await expect(book.locator(".months strong")).to_have_text("12月")
            await expect(book.locator(".only")).to_contain_text("只看餐饮，1 笔")
            await expect(book.locator(".open")).to_have_count(1)
            # Another month begins at its top, wherever this one was left.
            await book.get_by_role("button", name="看全部").click()
            await book.locator(".content").evaluate("e => e.scrollTo(0, 60)")
            await book.get_by_role("link", name="总览").click()
            await page.locator("#money").get_by_role("button", name="9月的账目").click()
            await expect(book.locator(".months strong")).to_have_text("9月")
            assert await book.locator(".content").evaluate(where) == 0
            # And who leaves and comes back begins at the top, too.
            await go(page, "关于我", "财务")
            await expect(figures(page).first).to_be_visible()
            assert await page.locator("#money .content").evaluate(where) == 0


async def test_what_is_out_of_sight_makes_nothing_small(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        months(db)
        with db.begin() as session:
            life.say(session, "首付", 300000, "住房", day=date(2026, 2, 5))
        for width, high in ((360, True), (1000, False)):
            viewport = {"width": width, "height": 780}
            async with open_page(device, viewport=viewport) as page:
                await go(page, "关于我", "财务")
                rod = page.locator("#money .pillar").last.locator(".rod.earned")
                await expect(rod).to_be_visible()
                assert (await rod.evaluate("e => e.clientHeight") > 50) is high
                top = page.locator("#money .months-chart .across:visible").last
                await expect(top).to_have_text("1万" if high else "30万")


async def test_what_there_is_is_put_right(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        held(db, ("招商卡", 32000, False, 9), ("花呗", 1800, True, 9))
        async with open_page(device) as page:
            await go(page, "关于我", "财务")
            await figures(page).last.get_by_role("button").click()
            sheet, told = page.locator("#sheet"), page.locator("#money .told")
            await expect(sheet.locator(".lines li")).to_have_text(
                ["招商卡12月14日说的32,000", "花呗12月14日说的欠 1,800"]
            )
            await sheet.get_by_role("button", name="花呗").click()
            amount = sheet.get_by_label("现在欠多少元")
            await amount.fill("一千")
            await expect(sheet.get_by_role("button", name="保存")).to_be_disabled()
            await amount.fill("0")
            await page.keyboard.press("Enter")
            await expect(figures(page).last).to_have_text("欠着0元今天说的")
            await told.get_by_role("button", name="撤销").click()
            await expect(figures(page).last).to_have_text("欠着1,800元12月14日说的")

            # The same as before is news too: it still holds today.
            await figures(page).first.get_by_role("button").click()
            await sheet.get_by_role("button", name="招商卡").click()
            await sheet.get_by_role("button", name="保存").click()
            await expect(told).to_contain_text("招商卡有 32,000.00 元")
            await expect(figures(page).first).to_have_text("现在有32,000元今天说的")

            await figures(page).last.get_by_role("button").click()
            await sheet.get_by_role("button", name="花呗").click()
            await sheet.get_by_role("button", name="不用再记").click()
            await expect(figures(page)).to_have_count(1)
            await told.get_by_role("button", name="撤销").click()
            await expect(figures(page)).to_have_count(2)


async def test_a_month_without_one_of_its_bills(serve, open_page, domains):
    async with serve(FakeModel(), domains) as device, open_page(device) as page:
        days = [f"2026-{month:02d}-{day:02d}" for month in range(8, 12) for day in (3, 12, 21, 29)]
        one = [wechat(f"{day} 12:00:00", "老街面馆", "20.00", item="面") for day in days]
        two = [alipay(f"{day} 13:00:00", "青禾超市", "50.00", item="菜") for day in days[5:]]
        for bill in (
            wechat_csv(one, first="2026-08-01", last="2026-12-01"),
            alipay_csv(two, first="2026-09-10", last="2026-11-30"),
        ):
            assert (await device.http.post("/api/money/bills", content=bill)).is_success
        await go(page, "关于我", "财务")
        # There is nothing of this month yet: it goes on with the last one there is.
        await expect(figures(page).nth(1)).to_contain_text("11月花掉280元")
        await expect(figures(page).last).to_contain_text("按10月、11月的账")
        for name, why in (("8月", "缺 8月的支付宝账单"), ("9月", "缺 9月1日到9日的支付宝账单")):
            month = page.locator("#money").get_by_role("button", name=f"{name}：花掉")
            await expect(month).to_have_class("pillar pale")
            await month.click()
            await expect(page.locator("#money .card").last).to_contain_text(why)
        await page.locator("#money .card").get_by_role("button", name="导入账单").click()
        await expect(page.locator("#sheet-name")).to_have_text("导入账单")


@pytest.mark.parametrize("width, shown", [(320, 6), (1000, 12)])
async def test_it_fits(serve, open_page, db, domains, width, shown):
    async with serve(FakeModel(), domains) as device:
        with db.begin() as session:
            for ago in range(14):
                day = life.TODAY - timedelta(days=30 * ago)
                life.say(session, "家具", 1234567.89, "购物", day=day)
                life.say(session, "奖金", 2345678.9, None, "earned", day)
                life.say(session, "晚饭", 88.8, day=day)
        held(db, ("招商卡", 98765432.1, False, 0), ("房贷", 1234567.89, True, 0))
        async with open_page(device, viewport={"width": width, "height": 800}) as page:
            await go(page, "关于我", "财务")
            await expect(page.locator("#money .pillar:visible")).to_have_count(shown)
            # The bars reach into the edge of their card, so that their words stand in line.
            wide = """e => [e, ...e.querySelectorAll("*")]
                .filter((one) => one.clientWidth && one.scrollWidth > one.clientWidth + 1)
                .filter((one) => !one.querySelector(".bars"))
                .map((one) => one.className || one.tagName)"""
            assert await page.locator("#money .content").evaluate(wide) == []
