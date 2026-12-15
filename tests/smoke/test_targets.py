"""Quick checks against a running target: TARGET=buggy-shop|juice-shop, optional TARGET_URL."""

import uuid

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.smoke


def test_buggy_shop_home_is_in_the_accessibility_tree(page, target):
    name, url = target
    if name != "buggy-shop":
        pytest.skip("buggy-shop only")
    page.goto(url)
    expect(page.get_by_role("heading", name="Useful things, well made")).to_be_visible()
    tree = page.locator("body").aria_snapshot()
    assert 'link "Basket (0)"' in tree
    assert 'navigation "Main"' in tree


def test_buggy_shop_checkout_updates_total_for_delivery_method(page, target):
    name, url = target
    if name != "buggy-shop":
        pytest.skip("buggy-shop only")
    page.goto(f"{url}/register")
    page.get_by_label("Your name").fill("Smoke Tester")
    page.get_by_label("Email address").fill(f"smoke-{uuid.uuid4().hex[:8]}@example.com")
    page.get_by_label("Password", exact=True).fill(uuid.uuid4().hex)
    page.get_by_label("Confirm password").fill(
        page.get_by_label("Password", exact=True).input_value()
    )
    page.get_by_role("button", name="Create account").click()
    page.goto(f"{url}/products/speckled-mug")
    page.get_by_label("Quantity").fill("2")
    page.get_by_role("button", name="Add to").click()
    page.goto(f"{url}/checkout")
    expect(page.get_by_role("heading", name="Checkout")).to_be_visible()
    page.get_by_label("Express").check()
    expect(page.locator("#total")).to_have_text("£31.95")


def test_juice_shop_loads_and_dialogs_can_be_dismissed(page, target):
    name, url = target
    if name != "juice-shop":
        pytest.skip("juice-shop only")
    page.goto(url)
    page.get_by_role("button", name="Close Welcome Banner").click()
    page.get_by_role("button", name="dismiss cookie message").click()
    expect(page.get_by_role("button", name="Show/hide account menu")).to_be_visible()
    expect(page.get_by_text("All Products")).to_be_visible()
