"""S04: Change what's in my basket

Compiled from a passing agent run: tests/fixtures/judge/S04-B03-quantity-reverts
Story: stories/buggy_shop/S04-manage-basket.yaml; recorded with bug flags: b03.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.

Clean-up applied when compiling:
- dropped step 5: locator_error (click)
- dropped step 6: locator_error (click)
"""

import re

import pytest
from playwright.sync_api import Page, expect

from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_repro(page: Page, target_url: str, h: Healer, reached, go, start_path, soft) -> None:
    page.goto(target_url + start_path)
    reached(1)
    h.locator("step-01", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    reached(2)
    h.locator(
        "step-02",
        page.get_by_role("listitem")
        .filter(has_text="Cast Iron Skillet")
        .get_by_role("link", name="Cast Iron Skillet", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/cast-iron-skillet$"))
    reached(3)
    h.locator("step-03", page.get_by_role("button", name="Add to basket", exact=True)).click()
    reached(4)
    h.locator("step-04", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    reached(7)
    h.locator("step-07", page.get_by_role("link", name="Next", exact=True)).click()
    page.wait_for_url(re.compile(r"/products\?page=2$"))
    reached(8)
    h.locator("step-08", page.get_by_role("link", name="Next", exact=True)).click()
    page.wait_for_url(re.compile(r"/products\?page=3$"))
    reached(9)
    h.locator(
        "step-09",
        page.get_by_role("listitem")
        .filter(has_text="Speckled Mug")
        .get_by_role("link", name="Speckled Mug", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/speckled-mug$"))
    reached(10)
    h.locator(
        "step-10",
        page.get_by_role("main")
        .filter(has_text="Speckled Mug")
        .get_by_role("button", name="Add to basket", exact=True),
    ).click()
    reached(11)
    h.locator("step-11", page.get_by_role("link", name="Basket (2)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))

    # 1. After adding one Speckled Mug and one Cast Iron Skillet, both appear in the basket and
    # the subtotal is £50.00.
    reached(12)
    soft(12, lambda: expect(page.locator("body")).to_contain_text("£50.00"))

    reached(13)
    h.locator(
        "step-13", page.get_by_role("spinbutton", name="Quantity of Speckled Mug", exact=True)
    ).fill("3")
    reached(14)
    h.locator("step-14", page.get_by_role("button", name="Update Speckled Mug", exact=True)).click()

    # 2. Changing the mug quantity to 3 makes its line £36.00 and the subtotal £74.00.
    reached(15)
    soft(15, lambda: expect(page.locator("body")).to_contain_text("£74.00"))

    reached(16)
    h.locator("step-16", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    reached(17)
    h.locator("step-17", page.get_by_role("link", name="Basket (2)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))

    # 3. If I browse elsewhere and come back to the basket, the quantity is still 3.
    reached(18)
    expect(
        h.locator(
            "step-18", page.get_by_role("spinbutton", name="Quantity of Speckled Mug", exact=True)
        )
    ).to_have_value("3")
