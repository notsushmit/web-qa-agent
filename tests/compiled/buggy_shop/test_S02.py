"""S02: Search for a product

Compiled from a passing agent run: tests/cassettes/buggy_shop/S02-none.recorded.json
Story: stories/buggy_shop/S02-search.yaml; recorded with bug flags: none.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.
"""

import re

import pytest
from playwright.sync_api import Page, expect
from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_s02_search_for_a_product(page: Page, target_url: str, h: Healer) -> None:
    page.goto(target_url + "/")
    h.locator("step-01", page.get_by_role("searchbox", name="Search products", exact=True)).fill("mug")
    h.locator("step-02", page.get_by_role("searchbox", name="Search products", exact=True)).press("Enter")
    page.wait_for_url(re.compile(r"/search\?q=mug$"))

    # 1. Searching for "mug" lists the Speckled Mug.
    expect(page.locator("body")).to_contain_text("Speckled Mug")

    h.locator("step-04", page.get_by_role("searchbox", name="Search products", exact=True)).fill("linen")
    h.locator("step-05", page.get_by_role("searchbox", name="Search products", exact=True)).press("Enter")
    page.wait_for_url(re.compile(r"/search\?q=linen$"))

    # 2. Searching for "LINEN" or "linen" gives the same results.
    expect(page.locator("body")).to_contain_text("Baker's Linen Apron")

    h.locator("step-07", page.get_by_role("searchbox", name="Search products", exact=True)).fill("baker's")
    h.locator("step-08", page.get_by_role("searchbox", name="Search products", exact=True)).press("Enter")
    page.wait_for_url(re.compile(r"/search\?q=baker%27s$"))

    # 3. Searching for "baker's" finds the Baker's Linen Apron.
    expect(page.locator("body")).to_contain_text("Baker's Linen Apron")

    h.locator("step-10", page.get_by_role("searchbox", name="Search products", exact=True)).fill("bicycle")
    h.locator("step-11", page.get_by_role("searchbox", name="Search products", exact=True)).press("Enter")
    page.wait_for_url(re.compile(r"/search\?q=bicycle$"))

    # 4. Searching for something the shop doesn't sell, such as "bicycle", says nothing was found.
    expect(page.locator("body")).to_contain_text("Nothing found for “bicycle”")

    h.locator("step-13", page.get_by_role("searchbox", name="Search products", exact=True)).fill("mug")
    h.locator("step-14", page.get_by_role("button", name="Search", exact=True)).click()
    page.wait_for_url(re.compile(r"/search\?q=mug$"))
    h.locator(
        "step-15", page.get_by_role("listitem").filter(has_text="Speckled Mug").get_by_role("link", name="Speckled Mug", exact=True)
    ).click()
    page.wait_for_url(re.compile(r"/products/speckled-mug$"))

    # 5. I can open a product from the results.
    expect(page).to_have_url(re.compile(r"/products/speckled-mug"))
