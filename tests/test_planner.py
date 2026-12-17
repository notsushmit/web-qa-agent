"""Planner validation, repair, fallback, stable ids and caching. No browser, no live calls."""

import asyncio
import json
import random

import pytest
from fakes import FakeClock, ScriptedProvider

from web_qa_agent.graph import planner
from web_qa_agent.llm.cassette import Cassette
from web_qa_agent.llm.client import LLMClient
from web_qa_agent.llm.config import ROOT, load_config
from web_qa_agent.llm.ledger import Ledger
from web_qa_agent.llm.ratelimit import RateLimiter
from web_qa_agent.worker.story import load_story

S07 = load_story(ROOT / "stories/buggy_shop/S07-checkout-validation.yaml")


@pytest.fixture(autouse=True)
def plans_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_QA_PLANS", str(tmp_path / "plans"))


def client(tmp_path, replies):
    clock = FakeClock()
    provider = ScriptedProvider(replies)
    llm = LLMClient(
        load_config(),
        {"gemini": provider},
        RateLimiter(clock),
        Ledger(tmp_path / "l.json", clock),
        "record",
        Cassette(tmp_path / "c.json"),
        clock,
        random.Random(0),
    )
    return llm, provider


def plan(flows):
    return json.dumps({"flows": flows})


GOOD = plan(
    [
        {
            "criteria": [2],
            "preconditions": ["at_checkout"],
            "instruction": "Submit sam.example.com, check it is refused, then sam@example, "
            "with everything else valid each time.",
        },
        {
            "criteria": [1, 4],
            "preconditions": ["signed_in_shopper", "item_in_basket(Speckled Mug)"],
            "instruction": "Submit an empty form, check errors, then typed fields remain.",
        },
        {
            "criteria": [3],
            "preconditions": ["at_checkout"],
            "instruction": "Check out with postcode 12345 and everything else valid.",
        },
    ]
)


def test_plan_is_validated_numbered_stably_and_cached(tmp_path):
    llm, provider = client(tmp_path, [GOOD])
    first = asyncio.run(planner.plan_story(S07, llm))
    assert first["source"] == "planner"
    assert [(f["id"], f["criteria"]) for f in first["flows"]] == [
        ("S07-F1", [1, 4]),
        ("S07-F2", [2]),
        ("S07-F3", [3]),
    ]
    again = asyncio.run(planner.plan_story(S07, llm))
    assert again == first and len(provider.calls) == 1  # cached: no second call
    saved = tmp_path / "plans" / "buggy_shop" / "S07.json"
    assert json.loads(saved.read_text())["key"] == first["key"]


def test_invalid_plan_gets_one_repair_then_falls_back_to_the_whole_story(tmp_path):
    missing = plan([{"criteria": [1], "instruction": "Only the first criterion, nothing more."}])
    llm, provider = client(tmp_path, [missing, GOOD])
    repaired = asyncio.run(planner.plan_story(S07, llm))
    assert repaired["source"] == "planner" and "criteria [2, 3, 4]" in repaired["notes"][0]
    assert "That plan is invalid" in provider.calls[1][1][-1].content

    (tmp_path / "plans").rename(tmp_path / "old")
    too_many = plan(
        [
            {"criteria": [c], "instruction": "One criterion per flow, five of them."}
            for c in (1, 2, 3, 4, 4)
        ]
    )
    llm, _ = client(tmp_path, [missing, too_many])
    fallback = asyncio.run(planner.plan_story(S07, llm))
    assert fallback["source"] == "fallback"
    assert fallback["flows"] == [
        {
            "id": "S07-F1",
            "story_id": "S07",
            "criteria": [1, 2, 3, 4],
            "preconditions": [],
            "instruction": "Check the whole story as written.",
        }
    ]


def test_cache_key_changes_with_the_story_or_the_target_description():
    description = "a shop"
    key = planner.plan_key(S07, description)
    assert key == planner.plan_key(S07, description)
    assert key != planner.plan_key(S07, "another shop")
    changed = S07.model_copy(update={"acceptance_criteria": [*S07.acceptance_criteria, "new"]})
    assert key != planner.plan_key(changed, description)


def test_flow_prompt_names_its_criteria_and_whole_story_prompt_is_unchanged():
    from web_qa_agent.browser.observe import Observation
    from web_qa_agent.worker.prompt import build_messages
    from web_qa_agent.worker.story import Flow
    from web_qa_agent.worker.testdata import make_test_data

    obs = Observation("http://x/", "t", "- main", 0, 0, [])
    data = make_test_data("S07")
    whole = build_messages(S07, data, [], obs, "- main", "/", 1, 40, set(), [], 4, [])
    flow = Flow(
        id="S07-F2",
        story_id="S07",
        criteria=[2],
        preconditions=["signed-in shopper"],
        instruction="Submit with email sam@example only.",
    )
    part = build_messages(S07, data, [], obs, "- main", "/", 1, 40, set(), [], 4, [], flow)
    assert "FLOW" not in whole[1].content and "4. Whatever I already typed" in whole[1].content
    assert "FLOW S07-F2" in part[1].content and "Set up first" in part[1].content
    assert "2. An email address" in part[1].content and "1. Submitting" not in part[1].content
    assert "Still to check: 2" in part[1].content


def test_both_mode_explores_only_flows_the_compiled_test_does_not_assert():
    from pathlib import Path

    from web_qa_agent.graph.events import EventLog
    from web_qa_agent.graph.nodes import build_nodes
    from web_qa_agent.graph.runtime import Runtime

    runtime = Runtime(
        Path("/tmp"),
        None,
        None,
        None,
        None,
        None,
        EventLog(Path("/tmp/web-qa-test-events.jsonl"), "t"),
    )
    dispatch = build_nodes(runtime)["dispatch"]
    flows = [{"id": "S07-F1", "criteria": [1, 4]}, {"id": "S07-F2", "criteria": [2]}]
    state = {
        "mode": "both",
        "target_url": "x",
        "bug_flags": "none",
        "seed": "0",
        "plans": {"S07": {"flows": flows}},
        "stories": {"S07": {}},
        "compiled": {"S07": {"status": "pass", "asserted": [1, 2, 3]}},
        "results": {},
    }
    assert [s.arg["flow"]["id"] for s in dispatch(state)] == ["S07-F1"]  # 4 is not asserted
    assert dispatch({**state, "mode": "fast"}) == "collect"
    failed = {
        **state,
        "mode": "fast",
        "compiled": {"S07": {"status": "healed-then-failed", "asserted": [1, 2, 3, 4]}},
    }
    assert len(dispatch(failed)) == 2
    assert len(dispatch({**state, "mode": "explore", "compiled": {}})) == 2


def test_fast_mode_credits_a_compiled_pass_only_to_flows_it_asserts():
    from web_qa_agent.graph.nodes import fast_outcomes

    flows = [
        {"id": "S07-F1", "criteria": [1, 4]},
        {"id": "S07-F2", "criteria": [2]},
        {"id": "S07-F3", "criteria": [3]},
    ]
    result = {
        "status": "healed-pass",
        "asserted": [1, 2, 3],
        "seconds": 2.0,
        "test": "tests/compiled/buggy_shop/test_S07.py",
        "heals": [{}],
    }
    outcomes = fast_outcomes("S07", flows, result)
    assert {k: (v["verdict"], v["source"]) for k, v in outcomes.items()} == {
        "S07-F1": ("not_checked", "fast"),
        "S07-F2": ("pass", "compiled"),
        "S07-F3": ("pass", "compiled"),
    }
    assert "does not assert criteria [4]" in outcomes["S07-F1"]["reason"]
    assert fast_outcomes("S07", flows, {**result, "status": "healed-then-failed"}) == {}

    from web_qa_agent.graph.report import label

    assert label(outcomes["S07-F1"]) == "not checked (fast mode)"
    assert label(outcomes["S07-F2"]) == "pass (compiled)"


def test_every_quoted_example_must_be_in_a_flow_for_its_criterion():
    one_example = json.loads(GOOD)
    one_example["flows"][0]["instruction"] = "Submit sam.example.com with everything else valid."
    problems = planner.problems_with(planner.PlanOut(**one_example), S07)
    assert problems == [
        'criterion 2 lists "sam@example", but no flow for it says "sam@example" exactly: '
        "every listed example must be checked"
    ]
    split = json.loads(GOOD)
    split["flows"][0]["instruction"] = "Submit sam.example.com with everything else valid."
    split["flows"].append(
        {"criteria": [2], "preconditions": ["at_checkout"], "instruction": "Submit sam@example."}
    )
    assert planner.problems_with(planner.PlanOut(**split), S07) == []
    # values that differ only by case are separate examples and must both be named
    assert planner.missing_examples('"LINEN" or "linen"', ["search linen twice"]) == ["LINEN"]
    assert planner.missing_examples('press "add to basket"', ["Press Add to basket"]) == []


def test_preconditions_must_use_recipes_when_one_fits():
    free = json.loads(GOOD)
    free["flows"][1]["preconditions"] = ["signed-in shopper", "Speckled Mug in the basket"]
    free["flows"][2]["preconditions"] = ["at_checkout", "item_in_basket", "fly_to_moon"]
    problems = planner.problems_with(planner.PlanOut(**free), S07)
    assert problems == [
        "'signed-in shopper' is what recipe signed_in_shopper does: use the recipe",
        "'Speckled Mug in the basket' is what recipe item_in_basket(<product>) does: use the "
        "recipe",
        "item_in_basket needs an argument: item_in_basket(<product>)",
        "'fly_to_moon' is not a recipe; known: at_checkout, item_in_basket, signed_in_shopper",
    ]
    other = json.loads(GOOD)
    other["flows"][1]["preconditions"] = ["not signed in", "the basket is empty"]
    assert planner.problems_with(planner.PlanOut(**other), S07) == []


def test_recipe_calls_and_free_text_are_split_and_the_planner_sees_the_recipes():
    from web_qa_agent import recipes

    calls, free = recipes.split(
        "buggy_shop", ["signed_in_shopper", "item_in_basket(Speckled Mug, 2)", "a quiet room"]
    )
    assert calls == [("signed_in_shopper", None), ("item_in_basket", "Speckled Mug, 2")]
    assert free == ["a quiet room"]
    assert recipes.split("juice_shop", ["dismissed_banners"])[0] == [("dismissed_banners", None)]
    assert recipes.recipes_for("no_such_target") == {}
    user = planner.messages_for(S07, "A shop.")[1].content
    assert "- at_checkout:" in user and "- item_in_basket(<product>):" in user
