import os

import pytest
from playwright.sync_api import sync_playwright

URLS = {"buggy-shop": "http://localhost:8100", "juice-shop": "http://localhost:3000"}


@pytest.fixture(scope="session")
def target():
    name = os.environ.get("TARGET", "buggy-shop")
    return name, os.environ.get("TARGET_URL", URLS[name])


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    page = context.new_page()
    page.set_default_timeout(15_000)
    yield page
    context.close()
