"""S07: Get told when my checkout details are wrong

Compiled from a passing agent run: tests/fixtures/judge/S07-none-input-value
Story: stories/buggy_shop/S07-checkout-validation.yaml; recorded with bug flags: none.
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
from web_qa_agent.worker.testdata import TestData

pytestmark = pytest.mark.compiled


def test_repro(
    page: Page, target_url: str, h: Healer, data: TestData, reached, go, start_path, soft
) -> None:
    page.goto(target_url + start_path)
    reached(2)
    go("/")
    page.wait_for_url(re.compile(r"/$"))
    reached(3)
    h.locator("step-03", page.get_by_role("link", name="Browse the shop", exact=True)).click()
    page.wait_for_url(re.compile(r"/products$"))
    reached(4)
    h.locator(
        "step-04", page.get_by_role("link", name="Ash Wood Serving Board", exact=True)
    ).click()
    page.wait_for_url(re.compile(r"/products/ash-wood-serving-board$"))
    reached(5)
    h.locator("step-05", page.get_by_role("button", name="Add to basket", exact=True)).click()
    reached(6)
    h.locator("step-06", page.get_by_role("link", name="Basket (1)", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))
    reached(7)
    h.locator("step-07", page.get_by_role("link", name="Go to checkout", exact=True)).click()
    page.wait_for_url(re.compile(r"/login\?next=/checkout$"))
    reached(8)
    h.locator(
        "step-08", page.get_by_role("link", name="Register for an account", exact=True)
    ).click()
    page.wait_for_url(re.compile(r"/register\?next=/checkout$"))
    reached(9)
    h.locator("step-09", page.get_by_role("textbox", name="Your name", exact=True)).fill(data.name)
    reached(10)
    h.locator("step-10", page.get_by_role("textbox", name="Email address", exact=True)).fill(
        data.email
    )
    reached(11)
    h.locator("step-11", page.get_by_role("textbox", name="Password", exact=True)).fill(
        data.password
    )
    reached(12)
    h.locator("step-12", page.get_by_role("textbox", name="Confirm password", exact=True)).fill(
        data.password
    )
    reached(13)
    h.locator("step-13", page.get_by_role("button", name="Create account", exact=True)).click()
    page.wait_for_url(re.compile(r"/checkout$"))
    reached(14)
    h.locator("step-14", page.get_by_role("button", name="Place order", exact=True)).click()

    # 1. Submitting an empty form points out each missing field and places no order.
    reached(15)
    soft(
        15,
        lambda: expect(page.locator("body")).to_contain_text(
            "Please correct the 3 highlighted fields."
        ),
    )

    reached(16)
    h.locator("step-16", page.get_by_role("textbox", name="Address", exact=True)).fill(
        "12 Harbour Road"
    )
    reached(17)
    h.locator("step-17", page.get_by_role("textbox", name="Town or city", exact=True)).fill(
        "Bristol"
    )
    reached(18)
    h.locator("step-18", page.get_by_role("textbox", name="Postcode", exact=True)).fill("BS1 4DJ")
    reached(19)
    h.locator("step-19", page.get_by_role("textbox", name="Email address", exact=True)).fill(
        "sam@example"
    )
    reached(20)
    h.locator("step-20", page.get_by_role("button", name="Place order", exact=True)).click()

    # 2. An email address such as "sam.example.com" or "sam@example" is rejected.
    reached(21)
    soft(
        21,
        lambda: expect(page.locator("body")).to_contain_text(
            "Please correct the 1 highlighted field."
        ),
    )

    reached(22)
    h.locator("step-22", page.get_by_role("textbox", name="Postcode", exact=True)).fill("12345")
    reached(23)
    h.locator("step-23", page.get_by_role("button", name="Place order", exact=True)).click()

    # 3. A postcode such as "12345" is rejected.
    reached(24)
    soft(24, lambda: expect(page.locator("body")).to_contain_text("Enter a valid UK postcode"))

    # 4. Whatever I already typed correctly is still filled in after an error.
    reached(25)
    expect(page.locator("body")).to_contain_text(data.name)
