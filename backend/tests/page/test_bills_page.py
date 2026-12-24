"""Bills on the page: taking one in, looking it over, taking it out again."""

import pytest

from app.core import clock
from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.plans import domain as plans
from tests.bill_samples import wechat, wechat_csv, zipped
from tests.conftest import FakeModel
from tests.page import life
from tests.page.screen import expect, go

pytestmark = pytest.mark.anyio
ROWS = [
    wechat("2026-11-20 12:10:00", "街角小店", "18.00", item="红烧牛肉面"),
    wechat("2026-11-21 12:10:00", "街角小店", "22.00"),
    wechat("2026-11-21 19:00:00", "老街面馆", "36.00"),
    wechat("2026-11-22 09:00:00", "某银行(9876)", "500.00", "/", type="零钱提现"),
]


@pytest.fixture(autouse=True)
def december():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return [memory.domain(), money.domain(), plans.domain({"money": money.gauges})]


def file(content, name="微信支付账单.zip"):
    return {"name": name, "mimeType": "application/octet-stream", "buffer": content}


async def test_from_an_empty_book_to_a_full_one_and_back(serve, open_page, domains):
    async with serve(FakeModel(), domains) as device, open_page(device) as page:
        await go(page, "关于我", "财务", "账目")
        sheet, told = page.locator("#sheet"), page.locator("#book .told")
        await page.locator("#book .body > .buttons button").click()
        await sheet.get_by_text("怎么从微信导出").click()
        await expect(sheet).to_contain_text("用于个人对账")

        await sheet.locator("input[type=file]").set_input_files(file(b"%PDF-1.7", "证明.pdf"))
        await expect(sheet.get_by_label("解压密码")).to_be_hidden()
        await sheet.get_by_role("button", name="导入", exact=True).click()
        await expect(sheet.locator(".problem")).to_contain_text("要选“用于个人对账”")
        await sheet.locator("input[type=file]").set_input_files(file(zipped(wechat_csv(ROWS))))
        await expect(sheet.locator(".file")).to_have_text("微信支付账单.zip")
        await sheet.get_by_label("解压密码").fill("1")
        await page.keyboard.press("Enter")
        await expect(sheet.locator(".problem")).to_have_text("密码不对")
        await sheet.get_by_label("解压密码").fill("123456")
        await page.keyboard.press("Enter")

        # It leads to the month of the bill, and says what was left out.
        await expect(sheet).to_be_hidden()
        await expect(told).to_contain_text("新记 3 笔。没有记 1 笔：自己账户之间转的 1 笔")
        await expect(page.locator("#book .months strong")).to_have_text("11月")
        await expect(page.locator("#book .big")).to_have_text("76元")
        await told.get_by_role("button", name="撤销").click()
        await expect(sheet).to_contain_text("会从账本里去掉 3 笔")
        await sheet.get_by_role("button", name="撤销这次导入").click()
        await expect(page.locator("#book")).to_contain_text("这个月还没有记账")


async def test_a_whole_shop_and_only_one_category(serve, open_page, domains):
    async with serve(FakeModel(), domains) as device, open_page(device) as page:
        await device.http.post("/api/money/bills", content=wechat_csv(ROWS))
        await go(page, "关于我", "财务", "账目")
        await page.get_by_role("button", name="上个月").click()
        await page.locator("#book .bars button", has_text="未分类").click()
        await expect(page.locator("#book .only")).to_contain_text("只看未分类，2 笔")
        await expect(page.locator("#book .open")).to_have_count(2)
        await page.locator("#book .open").last.click()
        sheet = page.locator("#sheet")
        await expect(sheet).to_contain_text("账单上写着：红烧牛肉面")
        await expect(sheet).to_contain_text("来自微信账单（11月1日到11月30日）")
        everywhere = sheet.get_by_role("button", name="付给街角小店的都算")
        await expect(everywhere).to_be_hidden()
        await sheet.get_by_text("餐饮", exact=True).click()
        await expect(everywhere).to_have_text("付给街角小店的都算餐饮")
        await everywhere.click()
        await expect(page.locator("#book .told")).to_contain_text("付给街角小店的 2 笔都算餐饮")
        # Nothing is left of what was looked at.
        await expect(page.locator("#book .only")).to_have_count(0)
        await expect(page.locator("#book .open")).to_have_count(3)


async def test_a_bill_is_taken_out_with_what_the_user_decides(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device, open_page(device) as page:
        with db.begin() as session:
            life.say(session, "吃面", 36, day=life.date(2026, 11, 21))
        await device.http.post("/api/money/bills", content=wechat_csv(ROWS))
        book = (await device.http.get("/api/money?month=2026-11")).json()
        for entry in book["entries"]:
            if entry["payee"] == "街角小店":
                new = {"text": f"{entry['cents']} 分的面"}
                await device.http.patch(f"/api/money/entries/{entry['id']}", json=new)
        await go(page, "关于我", "财务", "账目")
        await page.get_by_role("button", name="上个月").click()
        await page.get_by_role("button", name="导入记录").click()
        sheet = page.locator("#sheet")
        await expect(sheet.locator(".open")).to_contain_text("4 笔 · 3 笔在账本里")
        await sheet.locator(".open").click()
        await expect(page.locator("#sheet-name")).to_have_text("撤销这次导入")
        await expect(sheet).to_contain_text("1 笔你自己说过，会变回你说的样子")
        await expect(sheet).to_contain_text("还有 2 笔你后来改过，会留下")
        await sheet.get_by_label("2200 分的面").check()
        await sheet.get_by_role("button", name="撤销这次导入").click()
        await expect(page.locator("#book .told")).to_contain_text("已撤销")
        await expect(page.locator("#book .open")).to_have_count(2)
        await expect(page.locator("#book .big")).to_have_text("54元")
        await expect(page.get_by_role("button", name="导入记录")).to_have_count(0)


async def test_the_answer_got_lost(serve, open_page, domains):
    async with serve(FakeModel(), domains) as device, open_page(device) as page:
        await go(page, "关于我", "财务", "账目")
        await page.route("**/api/money/bills", lambda route: route.abort())
        await page.locator("#book").get_by_role("button", name="导入账单").click()
        sheet = page.locator("#sheet")
        await sheet.locator("input[type=file]").set_input_files(file(wechat_csv(ROWS), "账单.csv"))
        await sheet.get_by_role("button", name="导入", exact=True).click()
        await expect(sheet.locator(".problem")).to_contain_text("再导一次也不会重复记")
