"""S05: Use a discount code

Compiled from a passing agent run: tests/fixtures/judge/S05-B08-codes-stack
Story: stories/buggy_shop/S05-discount-code.yaml; recorded with bug flags: b08.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.

Clean-up applied when compiling:
- dropped step 1: goto superseded by step 2
"""

import re

import pytest
from playwright.sync_api import Page, expect

from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_repro(page: Page, target_url: str, h: Healer, reached, go, start_path, soft) -> None:
    page.goto(target_url + start_path)
    reached(2)
    go("/")
    page.wait_for_url(re.compile(r"/$"))
    reached(3)
    h.locator("step-03", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    reached(4)
    h.locator(
        "step-04",
        page.get_by_role("listitem")
        .filter(has_text="Cast Iron Skillet")
        .get_by_role("link", name="Cast Iron Skillet", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/cast-iron-skillet$"))
    reached(5)
    h.locator("step-05", page.get_by_role("button", name="Add to basket", exact=True)).click()
    reached(6)
    go("/products")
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
    h.locator("step-10", page.get_by_role("spinbutton", name="Quantity", exact=True)).fill("2")
    reached(11)
    h.locator("step-11", page.get_by_role("button", name="Add to basket", exact=True)).click()
    reached(12)
    go("/basket")
    page.wait_for_url(re.compile(r"/basket$"))
    reached(13)
    h.locator("step-13", page.get_by_role("textbox", name="Discount code", exact=True)).fill(
        "WELCOME10"
    )
    reached(14)
    h.locator("step-14", page.get_by_role("button", name="Apply code", exact=True)).click()

    # 1. With two Speckled Mugs and one Cast Iron Skillet (£62.00), WELCOME10 takes off £6.20.
    reached(15)
    soft(15, lambda: expect(page.locator("body")).to_contain_text("−£6.20"))

    reached(16)
    h.locator("step-16", page.get_by_role("textbox", name="Discount code", exact=True)).fill(
        "SAVE5"
    )
    reached(17)
    h.locator("step-17", page.get_by_role("button", name="Apply code", exact=True)).click()

    # 3. Only one code applies at a time; entering a new code replaces the old one.
    reached(18)
    expect(page.locator("body")).to_contain_text("−£5.00")
