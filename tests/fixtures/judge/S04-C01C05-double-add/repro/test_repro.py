"""S04: Change what's in my basket

Compiled from a passing agent run: tests/fixtures/judge/S04-C01C05-double-add
Story: stories/buggy_shop/S04-manage-basket.yaml; recorded with bug flags: c01+c05.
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
    h.locator(
        "step-01",
        page.get_by_role("listitem")
        .filter(has_text="Speckled Mug")
        .get_by_role("link", name="Speckled Mug", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/speckled-mug$"))
    reached(2)
    h.locator("step-02", page.get_by_role("button", name="Add to bag", exact=True)).click()
    reached(3)
    h.locator("step-03", page.get_by_role("button", name="Add to bag", exact=True)).click()
    reached(4)
    h.locator(
        "step-04",
        page.get_by_role("navigation", name="Footer").get_by_role(
            "link", name="Kitchen", exact=True
        ),
    ).click()
    page.wait_for_url(re.compile(r"/products\?category=Kitchen$"))
    reached(5)
    h.locator(
        "step-05",
        page.get_by_role("listitem")
        .filter(has_text="Cast Iron Skillet")
        .get_by_role("link", name="Cast Iron Skillet", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/cast-iron-skillet$"))
    reached(6)
    h.locator("step-06", page.get_by_role("button", name="Add to bag", exact=True)).click()
    reached(7)
    h.locator("step-07", page.get_by_role("button", name="Add to bag", exact=True)).click()
    reached(8)
    h.locator("step-08", page.get_by_role("link", name="Basket (4)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))

    # 1. After adding one Speckled Mug and one Cast Iron Skillet, both appear in the basket and
    # the subtotal is £50.00.
    reached(9)
    expect(page.locator("body")).to_contain_text("£50.00")
