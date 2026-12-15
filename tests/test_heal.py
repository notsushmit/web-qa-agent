"""Scoring, guards and apply-heals without a browser."""

import asyncio
import json
import os

import pytest

from web_qa_agent.heal.guard import LLMCallForbidden, forbid_llm_calls
from web_qa_agent.heal.ladder import score, settings

PRINT = {
    "role": "button",
    "name": "Add to basket",
    "tag": "button",
    "label": "",
    "placeholder": "",
    "text": "Add to basket",
    "landmark": {"role": "form", "name": ""},
    "heading": "Cast Iron Skillet",
    "index_in_landmark": 0,
}


def test_score_prefers_the_renamed_control_in_the_same_place():
    weights = settings()["weights"]
    renamed = {**PRINT, "name": "Add to bag", "text": "Add to bag"}
    elsewhere = {
        **PRINT,
        "name": "Search",
        "text": "Search",
        "landmark": {"role": "search", "name": ""},
        "heading": "",
        "index_in_landmark": 0,
    }
    assert score(PRINT, renamed, None, weights)["total"] > 0.8
    assert score(PRINT, elsewhere, None, weights)["total"] < 0.4
    assert "within" not in score(PRINT, renamed, None, weights)
    assert score(PRINT, renamed, False, weights)["within"] == 0.0


def test_config_values_are_sane():
    config = settings()
    assert 0 < config["threshold"] < 1 and 0 < config["margin"] < 0.5
    assert abs(sum(config["weights"].values()) - 1.0) < 1e-9


def test_llm_calls_are_forbidden_inside_compiled_tests(monkeypatch, tmp_path):
    from fakes import FakeClock, FakeProvider
    from pydantic import BaseModel

    from web_qa_agent.llm.cassette import Cassette
    from web_qa_agent.llm.client import LLMClient
    from web_qa_agent.llm.config import load_config
    from web_qa_agent.llm.ratelimit import RateLimiter
    from web_qa_agent.llm.types import Message

    class Answer(BaseModel):
        answer: str

    clock = FakeClock()
    client = LLMClient(
        load_config(),
        {"gemini": FakeProvider()},
        RateLimiter(clock),
        None,
        "replay",
        Cassette(tmp_path / "c.json"),
        clock,
    )
    messages = [Message(role="user", content="hi")]
    monkeypatch.delenv("HEAL_LLM", raising=False)
    with forbid_llm_calls(), pytest.raises(LLMCallForbidden):
        asyncio.run(client.complete(messages, Answer))
    assert "WEB_QA_FORBID_LLM" not in os.environ
    monkeypatch.setenv("HEAL_LLM", "on")
    with forbid_llm_calls():
        assert os.environ["WEB_QA_FORBID_LLM"] == "0"


def test_llm_tier_picks_by_number_through_the_client(monkeypatch, tmp_path):
    import random

    from fakes import FakeClock, ScriptedProvider

    from web_qa_agent.heal import llm_tier
    from web_qa_agent.llm.cassette import Cassette
    from web_qa_agent.llm.client import LLMClient
    from web_qa_agent.llm.config import load_config
    from web_qa_agent.llm.ledger import Ledger
    from web_qa_agent.llm.ratelimit import RateLimiter

    clock = FakeClock()
    provider = ScriptedProvider(['{"choice": 1}', '{"choice": null}', '{"choice": 9}'])
    cassette = Cassette(tmp_path / "heal.json")
    client = LLMClient(
        load_config(),
        {"gemini": provider},
        RateLimiter(clock),
        Ledger(tmp_path / "l.json", clock),
        "record",
        cassette,
        clock,
        random.Random(0),
    )
    monkeypatch.setattr(llm_tier, "build_client", lambda cassette_path: client)

    class FakeHealer:
        sidecar_path = tmp_path / "S04.locators.json"
        llm_calls = 0

    healer = FakeHealer()
    scored = [({}, {"name": "Search"}, 0), ({}, {"name": "Add to bag"}, 1)]
    assert llm_tier.pick(healer, "step-03", PRINT, scored) == 1
    assert llm_tier.pick(healer, "step-03", PRINT, scored) is None
    assert llm_tier.pick(healer, "step-03", PRINT, scored) is None  # out of range is "none"
    assert healer.llm_calls == 3
    assert "Add to bag" in provider.calls[0][1][1].content


OLD = 'page.get_by_role("button", name="Add to basket", exact=True)'
NEW = 'page.get_by_role("button", name="Add to bag", exact=True)'


def test_apply_heals_rewrites_only_the_healed_locator(tmp_path):
    from web_qa_agent.heal.apply import apply_heals

    test = tmp_path / "test_S99.py"
    test.write_text(
        "def test_x(page, h):\n"
        '    h.locator("step-03", page.get_by_role("button", name="Add to basket", exact=True))'
        ".click()\n"
        '    h.locator("step-04", page.get_by_role("link", name="Basket", exact=True)).click()\n'
    )
    sidecar = tmp_path / "S99.locators.json"
    sidecar.write_text(
        json.dumps(
            {
                "steps": {
                    "step-03": {"locator": {}, "fingerprint": {}},
                    "step-04": {"locator": {}, "fingerprint": {}},
                }
            }
        )
    )
    new_spec = {"role": "button", "name": "Add to bag", "exact": True, "within": None}
    heals = tmp_path / "heals.json"
    heals.write_text(
        json.dumps(
            {
                "test_file": str(test),
                "sidecar": str(sidecar),
                "heals": [
                    {
                        "step": "step-03",
                        "outcome": "healed",
                        "old_locator": OLD,
                        "new_locator": NEW,
                        "new_locator_spec": new_spec,
                        "new_fingerprint": {"name": "Add to bag"},
                    },
                    {
                        "step": "step-04",
                        "outcome": "healed, then failed",
                        "new_locator": "x",
                        "new_locator_spec": {},
                    },
                ],
            }
        )
    )
    diff, notes = apply_heals(heals, write=False)
    assert '-    h.locator("step-03", page.get_by_role("button", name="Add to basket"' in diff
    assert '+    h.locator("step-03", page.get_by_role("button", name="Add to bag"' in diff
    assert "step-04: not applied (healed, then failed)" in notes
    assert "Add to basket" in test.read_text()  # dry run wrote nothing
    apply_heals(heals)
    assert 'name="Add to bag"' in test.read_text() and 'name="Basket"' in test.read_text()
    assert json.loads(sidecar.read_text())["steps"]["step-03"]["locator"] == new_spec
