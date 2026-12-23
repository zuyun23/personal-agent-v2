"""The web page in a real browser, against a real server with a scripted model.

Skipped where there is no browser. scripts/test-page.sh runs these in a container that has one.
"""

import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.accounts import service
from app.accounts.models import User
from app.chat import domain as chat
from app.chat.models import Turn
from app.core.db import lock_user
from app.domains.memory import domain as memory
from app.kernel import changes, notices
from app.llm.model import ModelError
from tests.conftest import FakeModel, Says, call
from tests.test_chat import Shelf
from tests.test_pictures import drawn

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
pytestmark = pytest.mark.anyio


@pytest.fixture
async def browser():
    async with playwright.async_playwright() as p:
        try:
            chromium = await p.chromium.launch()
        except playwright.Error as error:
            pytest.skip(f"no browser: {error.message.splitlines()[0]}")
        yield chromium
        await chromium.close()


@pytest.fixture
def open_page(browser, db):
    @asynccontextmanager
    async def opened(device):
        with db.begin() as session:
            code = service.new_code(session, "小林")
        context = await browser.new_context(locale="zh-CN")
        page = await context.new_page()
        page.set_default_timeout(8000)
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        await page.goto(str(device.http.base_url))
        await page.fill("#code", code)
        await page.click("#pair-form button")
        await expect(page.locator("#text")).to_be_visible()
        yield page
        assert problems == []
        await context.close()

    return opened


async def say(page, text):
    await page.fill("#text", text)
    await page.keyboard.press("Enter")


async def test_what_happens_is_shown_and_then_folded(serve, open_page):
    in_tool, in_text = asyncio.Event(), asyncio.Event()
    model = FakeModel(
        Says("", call("look", {"what": "慢"})), Says("去**这家**吃，离你近。", hold=in_text)
    )
    async with serve(model, [Shelf(hold=in_tool).tool()]) as device, open_page(device) as page:
        await say(page, "周六去哪吃")
        await expect(page.locator("#text")).to_have_value("")
        await expect(page.locator(".status")).to_contain_text("正在查资料：慢")
        await expect(page.locator(".status")).to_contain_text("秒")
        in_tool.set()
        await expect(page.locator(".live .steps > li")).to_contain_text("查了资料：慢（1 个结果）")
        await expect(page.locator(".status")).to_contain_text("正在写回复")
        await expect(page.locator(".live .answer")).to_contain_text("去")
        in_text.set()
        await expect(page.locator(".live")).to_have_count(0)
        for _ in range(2):  # as it is now, and after opening the page again
            await expect(page.locator(".answer strong")).to_have_text("这家")
            await expect(page.locator(".trail summary")).to_contain_text("查了资料")
            await expect(page.locator(".trail li").first).not_to_be_visible()
            await page.click(".trail summary")
            await expect(page.locator(".trail a")).to_have_attribute("href", "https://a.example")
            await page.reload()


async def test_a_restart_in_the_middle_is_survived(serve, open_page):
    never = asyncio.Event()
    async with serve(FakeModel(Says("写到一半就停在这里", hold=never))) as device:
        port = device.http.base_url.port
        opened = open_page(device)
        page = await opened.__aenter__()
        await say(page, "在吗")
        await expect(page.locator(".live .answer")).to_contain_text("写到一半")
    await expect(page.locator(".status")).to_contain_text("连接断开，正在重连")
    async with serve(FakeModel(Says("完整的回答。")), port=port):
        await expect(page.locator(".assistant .answer")).to_have_text("完整的回答。")
        await expect(page.locator("article")).to_have_count(2)
        await opened.__aexit__(None, None, None)


async def test_what_was_written_without_a_connection_is_sent_later_once(serve, open_page):
    async with serve(FakeModel()) as device:
        port = device.http.base_url.port
        opened = open_page(device)
        page = await opened.__aenter__()
    await say(page, "第一条")
    await say(page, "第二条")
    await expect(page.locator(".unsent").last).to_contain_text("连上以后会自动发送")
    async with serve(FakeModel(Says("答一。"), Says("答二。")), port=port) as device:
        await expect(page.locator("article")).to_have_text(["第一条", "答一。", "第二条", "答二。"])
        assert len((await device.chat())["messages"]) == 4
        await opened.__aexit__(None, None, None)


async def test_a_failure_offers_another_try(serve, open_page):
    model = FakeModel(*[ModelError("down", again=True)] * 3, Says("回来了。"))
    async with serve(model) as device, open_page(device) as page:
        await say(page, "在吗")
        await expect(page.locator("#messages .problem")).to_contain_text(
            "没有完成：模型一直没有回应"
        )
        await page.click(".problem button")
        await expect(page.locator(".answer")).to_have_text("回来了。")
        await expect(page.locator("#messages .problem")).to_have_count(0)


async def test_older_messages_come_while_scrolling_up(serve, open_page):
    async with serve(FakeModel()) as device:
        for i in range(25):
            await device.ask(f"第{i}条\n\n\n\n\n")
        async with open_page(device) as page:
            await expect(page.locator("article")).to_have_count(40)
            await page.locator("#scroll").evaluate("e => e.scrollTo(0, 0)")
            await expect(page.locator("article")).to_have_count(50)
            await expect(page.locator(".said").first).to_have_text("第0条")


async def test_coming_back_after_much_was_said_leaves_no_gap(serve, open_page):
    async with serve(FakeModel()) as device, open_page(device) as page:
        await device.ask("旧的")
        await page.reload()
        await expect(page.locator("article")).to_have_count(2)
        for i in range(21):
            await device.ask(f"第{i}条")
        await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        await expect(page.locator(".said").last).to_have_text("第20条")
        await page.locator("#scroll").evaluate("e => e.scrollTo(0, 0)")
        await expect(page.locator(".said")).to_have_text(["旧的", *(f"第{i}条" for i in range(21))])


async def test_unsent_messages_stay_with_their_account(serve, open_page, db):
    async with serve(FakeModel()) as device, open_page(device) as page:
        await page.evaluate(
            "localStorage.setItem('unsent 小林', JSON.stringify([{client_id:"
            " '00000000-0000-4000-8000-000000000001', text: '小林的话'}]))"
        )
        await page.click("#sign-out")
        with db.begin() as session:
            service.add_user(session, "小周")
            code = service.new_code(session, "小周")
        await page.fill("#code", code)
        await page.click("#pair-form button")
        await say(page, "我是小周")
        await expect(page.locator("article")).to_have_text(["我是小周", "好的。"])
        # It may have been sent before the sign-out, and then to whom it belongs.
        said = [m["text"] for m in (await device.chat())["messages"]]
        assert said in ([], ["小林的话"], ["小林的话", "好的。"])


HOSTILE = """
<img src=x onerror="document.title='broken'"> <script>document.title='broken'</script>
[点我](javascript:document.title='broken') [好的](https://a.example/x_(1)?q=1)

### 标题

1. 一
   - 里面
2. 二 `a < b`

| 店 | 人均 |
|---|:--|
| **甲** | 80 |
| 乙 |

> 引用

```py
print("<b>")
```
看 https://b.example/路径，还有 2*3*4 和 snake_case_name。
"""


async def test_an_answer_is_shown_as_text_never_run(serve, open_page):
    async with serve(FakeModel(Says(HOSTILE))) as device, open_page(device) as page:
        await say(page, "<b>我</b>")
        answer = page.locator(".assistant .answer")
        await expect(answer).to_contain_text("<img src=x")
        assert await page.title() == "个人助手"
        await expect(answer.locator("img, script, b")).to_have_count(0)
        await expect(page.locator(".said")).to_have_text("<b>我</b>")
        links = answer.locator("a")
        assert [await link.get_attribute("href") for link in await links.all()] == [
            "https://a.example/x_(1)?q=1",
            "https://b.example/路径",
        ]
        await expect(answer.locator("h5")).to_have_text("标题")
        await expect(answer.locator("ol > li")).to_have_count(2)
        await expect(answer.locator("ol > li ul > li")).to_have_text("里面")
        await expect(answer.locator("li code")).to_have_text("a < b")
        assert await answer.locator("td").all_text_contents() == ["甲", "80", "乙", ""]
        await expect(answer.locator("pre")).to_have_text('print("<b>")')
        await expect(answer.locator("blockquote")).to_have_text("引用")
        await expect(answer.locator("em")).to_have_count(0)
        await expect(answer).to_contain_text("2*3*4 和 snake_case_name")


async def test_a_receipt_can_be_taken_back(serve, open_page, db):
    fact = {"add": [{"text": "不吃香菜"}]}
    model = FakeModel(Says("", call("update_notes", fact)), Says("好。"))
    async with serve(model, [memory.domain()]) as device, open_page(device) as page:
        await say(page, "记住我不吃香菜")
        line = page.locator(".receipts li")
        await expect(line).to_contain_text("记下：不吃香菜")
        await line.get_by_role("button", name="撤销").click()
        await expect(line).to_contain_text("已撤销")
        await expect(line.get_by_role("button")).to_have_count(0)


async def test_what_happens_elsewhere_shows_up_by_itself(serve, open_page, db):
    model = FakeModel(Says("好。"), Says("嗯。"))
    async with serve(model, [Shelf().tool()]) as device, open_page(device) as page:
        first = (await device.ask("一"))[-1]["message"]
        await expect(page.locator(".answer")).to_have_text("好。")
        with db.begin() as session:
            user = session.scalar(select(User.id))
            turn = session.scalar(select(Turn.id))
            changes.record(session, user, turn, "test.x", "x:1", "记下：不吃香菜", {})
        await device.say("二")  # Any news makes the page look again.
        await expect(page.locator(".receipts li")).to_contain_text("记下：不吃香菜")
        await expect(page.locator(".answer")).to_have_count(2)
        assert first["receipts"] == []


async def test_what_was_opened_stays_open(serve, open_page):
    model = FakeModel(Says("", call("look", {"what": "慢"})), Says("好。"), Says("嗯。"))
    async with serve(model, [Shelf().tool()]) as device, open_page(device) as page:
        await say(page, "一")
        await page.click(".trail summary")
        await device.ask("二")
        await expect(page.locator(".answer")).to_have_count(2)
        await expect(page.locator(".trail li").first).to_be_visible()


async def test_an_old_receipt_can_be_taken_back(serve, open_page, db):
    fact = {"add": [{"text": "不吃香菜"}]}
    model = FakeModel(Says("", call("update_notes", fact)), Says("好。"))
    async with serve(model, [memory.domain()]) as device:
        await device.ask("记住我不吃香菜")
        for number in range(25):  # The page reads forty at a time.
            await device.ask(f"第{number}句")
        async with open_page(device) as page:
            await page.locator("#scroll").evaluate("(e) => e.scrollTo(0, 0)")
            line = page.locator(".receipts li")
            await expect(line).to_contain_text("记下：不吃香菜")
            await line.get_by_role("button", name="撤销").click()
            await expect(line).to_contain_text("已撤销")


async def test_a_reminder_on_top_until_it_is_closed(serve, open_page, db):
    async with serve(FakeModel(), []) as device, open_page(device) as page:
        with db.begin() as session:
            user = session.scalar(select(User.id))
        await say(page, "在吗")
        await expect(page.locator(".answer")).to_have_count(1)
        for key, kind, title in (("a", "reminder", "关火"), ("b", "chat", "天气")):
            with db.begin() as session:
                lock_user(session, user)
                notices.notify(session, user, key, kind, title, "原定12月23日 10:00")
        await device.ask("二")  # Any news makes the page look again.
        await expect(page.locator("#notices li")).to_have_count(1)
        await expect(page.locator("#notices")).to_contain_text("关火原定12月23日 10:00")
        await page.reload()
        await expect(page.locator("#notices li")).to_have_count(1)
        await page.get_by_role("button", name="知道了").click()
        await expect(page.locator("#notices li")).to_have_count(0)
        await page.reload()
        await expect(page.locator(".answer")).to_have_count(2)
        await expect(page.locator("#notices li")).to_have_count(0)


async def test_pictures_from_the_phone_are_shown(serve, open_page, db):
    async with serve(FakeModel(Says("一片红色。")), [chat.domain()]) as device:
        id = uuid4()
        await device.http.post("/api/pictures", params={"id": str(id)}, content=drawn((300, 200)))
        wanted = {"client_id": str(uuid4()), "text": "", "pictures": [str(id)]}
        await device.events((await device.http.post("/api/messages", json=wanted)).json())
        async with open_page(device) as page:
            image = page.locator(".user img")
            await expect(image).to_be_visible()
            assert await image.evaluate("i => i.decode().then(() => i.naturalWidth)") == 300
            await expect(page.locator(".said")).to_have_count(0)
