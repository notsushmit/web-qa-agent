"""S04: Change what's in my basket

Compiled from a passing agent run: tests/cassettes/buggy_shop/S04-C01+C05.recorded.json
Story: stories/buggy_shop/S04-manage-basket.yaml; recorded with bug flags: c01,c05.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.

Clean-up applied when compiling:
- dropped step 5: locator_error (click)
- kept step 7: repeats step 6, needed
- kept step 23: repeats step 22, needed
"""

import re

import pytest
from playwright.sync_api import Page, expect
from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_s04_change_what_s_in_my_basket(page: Page, target_url: str, h: Healer) -> None:
    page.goto(target_url + "/")
    h.locator("step-01", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    h.locator(
        "step-02",
        page.get_by_role("listitem").filter(has_text="Cast Iron Skillet").get_by_role("link", name="Cast Iron Skillet", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/cast-iron-skillet$"))
    h.locator("step-03", page.get_by_role("button", name="Add to bag", exact=True)).click()
    h.locator("step-04", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    h.locator("step-06", page.get_by_role("link", name="Next", exact=True)).click()
    page.wait_for_url(re.compile(r"/products\?page=2$"))
    # Repeats the step above on purpose: without it the test passed only 0/3.
    h.locator("step-07", page.get_by_role("link", name="Next", exact=True)).click()
    page.wait_for_url(re.compile(r"/products\?page=3$"))
    h.locator("step-08", page.get_by_role("link", name="Speckled Mug", exact=True)).click()
    page.wait_for_url(re.compile(r"/products/speckled-mug$"))
    h.locator("step-09", page.get_by_role("button", name="Add to bag", exact=True)).click()
    h.locator("step-10", page.get_by_role("link", name="Basket (2)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))

    # 1. After adding one Speckled Mug and one Cast Iron Skillet, both appear in the basket and
    # the subtotal is £50.00.
    expect(page.locator("body")).to_contain_text("£50.00")

    h.locator("step-12", page.get_by_role("spinbutton", name="Quantity of Speckled Mug", exact=True)).fill("3")
    h.locator("step-13", page.get_by_role("button", name="Update Speckled Mug", exact=True)).click()

    # 2. Changing the mug quantity to 3 makes its line £36.00 and the subtotal £74.00.
    expect(page.locator("body")).to_contain_text("£74.00")

    h.locator("step-15", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    h.locator("step-16", page.get_by_role("link", name="Basket (4)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))

    # 3. If I browse elsewhere and come back to the basket, the quantity is still 3.
    expect(h.locator("step-17", page.get_by_role("spinbutton", name="Quantity of Speckled Mug", exact=True))).to_have_value("3")

    h.locator("step-18", page.get_by_role("button", name="Remove Cast Iron Skillet", exact=True)).click()

    # 4. Removing the skillet leaves only the mugs, with a subtotal of £36.00.
    expect(page.locator("body")).to_contain_text("£36.00")

    h.locator("step-20", page.get_by_role("link", name="Shop all", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    h.locator(
        "step-21",
        page.get_by_role("listitem").filter(has_text="Cast Iron Skillet").get_by_role("link", name="Cast Iron Skillet", exact=True),
    ).click()
    page.wait_for_url(re.compile(r"/products/cast-iron-skillet$"))
    h.locator("step-22", page.get_by_role("button", name="Add to bag", exact=True)).click()
    # Repeats the step above on purpose: without it the test passed only 0/3.
    h.locator("step-23", page.get_by_role("button", name="Add to bag", exact=True)).click()
    h.locator("step-24", page.get_by_role("link", name="Basket (5)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))

    # 5. Every time I press "add to basket" the item really is added.
    expect(page.locator("body")).to_contain_text("2")
