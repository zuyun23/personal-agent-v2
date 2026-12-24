"""Pictures sent from the page: chosen, pasted or dropped, and what happens when that fails."""

import asyncio
import base64

import pytest

from app.chat import domain as chat
from app.domains.memory import domain as memory
from app.domains.money import domain as money
from app.domains.plans import domain as plans
from tests.conftest import FakeModel, Says
from tests.page.screen import expect, say
from tests.test_pictures import drawn

pytestmark = pytest.mark.anyio

# As the browser gets them from the clipboard and the mouse. `words` lie beside the picture.
GIVE = """([kind, target, picture, words]) => {
  const bytes = Uint8Array.from(atob(picture), (c) => c.charCodeAt(0));
  const data = new DataTransfer();
  data.items.add(new File([bytes], "shot.png", { type: "image/png" }));
  if (words) data.setData("text/plain", words);
  const about = { bubbles: true, cancelable: true, clipboardData: data, dataTransfer: data };
  const event = new (kind === "paste" ? ClipboardEvent : DragEvent)(kind, about);
  document.querySelector(target).dispatchEvent(event);
  return event.defaultPrevented;
}"""


def file(name="photo.png", size=(300, 200), **more):
    return {"name": name, "mimeType": "image/png", "buffer": drawn(size, **more)}


def pixels(size=(30, 20)):
    return base64.b64encode(drawn(size)).decode()


async def kept(device):
    """The question and its answer. The answer is seen a moment before it is kept."""
    while len(messages := (await device.chat())["messages"]) < 2:
        await asyncio.sleep(0.02)
    return messages


async def test_chosen_seen_and_sent(serve, open_page):
    model = FakeModel(Says("两张图。"))
    async with serve(model, [chat.domain()]) as device, open_page(device) as page:
        await expect(page.locator("#send")).to_be_disabled()
        await page.set_input_files("#file", [file(), file(size=(3000, 2400)), file("c.png")])
        await expect(page.locator("#chosen canvas")).to_have_count(3)
        await page.get_by_role("button", name="不发这张图").first.click()
        await expect(page.locator("#chosen canvas")).to_have_count(2)
        await page.click("#send")
        await expect(page.locator(".assistant .answer")).to_have_text("两张图。")
        await expect(page.locator("#chosen li")).to_have_count(0)
        [question, _] = await kept(device)
        # Large enough to be read, and no larger.
        sizes = [(p["width"], p["height"]) for p in question["pictures"]]
        assert sizes == [(1500, 1200), (300, 200)] and question["text"] == ""
        await expect(page.locator(".user img")).to_have_count(2)
        await say(page, "谢谢")
        await expect(page.locator(".answer")).to_have_count(2)
        assert (await device.chat())["messages"][2]["pictures"] == []


async def test_pasted_and_dropped(serve, open_page):
    async with serve(FakeModel(), [chat.domain()]) as device, open_page(device) as page:
        assert await page.evaluate(GIVE, ["paste", "#text", pixels(), ""])
        await expect(page.locator("#chosen canvas")).to_have_count(1)
        # From a document both come, and the words are meant.
        assert not await page.evaluate(GIVE, ["paste", "#text", pixels(), "表格里的字"])
        # Beside the field too, or the browser would open it in place of the page.
        assert await page.evaluate(GIVE, ["drop", "#rail", pixels(), ""])
        await expect(page.locator("#chosen canvas")).to_have_count(2)


async def test_too_many_and_what_is_none(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        none = {"name": "说明.pdf", "mimeType": "application/pdf", "buffer": b"%PDF"}
        await page.set_input_files("#file", none)
        await expect(page.locator("#say-problem")).to_contain_text("“说明.pdf”打不开")
        await page.set_input_files("#file", [file() for _ in range(5)])
        await expect(page.locator("#say-problem")).to_have_text("一条消息最多 4 张图片")
        await expect(page.locator("#chosen canvas")).to_have_count(4)


async def test_without_a_connection_nothing_is_lost(serve, open_page):
    async with serve(FakeModel(), [chat.domain()]) as device:
        port = device.http.base_url.port
        opened = open_page(device)
        page = await opened.__aenter__()
        await page.set_input_files("#file", file())
        await page.fill("#text", "这是啥")
    await page.click("#send")
    await expect(page.locator("#say-problem")).to_contain_text("图片没有传上去")
    await expect(page.locator("#text")).to_have_value("这是啥")
    await expect(page.locator("#chosen canvas")).to_have_count(1)
    async with serve(FakeModel(Says("一片红。")), [chat.domain()], port=port) as device:
        await page.click("#send")
        await expect(page.locator(".assistant .answer")).to_have_text("一片红。")
        await expect(page.locator(".user img")).to_have_count(1)
        await opened.__aexit__(None, None, None)


async def test_what_the_server_does_not_take_waits_for_the_user(serve, open_page):
    model = FakeModel(Says("一片红。"))
    async with serve(model, [chat.domain()]) as device, open_page(device) as page:
        # The server has let go of the picture meanwhile.
        async def gone(route):
            sent = route.request.post_data_json
            if route.request.method == "GET" or not sent["pictures"]:
                return await route.continue_()
            answer = {"detail": "图片要重新上传", "missing": sent["pictures"]}
            await route.fulfill(status=409, json=answer)

        await page.route("**/api/messages", gone)
        await page.set_input_files("#file", file())
        await say(page, "这是啥")
        await expect(page.locator("#messages .problem")).to_contain_text("要重新选")
        # It is still there after opening the page again, and holds up no other.
        await page.reload()
        await expect(page.locator("#messages .problem")).to_contain_text("要重新选")
        await say(page, "在吗")
        await expect(page.locator(".assistant .answer")).to_have_text("一片红。")
        await page.fill("#text", "写了一半")
        await page.get_by_role("button", name="改一改").click()
        await expect(page.locator("#text")).to_have_value("这是啥\n写了一半")
        await expect(page.locator("#messages .problem")).to_have_count(0)
        await page.reload()
        await expect(page.locator("article")).to_have_count(2)


async def test_once_more_as_it_was(serve, open_page):
    async with serve(FakeModel(Says("在。"))) as device, open_page(device) as page:

        async def refused(route):
            if route.request.method == "GET":
                return await route.continue_()
            await route.fulfill(status=422, json={"detail": "发来的内容不对"})

        await page.route("**/api/messages", refused)
        await say(page, "在吗")
        await expect(page.locator("#messages .problem")).to_contain_text("发来的内容不对")
        await page.unroute("**/api/messages")
        await page.get_by_role("button", name="再发一次").click()
        await expect(page.locator(".assistant .answer")).to_have_text("在。")
        await expect(page.locator("article")).to_have_count(2)


async def test_an_id_is_used_for_one_picture_only(serve, open_page):
    """Sending again after a lost answer sends the same one, not another."""
    model = FakeModel(Says("一片红。"))
    async with serve(model, [chat.domain()]) as device, open_page(device) as page:
        ids = []

        async def lost(route):
            ids.append(route.request.url.partition("id=")[2])
            if len(ids) == 1:
                await route.fetch()
                return await route.abort()
            await route.continue_()

        await page.route("**/api/pictures?id=*", lost)
        await page.set_input_files("#file", file())
        await page.click("#send")
        await expect(page.locator("#say-problem")).to_contain_text("没有传上去")
        await page.click("#send")
        await expect(page.locator(".assistant .answer")).to_have_text("一片红。")
        assert len(ids) == 2 and len(set(ids)) == 1


SLOWLY = """() => {
  const now = window.createImageBitmap;
  window.createImageBitmap = async (...all) => {
    await new Promise((done) => (window.go = done));
    return now(...all);
  };
}"""


async def test_a_picture_not_ready_yet_goes_with_its_message(serve, open_page):
    async with serve(FakeModel(), [chat.domain()]) as device, open_page(device) as page:
        await page.evaluate(SLOWLY)
        await page.set_input_files("#file", file())
        await page.fill("#text", "这是啥")
        await page.keyboard.press("Enter")
        await expect(page.locator("#text")).to_be_disabled()
        await page.evaluate("window.go()")
        await expect(page.locator(".assistant .answer")).to_have_text("好的。")
        [question, _] = await kept(device)
        assert question["text"] == "这是啥" and len(question["pictures"]) == 1


async def test_an_example_does_not_slip_into_what_is_being_sent(serve, open_page):
    domains = [chat.domain(), memory.domain(), money.domain(), plans.domain({})]
    async with serve(FakeModel(), domains) as device, open_page(device) as page:
        arrives = asyncio.Event()

        async def slowly(route):
            await arrives.wait()
            await route.continue_()

        await page.route("**/api/pictures?id=*", slowly)
        await page.get_by_role("navigation").get_by_role("link", name="关于我").click()
        await page.set_input_files("#file", file())
        await expect(page.locator("#chosen canvas")).to_have_count(1)
        await page.click("#send")
        await expect(page.locator("#text")).to_be_disabled()
        await page.get_by_role("button", name="最近想早点睡").click()
        arrives.set()
        await expect(page.locator(".assistant .answer")).to_have_text("好的。")
        [question, _] = await kept(device)
        assert question["text"] == "" and len(question["pictures"]) == 1


async def test_taken_back_only_when_there_is_room(serve, open_page):
    async with serve(FakeModel(), [chat.domain()]) as device, open_page(device) as page:

        async def refused(route):
            if route.request.method == "GET":
                return await route.continue_()
            await route.fulfill(status=422, json={"detail": "发来的内容不对"})

        await page.route("**/api/messages", refused)
        await page.set_input_files("#file", [file(), file()])
        await page.click("#send")
        await expect(page.locator("#messages .problem")).to_be_visible()
        await page.set_input_files("#file", [file() for _ in range(3)])
        await expect(page.locator("#chosen li")).to_have_count(3)
        await page.get_by_role("button", name="改一改").click()
        await expect(page.locator("#say-problem")).to_contain_text("先把正在写的发掉")
        await page.get_by_role("button", name="不发这张图").first.click()
        await page.get_by_role("button", name="改一改").click()
        await expect(page.locator("#chosen li")).to_have_count(4)
        await expect(page.locator("article")).to_have_count(0)


async def test_what_the_server_has_is_not_shown_as_unsent(serve, open_page):
    """It arrived, but the answer to it got lost, and then the page was closed."""
    async with serve(FakeModel(Says("在。"))) as device, open_page(device) as page:
        ways = []

        async def lost(route):
            if route.request.method == "GET":
                return await route.continue_()
            ways.append(route.request.post_data_json["client_id"])
            if len(ways) == 1:
                await route.fetch()
            await route.abort()

        await page.route("**/api/messages", lost)
        await say(page, "在吗")
        await expect(page.locator("article")).to_have_text(["在吗", "在。"])
        await page.reload()
        await expect(page.locator("article")).to_have_text(["在吗", "在。"])
        left = await page.evaluate(
            "Object.entries(localStorage).find(([k]) => /unsent/.test(k))[1]"
        )
        assert left == "[]" and len(set(ways)) == 1
