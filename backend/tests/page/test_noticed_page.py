"""What was noticed: turned on by the user, shown with what it rests on, and told to stop."""

import os
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.domains.memory import interests
from app.domains.memory.models import Mention
from app.domains.money import findings
from app.domains.money.models import Entry, Finding, Looking
from tests.conftest import FakeModel
from tests.page import life
from tests.page.screen import expect, go

pytestmark = pytest.mark.anyio
NARROW = {"width": 390, "height": 1100}
SHOTS = "/venv/shots" if os.path.isdir("/venv/shots") else ""


@pytest.fixture(autouse=True)
def one_o_clock():
    with clock.moved_to(life.NOW):
        yield


@pytest.fixture
def domains():
    return life.domains()


def money(db):
    life.money(db)
    with clock.moved_to(life.NOW), db.begin() as s:
        user = life.someone(s)
        entries = list(s.scalars(select(Entry.id).limit(3)))
        for text in ("周末上午常去蓝天羽毛球馆", "每个月付给阿宁"):
            s.add(
                Finding(
                    user_id=user,
                    text=text,
                    kind="habit",
                    tool="find",
                    asked={"words": "没有这家"},
                    figures="8月20日到12月20日 21 次里有 21 次在星期六、日",
                    entries=entries,
                    until=date(2027, 3, 1),
                )
            )
        # Checked already, or they would be looked for in the book and not be there.
        last = findings._last(s, user)
        s.add(
            Looking(
                user_id=user,
                on=True,
                change=last[0],
                notice=last[1],
                checked_change=last[0],
                checked_notice=last[1],
                looked_at=clock.now(),
            )
        )


def talked(db):
    with clock.moved_to(life.NOW), db.begin() as s:
        user = life.someone(s)
        interests.switch(s, user, True)
        for n, things in enumerate((["水煮鱼"], ["麻婆豆腐", "水煮鱼"], ["火锅"])):
            day = life.TODAY - timedelta(days=n)
            s.add(
                Mention(
                    user_id=user, area="吃喝", things=things, quote=f"{things[0]}怎么做", day=day
                )
            )


async def shot(page, name):
    if SHOTS:
        await page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


async def test_a_habit_is_confirmed_or_dropped(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        money(db)
        async with open_page(device, viewport=NARROW) as page:
            await go(page, "关于我", "财务")
            here = page.locator("#money")
            await expect(here.get_by_role("heading", name="看出来的")).to_be_visible()
            await here.locator(".open", has_text="每个月付给阿宁").scroll_into_view_if_needed()
            await shot(page, "findings")
            await here.locator(".open", has_text="每个月付给阿宁").click()
            sheet = page.locator("#sheet")
            await expect(sheet).to_contain_text("你没有说过")
            await expect(sheet.locator(".sources li")).to_have_count(3)
            await shot(page, "finding")
            await sheet.get_by_label("是什么").fill("房租")
            await sheet.get_by_role("button", name="对，是这样").click()
            await expect(here).to_contain_text("你确认过")
            await expect(here).to_contain_text("确认了：每个月付给阿宁，房租")
            await here.locator(".open", has_text="羽毛球").click()
            await sheet.get_by_role("button", name="不用留意这个").click()
            await expect(here.locator(".open", has_text="羽毛球")).to_have_count(0)
            await here.get_by_role("button", name="撤销").click()
            await expect(here.locator(".open", has_text="羽毛球")).to_have_count(1)


async def test_it_is_off_until_it_is_turned_on(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.money(db)
        async with open_page(device, viewport=NARROW) as page:
            await go(page, "关于我", "财务")
            part = page.locator(
                "#money section", has=page.get_by_role("heading", name="看出来的")
            ).last
            await expect(part).to_contain_text("转给个人的钱不会拿去看")
            await part.get_by_role("button", name="打开").click()
            await expect(part.get_by_role("button", name="关掉")).to_be_visible()
            await part.get_by_role("button", name="关掉").click()
            await expect(part.get_by_role("button", name="打开")).to_be_visible()


async def test_what_is_talked_about(serve, open_page, db, domains):
    async with serve(FakeModel(), domains) as device:
        life.memory(db)
        talked(db)
        async with open_page(device, viewport=NARROW) as page:
            await go(page, "关于我", "全部记忆")
            here, sheet = page.locator("#memory"), page.locator("#sheet")
            row = here.locator(".open", has_text="吃喝")
            await expect(row).to_contain_text("3 天")
            await shot(page, "interests")
            await row.click()
            await expect(sheet).to_contain_text("不代表你说过喜欢")
            await expect(sheet).to_contain_text("“火锅怎么做”")
            await shot(page, "interest")
            await sheet.get_by_role("button", name="不用留意麻婆豆腐").click()
            await expect(here).to_contain_text("不再留意：吃喝里的麻婆豆腐")
            await expect(row).not_to_contain_text("麻婆豆腐")
            await row.click()
            await sheet.get_by_role("button", name="吃喝都不用留意").click()
            await expect(row).to_have_count(0)
