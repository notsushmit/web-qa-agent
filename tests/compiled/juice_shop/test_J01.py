"""J01: Search for a product

Compiled from a passing agent run: tests/cassettes/juice_shop/J01-none.recorded.json
Story: stories/juice_shop/J01-search.yaml; recorded with bug flags: none.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.

Weak test: it checks that Apple Juice (1000ml) is listed on the home page and that its details
open. The recorded run never used search, so this does not test search (criterion 1). The
criterion tags passed because the verdict rules do not check that a check is relevant to its
criterion (DECISIONS.md 39).
"""

import re

import pytest
from playwright.sync_api import Page, expect

from web_qa_agent.heal import Healer

pytestmark = pytest.mark.compiled


def test_j01_apple_juice_is_listed_and_its_page_opens(page: Page, target_url: str, h: Healer) -> None:
    page.goto(target_url + "/")
    h.locator("step-01", page.get_by_role("button", name="Close Welcome Banner", exact=True)).click()
    page.wait_for_url(re.compile(r"/#/$"))

    # 1. Searching for "apple" shows a product with "Apple" in its name.
    expect(page.locator("body")).to_contain_text("Apple Juice (1000ml)")

    h.locator(
        "step-03",
        page.get_by_role("article")
        .filter(has_text="Apple Juice (1000ml)")
        .get_by_role("button", name="Click for more information about the product", exact=True),
    ).click()

    # 2. Opening that product shows its description and price.
    expect(page.locator("body")).to_contain_text("The all-time classic.")
