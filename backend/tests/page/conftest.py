"""The web page in a real browser, against a real server with a scripted model.

Skipped where there is no browser. scripts/test-page.sh runs these in a container that has one.
"""

import os
from contextlib import asynccontextmanager

import pytest

from app.accounts import service
from app.core import clock


@pytest.fixture
async def browser():
    from tests.page.screen import playwright

    async with playwright.async_playwright() as p:
        try:
            # Or firefox, or webkit, which is Safari.
            started = await getattr(p, os.environ.get("AGENT_TEST_BROWSER", "chromium")).launch()
        except playwright.Error as error:
            pytest.skip(f"no browser: {error.message.splitlines()[0]}")
        yield started
        await started.close()


@pytest.fixture
def open_page(browser, db):
    from tests.page.screen import PASSWORD, enter, expect

    @asynccontextmanager
    async def opened(device, **screen):
        with db.begin() as session:
            user = service.find(session, "小林")
            service.set_password(session, user.id, service.new_password(PASSWORD))
        context = await browser.new_context(locale="zh-CN", timezone_id="Asia/Shanghai", **screen)
        page = await context.new_page()
        if slower := float(os.environ.get("AGENT_TEST_SLOWER") or 0):  # Only in chromium.
            devtools = await context.new_cdp_session(page)
            await devtools.send("Emulation.setCPUThrottlingRate", {"rate": slower})
        await page.clock.set_fixed_time(clock.now())
        page.set_default_timeout(8000)
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        await page.goto(str(device.http.base_url))
        await enter(page, "小林")
        await expect(page.locator("#text")).to_be_visible()
        yield page
        assert problems == []
        await context.close()

    return opened
