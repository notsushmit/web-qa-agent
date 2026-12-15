import asyncio
import os

import pytest
from playwright.async_api import async_playwright

from web_qa_agent.browser import Executor, Observer

SHOP = os.environ.get("SHOP_URL", "http://localhost:8100")


def in_browser(body, budget: int = 3500):
    """Run `body(page, executor, observer)` in a fresh browser on the shop."""

    async def main():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            context = await browser.new_context()
            page = await context.new_page()
            executor = Executor(page, SHOP, action_timeout_ms=2000)
            await executor.install_guard(context)
            observer = Observer(page, budget)
            await page.goto(SHOP)
            try:
                return await body(page, executor, observer)
            finally:
                await browser.close()

    return asyncio.run(main())


@pytest.fixture
def run():
    return in_browser
