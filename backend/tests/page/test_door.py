"""Signing in and up, the account, and what belongs to whom."""

import pytest

from app.accounts import service
from tests.conftest import FakeModel
from tests.page.screen import PASSWORD, enter, expect, say, sign_out

pytestmark = pytest.mark.anyio


async def test_unsent_messages_stay_with_their_account(serve, open_page, db):
    async with serve(FakeModel()) as device, open_page(device) as page:
        with db.begin() as session:
            key = f"unsent {service.find(session, '小林').id}"
        await page.evaluate(
            "key => localStorage.setItem(key, JSON.stringify([{client_id:"
            " '00000000-0000-4000-8000-000000000001', text: '小林的话'}]))",
            key,
        )
        await page.fill("#text", "写了一半")
        await sign_out(page)
        await page.click("#switch")
        await enter(page, "小周")
        await expect(page.locator("#text")).to_have_value("")
        await say(page, "我是小周")
        await expect(page.locator("article")).to_have_text(["我是小周", "好的。"])
        # It may have been sent before the sign-out, and then to whom it belongs.
        said = [m["text"] for m in (await device.chat())["messages"]]
        assert said in ([], ["小林的话"], ["小林的话", "好的。"])


async def test_an_old_tab_becomes_the_account_that_is_signed_in_now(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        lin = (await (await page.context.request.get(f"{page.url}api/me")).json())["id"]

        async def nothing_heard(route):
            asks = route.request.method == "GET" and route.request.headers.get("x-account") == lin
            await (route.abort() if asks else route.fallback())

        # As another tab does it. This one hears nothing of it before something is sent.
        await page.route("**/api/**", nothing_heard)
        zhou = {"name": "小周", "password": PASSWORD}
        assert (await page.context.request.post(f"{page.url}api/sign-up", data=zhou)).ok
        await say(page, "小林的话")
        await expect(page.locator("article")).to_have_count(0)
        await page.click("#open-account")
        await expect(page.locator("#who")).to_have_text("小周")
        assert (await device.chat())["messages"] == []
        # Nor is it lost: it goes out when its account is back.
        await page.click("#sign-out")
        await enter(page, "小林")
        await expect(page.locator("article")).to_have_text(["小林的话", "好的。"])


async def test_signing_in_counts_for_every_tab(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        await sign_out(page)
        lin = {"name": "小林", "password": PASSWORD}
        assert (await page.context.request.post(f"{page.url}api/sign-in", data=lin)).ok
        await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        await expect(page.locator("#text")).to_be_visible()
        await expect(page.locator("#enter")).to_be_hidden()


async def test_signing_up_says_what_is_wrong(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        await sign_out(page)
        await enter(page, "小林", "wrong horse")
        await expect(page.locator("#enter-problem")).to_have_text("用户名或密码不对")
        await page.click("#switch")
        await expect(page.locator("#enter-problem")).to_be_empty()
        await enter(page, "小林")
        await expect(page.locator("#enter-problem")).to_have_text("这个用户名已经有人用了")
        await page.click("#enter .secret button")
        await expect(page.locator("#password")).to_have_attribute("type", "text")
        await enter(page, "小周")
        await expect(page.locator("#text")).to_be_visible()
        await page.click("#open-account")
        await expect(page.locator("#who")).to_have_text("小周")


async def test_a_phone_is_added_and_removed(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        await device.http.post("/api/sign-out")
        await page.click("#open-account")
        await expect(page.locator("#devices li")).to_have_count(1)
        await expect(page.locator("#code")).to_be_hidden()
        await page.click("#add-phone")
        code = await page.locator("#code strong").inner_text()
        body = {"code": code, "device_name": "旧手机"}
        token = (await device.http.post("/api/pair", json=body)).json()["token"]
        phone = {"Authorization": f"Bearer {token}"}
        assert (await device.http.get("/api/me", headers=phone)).status_code == 200
        await page.click("#close-account")
        await page.click("#open-account")
        await expect(page.locator("#code")).to_be_hidden()
        await expect(page.locator("#devices li").last).to_contain_text("手机：旧手机")
        await page.dblclick("#devices button")
        await expect(page.locator("#devices button")).to_have_text("确定移除")
        await page.click("#devices button")
        await expect(page.locator("#devices li")).to_have_count(1)
        assert (await device.http.get("/api/me", headers=phone)).status_code == 401


async def test_the_password_is_changed(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        await page.click("#open-account")
        await page.click("#open-change")
        await page.fill("#current", "wrong horse")
        await page.fill("#new", "another horse")
        await page.click("#change .main")
        await expect(page.locator("#account-problem")).to_have_text("现在的密码不对")
        await page.fill("#current", PASSWORD)
        await page.click("#change .secret button")
        await page.click("#change .main")
        await expect(page.locator("#account")).to_be_hidden()
        await expect(page.locator("#current")).to_have_attribute("type", "password")
        await sign_out(page)
        await enter(page, "小林", "another horse")
        await expect(page.locator("#text")).to_be_visible()


async def test_signing_out_without_a_connection_is_not_pretended(serve, open_page):
    async with serve(FakeModel()) as device:
        opened = open_page(device)
        page = await opened.__aenter__()
        await page.click("#open-account")
    await page.click("#sign-out")
    await expect(page.locator("#account-problem")).to_contain_text("连不上服务器")
    await expect(page.locator("#enter")).to_be_hidden()
    await opened.__aexit__(None, None, None)
