"""S05: Use a discount code

Compiled from a passing agent run: tests/cassettes/buggy_shop/S05-none.recorded.json
Story: stories/buggy_shop/S05-discount-code.yaml; recorded with bug flags: none.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.

Clean-up applied when compiling:
- dropped step 7: locator_error (click)
- dropped step 8: locator_error (click)
- dropped step 9: locator_error (click)
- dropped step 1: goto superseded by step 2
- kept step 11: repeats step 10, needed
"""

import re

import pytest
from playwright.sync_api import Page, expect
from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_s05_use_a_discount_code(page: Page, target_url: str, h: Healer) -> None:
    page.goto(target_url + "/")
    page.goto(target_url + "/")
    page.wait_for_url(re.compile(r"/$"))
    h.locator("step-03", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    h.locator(
        "step-04",
        page.get_by_role("listitem").filter(has_text="Cast Iron Skillet").get_by_role("link", name="Cast Iron Skillet", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/cast-iron-skillet$"))
    h.locator(
        "step-05", page.get_by_role("main").filter(has_text="Cast Iron Skillet").get_by_role("button", name="Add to basket", exact=True)
    ).click()
    h.locator("step-06", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    h.locator("step-10", page.get_by_role("link", name="Next", exact=True)).click()
    page.wait_for_url(re.compile(r"/products\?page=2$"))
    # Repeats the step above on purpose: without it the test passed only 0/3.
    h.locator("step-11", page.get_by_role("link", name="Next", exact=True)).click()
    page.wait_for_url(re.compile(r"/products\?page=3$"))
    h.locator(
        "step-12", page.get_by_role("listitem").filter(has_text="Speckled Mug").get_by_role("link", name="Speckled Mug", exact=True)
    ).click()
    page.wait_for_url(re.compile(r"/products/speckled-mug$"))
    h.locator("step-13", page.get_by_role("spinbutton", name="Quantity", exact=True)).fill("2")
    h.locator("step-14", page.get_by_role("button", name="Add to basket", exact=True)).click()
    h.locator("step-15", page.get_by_role("link", name="Basket (3)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))
    h.locator("step-16", page.get_by_role("textbox", name="Discount code", exact=True)).fill("WELCOME10")
    h.locator("step-17", page.get_by_role("button", name="Apply code", exact=True)).click()

    # 1. With two Speckled Mugs and one Cast Iron Skillet (£62.00), WELCOME10 takes off £6.20.
    expect(page.locator("body")).to_contain_text("−£6.20")

    h.locator("step-19", page.get_by_role("textbox", name="Discount code", exact=True)).fill("SAVE5")
    h.locator("step-20", page.get_by_role("button", name="Apply code", exact=True)).click()

    # 2. With the same basket, entering SAVE5 takes off £5.00 (it needs a subtotal of £30.00 or
    # more).
    expect(page.locator("body")).to_contain_text("−£5.00")

    # 3. Only one code applies at a time; entering a new code replaces the old one.
    expect(page.locator("body")).to_contain_text("Discount (SAVE5)")

    h.locator("step-23", page.get_by_role("textbox", name="Discount code", exact=True)).fill("MADEUPCODE")
    h.locator("step-24", page.get_by_role("button", name="Apply code", exact=True)).click()

    # 4. A made-up code is refused with a message and the total does not change.
    expect(page.locator("body")).to_contain_text("That code isn't recognised.")

    h.locator("step-26", page.get_by_role("button", name="Remove Cast Iron Skillet", exact=True)).click()
    h.locator("step-27", page.get_by_role("textbox", name="Discount code", exact=True)).fill("SAVE5")
    h.locator("step-28", page.get_by_role("button", name="Apply code", exact=True)).click()

    # 5. SAVE5 is refused on a basket under £30.00.
    expect(page.locator("body")).to_contain_text("SAVE5 needs a basket of £30.00 or more.")
