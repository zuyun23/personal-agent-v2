"""What a person does with the page. Where there is no Playwright, a test file that takes
anything from here is skipped."""

import pytest

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect

PASSWORD = "correct horse"


async def enter(page, name, password=PASSWORD):
    await page.fill("#name", name)
    await page.fill("#password", password)
    await page.keyboard.press("Enter")


async def sign_out(page):
    await page.click("#open-account")
    await page.click("#sign-out")
    await expect(page.locator("#enter")).to_be_visible()


async def say(page, text):
    await page.fill("#text", text)
    await page.keyboard.press("Enter")


async def go(page, name, further=None, tab=None):
    await page.locator("#tabs").get_by_role("link", name=name).click()
    if further:
        await page.locator("#about").get_by_role("link", name=further).click()
    if tab:
        await page.locator(".sides:visible").get_by_role("link", name=tab).click()
