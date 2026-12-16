"""Healing ladder on small pages, each test with its own sync Playwright browser."""

import json

import pytest
from playwright.sync_api import sync_playwright

from web_qa_agent.heal import Healer
from web_qa_agent.heal.fingerprint import fingerprint
from web_qa_agent.heal.ladder import HealFailed, HealWarning

pytestmark = pytest.mark.e2e


@pytest.fixture
def page():
    """A sync page that is closed with its event loop after each test, so the async browser
    tests in this folder can still start their own loops."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser.new_page()
        browser.close()


PRODUCT = """
<header><nav aria-label="Main"><a href="#">Home</a><a href="#">Shop all</a></nav></header>
<main><h1>Cast Iron Skillet</h1><p>£38.00</p>
<form><label for=q>Quantity</label><input id=q type=number value=1>{button}</form>
<h2>Your basket</h2><p class=total>Subtotal £38.00</p></main>
"""


def healer_for(page, tmp_path, step_id, locator, role, name, assertion=False, monkeypatch=None):
    """Record a fingerprint on the current page and return a Healer that knows it."""
    spec = {"role": role, "name": name, "exact": True, "within": None}
    sidecar = tmp_path / "S99.locators.json"
    step = {
        "kind": "expect_visible" if assertion else "click",
        "assertion": assertion,
        "locator": spec,
        "weak": [],
    }
    step["fingerprint"] = fingerprint(locator, step)
    sidecar.write_text(json.dumps({"steps": {step_id: step}}))
    return Healer(page, sidecar, tmp_path / "out")


def test_renamed_button_heals_and_is_recorded(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("button", name="Add to basket", exact=True)
    healer = healer_for(page, tmp_path, "step-03", original, "button", "Add to basket")
    page.set_content(PRODUCT.format(button="<div><button>Add to bag</button></div>"))
    with pytest.warns(HealWarning, match="Add to bag"):
        healed = healer.locator("step-03", original)
    assert healed.inner_text() == "Add to bag"
    heal = healer.heals[0]
    assert heal["tier"] == "heuristic" and heal["outcome"] == "healed"
    assert heal["new_locator"] == 'page.get_by_role("button", name="Add to bag", exact=True)'
    assert heal["top"] >= 0.6 and heal["candidates"][0]["name"] == "Add to bag"
    healer.finish(failed=False)
    saved = json.loads((tmp_path / "out" / "heals.json").read_text())
    assert saved["heals"][0]["outcome"] == "healed"


def test_exact_match_is_used_untouched(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("button", name="Add to basket", exact=True)
    healer = healer_for(page, tmp_path, "step-03", original, "button", "Add to basket")
    assert healer.locator("step-03", original) is original and healer.heals == []


def test_heal_off_is_plain_playwright(page, tmp_path, monkeypatch):
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("button", name="Add to basket", exact=True)
    healer = healer_for(page, tmp_path, "step-03", original, "button", "Add to basket")
    monkeypatch.setenv("HEAL", "off")
    page.set_content(PRODUCT.format(button="<button>Add to bag</button>"))
    assert Healer(page, healer.sidecar_path).locator("step-03", original) is original


def test_never_heals_across_roles(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("button", name="Add to basket", exact=True)
    healer = healer_for(page, tmp_path, "step-03", original, "button", "Add to basket")
    page.set_content(PRODUCT.format(button='<a href="#">Add to basket</a>'))
    with pytest.raises(HealFailed, match="no candidate with the same role"):
        healer.locator("step-03", original)
    assert healer.heals[0]["outcome"] == "not healed"


def test_assertion_targets_never_heal_by_fuzzy_name(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("heading", name="Your basket", exact=True)
    healer = healer_for(
        page, tmp_path, "step-09", original, "heading", "Your basket", assertion=True
    )
    page.set_content(
        PRODUCT.format(button="<button>Add</button>").replace("Your basket", "Your bag")
    )
    with pytest.raises(HealFailed, match="exactly the same name"):
        healer.locator("step-09", original)


def test_assertion_target_may_move_with_the_same_name(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("main").get_by_role("heading", name="Your basket", exact=True)
    healer = healer_for(
        page, tmp_path, "step-09", original, "heading", "Your basket", assertion=True
    )
    page.set_content(
        PRODUCT.format(button="<button>Add to basket</button>")
        .replace("<h2>Your basket</h2>", "")
        .replace("</main>", "</main><aside><h2>Your basket</h2></aside>")
    )
    with pytest.warns(HealWarning):
        healed = healer.locator("step-09", original)
    assert healed.inner_text() == "Your basket" and healer.heals[0]["outcome"] == "healed"


def test_close_call_refuses_and_reports_candidates(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content("<main><button>Apply code</button></main>")
    original = page.get_by_role("button", name="Apply code", exact=True)
    healer = healer_for(page, tmp_path, "step-05", original, "button", "Apply code")
    page.set_content("<main><button>Apply</button><button>Apple</button></main>")
    with pytest.raises(HealFailed, match="runner-up") as failure:
        healer.locator("step-05", original)
    assert "Top candidates" in str(failure.value) and len(healer.heals[0]["candidates"]) == 2


def test_heal_followed_by_failure_is_reported_as_such(page, tmp_path, monkeypatch):
    monkeypatch.setenv("HEAL", "on")
    page.set_content(PRODUCT.format(button="<button>Add to basket</button>"))
    original = page.get_by_role("button", name="Add to basket", exact=True)
    healer = healer_for(page, tmp_path, "step-03", original, "button", "Add to basket")
    page.set_content(PRODUCT.format(button="<button>Add to bag</button>"))
    with pytest.warns(HealWarning):
        healer.locator("step-03", original)
    healer.finish(failed=True)
    saved = json.loads((tmp_path / "out" / "heals.json").read_text())
    assert saved["heals"][0]["outcome"] == "healed, then failed"
