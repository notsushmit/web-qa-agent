"""S07: Get told when my checkout details are wrong

Compiled from a passing agent run: tests/cassettes/buggy_shop/S07-none.recorded.json
Story: stories/buggy_shop/S07-checkout-validation.yaml; recorded with bug flags: none.
Locators go through h.locator(...), which only steps in when a locator stops
matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain
Playwright.

Clean-up applied when compiling:
- dropped step 1: goto superseded by step 2
- dropped step 15: goto superseded by step 16
"""

import re

import pytest
from playwright.sync_api import Page, expect
from web_qa_agent.heal import Healer
from web_qa_agent.worker.testdata import TestData

pytestmark = pytest.mark.compiled


def test_s07_get_told_when_my_checkout_details_are_wrong(page: Page, target_url: str, h: Healer, data: TestData) -> None:
    page.goto(target_url + "/")
    page.goto(target_url + "/checkout")
    page.wait_for_url(re.compile(r"/login\?next=/checkout$"))
    h.locator("step-03", page.get_by_role("textbox", name="Email address", exact=True)).fill(data.email)
    h.locator("step-04", page.get_by_role("textbox", name="Password", exact=True)).fill(data.password)
    h.locator("step-05", page.get_by_role("button", name="Sign in", exact=True)).click()
    page.wait_for_url(re.compile(r"/login$"))
    h.locator("step-06", page.get_by_role("textbox", name="Password", exact=True)).fill(data.password)
    page.goto(target_url + "/checkout")
    page.wait_for_url(re.compile(r"/login\?next=/checkout$"))
    h.locator("step-09", page.get_by_role("link", name="Register for an account", exact=True)).click()
    page.wait_for_url(re.compile(r"/register\?next=/checkout$"))
    h.locator("step-10", page.get_by_role("textbox", name="Your name", exact=True)).fill(data.name)
    h.locator("step-11", page.get_by_role("textbox", name="Email address", exact=True)).fill(data.email)
    h.locator("step-12", page.get_by_role("textbox", name="Password", exact=True)).fill(data.password)
    h.locator("step-13", page.get_by_role("textbox", name="Confirm password", exact=True)).fill(data.password)
    h.locator("step-14", page.get_by_role("button", name="Create account", exact=True)).click()
    page.wait_for_url(re.compile(r"/basket$"))
    page.goto(target_url + "/")
    page.wait_for_url(re.compile(r"/$"))
    h.locator("step-17", page.get_by_role("link", name="Brass Desk Lamp", exact=True)).click()
    page.wait_for_url(re.compile(r"/products/brass-desk-lamp$"))
    h.locator("step-18", page.get_by_role("button", name="Add to basket", exact=True)).click()
    page.goto(target_url + "/basket")
    page.wait_for_url(re.compile(r"/basket$"))
    h.locator("step-20", page.get_by_role("link", name="Go to checkout", exact=True)).click()
    page.wait_for_url(re.compile(r"/checkout$"))
    h.locator("step-21", page.get_by_role("button", name="Place order", exact=True)).click()

    # 1. Submitting an empty form points out each missing field and places no order.
    expect(page.locator("body")).to_contain_text("Please correct the 3 highlighted fields.")

    h.locator("step-23", page.get_by_role("textbox", name="Email address", exact=True)).fill("sam.example.com")
    h.locator("step-24", page.get_by_role("button", name="Place order", exact=True)).click()

    # 2. An email address such as "sam.example.com" or "sam@example" is rejected.
    expect(page.locator("body")).to_contain_text("Enter a valid email address, like name@example.com.")

    h.locator("step-26", page.get_by_role("textbox", name="Postcode", exact=True)).fill("12345")
    h.locator("step-27", page.get_by_role("button", name="Place order", exact=True)).click()

    # 3. A postcode such as "12345" is rejected.
    expect(page.locator("body")).to_contain_text("Enter a valid UK postcode, like BS1 4DJ.")

    # 4. Whatever I already typed correctly is still filled in after an error.
    expect(h.locator("step-29", page.get_by_role("textbox", name="Full name", exact=True))).to_have_value(data.name)
