"""Precondition recipes in the worker and in reproduction, against buggy-shop (BUG_FLAGS=none)
and its baseline (BASELINE_URL, default http://localhost:8101). Scripted models only."""

import asyncio
import json
import os

import pytest
from conftest import SHOP
from playwright.async_api import async_playwright
from test_worker import client

from web_qa_agent.graph.nodes import recipe_setup
from web_qa_agent.graph.reproduce import reproduce
from web_qa_agent.graph.runtime import Runtime
from web_qa_agent.recipes import split
from web_qa_agent.worker.runner import run_in_browser, write_verdict
from web_qa_agent.worker.story import Flow, load_story
from web_qa_agent.worker.testdata import make_test_data

pytestmark = pytest.mark.e2e
BASELINE = os.environ.get("BASELINE_URL", "http://localhost:8101")
S07 = load_story("stories/buggy_shop/S07-checkout-validation.yaml")
POSTCODE = {"role": "textbox", "name": "Postcode"}


@pytest.fixture(autouse=True)
def fresh_shop():
    """Recipes register the flow's fixed test-data user, so each test starts from a reset."""
    from web_qa_agent.worker.runner import reset_target

    assert reset_target(SHOP), "start buggy-shop with TEST_HOOKS=1"


def flow(preconditions, flow_id="S07-F9"):
    return Flow(
        id=flow_id,
        story_id="S07",
        criteria=[3],
        preconditions=preconditions,
        instruction="Enter postcode 12345 and submit.",
    )


async def in_shared_browser(body):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            return await body(browser)
        finally:
            await browser.close()


def run_flow(tmp_path, the_flow, script):
    llm, provider = client(tmp_path, "live", script)
    out = tmp_path / "flows" / the_flow.id
    data = make_test_data(the_flow.id)

    async def body(browser):
        return await run_in_browser(browser, S07, SHOP, llm, out, data, the_flow)

    result = asyncio.run(in_shared_browser(body))
    write_verdict(out, S07, result, SHOP, "none", "0", "live", data, the_flow)
    return result, out, provider


def test_the_agent_starts_in_the_state_the_recipes_made(tmp_path):
    script = [
        {"kind": "expect_url", "url": "/checkout", "criterion": 3},
        {"kind": "done"},
    ]
    result, out, provider = run_flow(tmp_path, flow(["at_checkout"]), script)
    assert result.verdict == "pass", result.reason
    assert result.start_path == "/checkout"
    first_prompt = provider.calls[0][1][1].content
    assert "already set up by a script before your first step" in first_prompt
    assert "You are signed in as" in first_prompt and "1 × Speckled Mug" in first_prompt
    assert "URL: /checkout" in first_prompt
    assert (out / "trace.zip").exists()


def test_a_failing_recipe_is_setup_failed_with_no_model_call(tmp_path):
    result, out, provider = run_flow(tmp_path, flow(["item_in_basket(Gold Bicycle)"]), [])
    assert result.verdict == "setup_failed"
    assert provider.calls == [] and result.steps == []
    assert result.evidence["recipe"] == "item_in_basket(Gold Bicycle)"
    assert result.evidence["step"] == "open the Gold Bicycle page"
    assert (out / result.evidence["screenshot"]).exists()
    assert json.loads((out / "verdict.json").read_text())["verdict"] == "setup_failed"


def test_reproduction_reruns_the_recipes_with_a_fresh_user_each_time(tmp_path):
    the_flow = flow(["signed_in_shopper", "item_in_basket(Speckled Mug)"], "S07-F8")
    failing = [
        {"kind": "goto", "url": "/checkout"},
        {"kind": "expect_text", "text": "Order placed", "criterion": 3},
    ]
    result, out, _ = run_flow(tmp_path, the_flow, failing)
    assert result.verdict == "fail", result.reason
    calls, _ = split("buggy_shop", the_flow.preconditions)

    async def body(browser):
        runtime = Runtime(tmp_path, browser, None, None, None, asyncio.Semaphore(1), None)
        return await reproduce(
            out, SHOP, baseline_url=BASELINE, setup=recipe_setup(runtime, "buggy_shop", calls)
        )

    repro = asyncio.run(in_shared_browser(body))
    assert repro["result"] == "reproducible", repro
    assert repro["matches"] == ["same", "same", "same"]
    # without the recipes the checkout page would redirect to sign-in and fail earlier
    assert [r["reached"] for r in repro["runs"]] == [2, 2, 2]
    assert repro["baseline"]["result"] == "fails_on_baseline"  # the same app: same failure
    states = [out / "repro" / f"run-{n}" / "storage.json" for n in (1, 2, 3)]
    assert all(path.exists() for path in states)
    fingerprints = json.loads((out / "repro" / "locators.json").read_text())
    assert fingerprints["story"] == "S07"


def test_a_baseline_that_cannot_be_reached_is_no_baseline(tmp_path):
    the_flow = flow([], "S07-F7")
    failing = [{"kind": "expect_text", "text": "Order placed", "criterion": 3}]
    result, out, _ = run_flow(tmp_path, the_flow, failing)
    assert result.verdict == "fail"
    repro = asyncio.run(reproduce(out, SHOP, baseline_url="http://127.0.0.1:9"))
    assert repro["result"] == "reproducible"
    assert repro["baseline"]["result"] == "no_baseline"
    assert "could not reach the failing check" in repro["baseline"]["reason"]
    unset = asyncio.run(reproduce(out, SHOP))  # saved: the baseline is not run again
    assert unset == repro


def test_items_added_before_signing_in_stay_in_the_basket(tmp_path):
    """Recipes may run in any order: signing in must not empty a basket filled before it."""
    script = [{"kind": "expect_text", "text": "£24.00", "criterion": 3}, {"kind": "done"}]
    the_flow = flow(["item_in_basket(Speckled Mug, 2)", "at_checkout"], "S07-F6")
    result, _, provider = run_flow(tmp_path, the_flow, script)
    assert result.verdict == "pass", result.reason
    prompt = provider.calls[0][1][1].content
    assert "2 × Speckled Mug, and nothing else" in prompt and "URL: /checkout" in prompt
