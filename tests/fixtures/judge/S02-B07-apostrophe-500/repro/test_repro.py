"""S02: Search for a product

Compiled from a passing agent run: tests/fixtures/judge/S02-B07-apostrophe-500
Story: stories/buggy_shop/S02-search.yaml; recorded with bug flags: b07.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_repro(page: Page, target_url: str, h: Healer, reached, go, start_path, soft) -> None:
    page.goto(target_url + start_path)
    reached(1)
    h.locator("step-01", page.get_by_role("searchbox", name="Search products", exact=True)).fill(
        "mug"
    )
    reached(2)
    h.locator("step-02", page.get_by_role("searchbox", name="Search products", exact=True)).press(
        "Enter"
    )
    page.wait_for_url(re.compile(r"/search\?q=mug$"))

    # 1. Searching for "mug" lists the Speckled Mug.
    reached(3)
    soft(3, lambda: expect(page.locator("body")).to_contain_text("Speckled Mug"))

    reached(4)
    h.locator("step-04", page.get_by_role("searchbox", name="Search products", exact=True)).fill(
        "LINEN"
    )
    reached(5)
    h.locator("step-05", page.get_by_role("searchbox", name="Search products", exact=True)).press(
        "Enter"
    )
    page.wait_for_url(re.compile(r"/search\?q=LINEN$"))
    reached(6)
    h.locator("step-06", page.get_by_role("searchbox", name="Search products", exact=True)).fill(
        "linen"
    )
    reached(7)
    h.locator("step-07", page.get_by_role("searchbox", name="Search products", exact=True)).press(
        "Enter"
    )
    page.wait_for_url(re.compile(r"/search\?q=linen$"))

    # 2. Searching for "LINEN" or "linen" gives the same results.
    reached(8)
    soft(8, lambda: expect(page.locator("body")).to_contain_text("Baker's Linen Apron"))

    reached(9)
    h.locator("step-09", page.get_by_role("searchbox", name="Search products", exact=True)).fill(
        "baker's"
    )
    reached(10)
    h.locator("step-10", page.get_by_role("searchbox", name="Search products", exact=True)).press(
        "Enter"
    )
    page.wait_for_url(re.compile(r"/search\?q=baker%27s$"))
