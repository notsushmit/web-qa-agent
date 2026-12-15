"""The worker loop with a scripted model, against buggy-shop. No live LLM calls."""

import asyncio
import json
import random
from pathlib import Path

import pytest
from conftest import SHOP
from fakes import FakeClock, ScriptedProvider

from web_qa_agent.llm.cassette import Cassette
from web_qa_agent.llm.client import LLMClient
from web_qa_agent.llm.config import load_config
from web_qa_agent.llm.ledger import Ledger
from web_qa_agent.llm.ratelimit import RateLimiter
from web_qa_agent.worker.runner import run_story

pytestmark = pytest.mark.e2e
SEARCH = {"role": "searchbox", "name": "Search products"}


def search(term):
    return [
        {"kind": "fill", "target": SEARCH, "value": term},
        {"kind": "press", "target": SEARCH, "key": "Enter"},
    ]


S02_SCRIPT = [
    *search("mug"),
    {"kind": "expect_visible", "target": {"role": "link", "name": "Speckled Mug"}, "criterion": 1},
    *search("LINEN"),
    {
        "kind": "expect_visible",
        "target": {"role": "link", "name": "Baker's Linen Apron"},
        "criterion": 2,
    },
    *search("baker's"),
    {
        "kind": "expect_visible",
        "target": {"role": "link", "name": "Baker's Linen Apron"},
        "criterion": 3,
    },
    *search("bicycle"),
    {"kind": "expect_text", "text": "Nothing found", "criterion": 4},
    *search("mug"),
    {"kind": "click", "target": {"role": "link", "name": "Speckled Mug"}},
    {
        "kind": "expect_visible",
        "target": {"role": "heading", "name": "Speckled Mug"},
        "criterion": 5,
    },
    {"kind": "done", "reason": "all checked"},
]


def client(tmp_path, mode, script=(), cassette="cassette.json"):
    clock = FakeClock()
    provider = ScriptedProvider([a if isinstance(a, Exception) else json.dumps(a) for a in script])
    llm = LLMClient(
        load_config(),
        {"gemini": provider},
        RateLimiter(clock),
        Ledger(tmp_path / "ledger.json", clock),
        mode,
        Cassette(tmp_path / cassette),
        clock,
        random.Random(0),
    )
    return llm, provider


def run(tmp_path, story, llm, target=SHOP):
    return asyncio.run(
        run_story(Path("stories/buggy_shop") / story, target, llm=llm, run_root=tmp_path / "runs")
    )


def test_scripted_story_passes_and_replays_identically(tmp_path):
    recorder, provider = client(tmp_path, "record", S02_SCRIPT)
    result, run_dir = run(tmp_path, "S02-search.yaml", recorder)
    assert result.verdict == "pass", (result.reason, result.steps[-1])
    assert sorted(result.criteria) == [1, 2, 3, 4, 5]
    for name in ("verdict.json", "trace.zip", "video.webm", "report.md", "steps.jsonl"):
        assert (run_dir / name).stat().st_size > 0, name
    import zipfile

    assert any(n.endswith(".trace") for n in zipfile.ZipFile(run_dir / "trace.zip").namelist())
    report = (run_dir / "report.md").read_text()
    assert "**Verdict: pass**" in report and "| 5 |" in report and "step 16" in report
    lines = (run_dir / "steps.jsonl").read_text().splitlines()
    assert len(lines) == len(S02_SCRIPT)
    first = json.loads(lines[0])
    assert first["result"]["code"].startswith('page.get_by_role("searchbox"')
    assert first["observation"]["snapshot_tokens"] > 0 and first["llm"]["model"]

    player, _ = client(tmp_path, "replay")
    replayed, _ = run(tmp_path, "S02-search.yaml", player)
    assert replayed.verdict == "pass"
    assert [s["result"]["code"] for s in replayed.steps] == [
        s["result"]["code"] for s in result.steps
    ]
    assert player.summary()["cache_hits"] == len(S02_SCRIPT)


def test_failed_check_is_a_fail_with_evidence(tmp_path):
    llm, _ = client(
        tmp_path,
        "live",
        [
            *search("LINEN"),
            {"kind": "expect_text", "text": "Nothing found", "criterion": 2},
        ],
    )
    result, run_dir = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "fail" and result.evidence["step"] == 3
    assert (run_dir / result.evidence["screenshot"]).exists()
    report = (run_dir / "report.md").read_text()
    assert "## Evidence" in report and "not verified" in report
    assert result.evidence["url"].startswith("/search")


def test_repeated_unresolvable_targets_are_an_agent_error(tmp_path):
    llm, _ = client(
        tmp_path, "live", [{"kind": "click", "target": {"role": "button", "name": "Nope"}}] * 4
    )
    result, _ = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "agent_error" and "4 failed actions" in result.reason
    assert result.steps[0]["result"]["candidates"]


def test_done_without_checks_is_refused_then_an_agent_error(tmp_path):
    llm, provider = client(tmp_path, "live", [{"kind": "done"}, {"kind": "done"}])
    result, _ = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "agent_error" and "without checking" in result.reason
    second_prompt = provider.calls[1][1][-1].content
    assert "done was refused" in second_prompt


def test_claimed_bug_alone_does_not_fail_a_run(tmp_path):
    llm, _ = client(tmp_path, "live", [{"kind": "done", "claimed_bug": "prices look wrong"}] * 2)
    result, _ = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "agent_error" and result.claimed_bug == "prices look wrong"


def test_app_error_on_the_way_is_a_fail(tmp_path):
    llm, _ = client(tmp_path, "live", [])
    result, _ = run(tmp_path, "S02-search.yaml", llm, target=SHOP + "/products/nope")
    assert result.verdict == "fail" and "404" in result.evidence["message"]


def test_typed_url_that_404s_is_not_an_app_error(tmp_path):
    llm, _ = client(
        tmp_path,
        "live",
        [
            {"kind": "goto", "url": "/no-such-page"},
            {"kind": "goto", "url": "/"},
            {"kind": "click", "target": {"role": "button", "name": "Nope"}},
            {"kind": "click", "target": {"role": "button", "name": "Nope"}},
            {"kind": "click", "target": {"role": "button", "name": "Nope"}},
            {"kind": "click", "target": {"role": "button", "name": "Nope"}},
        ],
    )
    result, _ = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "agent_error"


def test_chain_unavailable_is_an_agent_error(tmp_path):
    from web_qa_agent.llm.errors import ProviderError

    llm, _ = client(tmp_path, "live", [ProviderError("auth", "403")] * 6)
    result, _ = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "agent_error" and "LLM unavailable" in result.reason


def test_replay_miss_is_reported(tmp_path):
    player, _ = client(tmp_path, "replay")
    result, _ = run(tmp_path, "S02-search.yaml", player)
    assert result.verdict == "agent_error" and result.cassette_miss


def test_second_early_done_with_some_criteria_checked_is_never_a_pass(tmp_path):
    llm, _ = client(
        tmp_path,
        "live",
        [
            *search("mug"),
            {
                "kind": "expect_visible",
                "target": {"role": "link", "name": "Speckled Mug"},
                "criterion": 1,
            },
            {"kind": "done"},
            {"kind": "done", "claimed_bug": "none"},
        ],
    )
    result, _ = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "agent_error"
    assert "[2, 3, 4, 5]" in result.reason and sorted(result.criteria) == [1]


def test_clean_load_baseline_collects_uncaught_errors(tmp_path):
    from playwright.async_api import async_playwright

    from web_qa_agent.browser.observe import error_signature
    from web_qa_agent.worker.loop import Worker
    from web_qa_agent.worker.settings import WorkerSettings
    from web_qa_agent.worker.story import load_story
    from web_qa_agent.worker.testdata import make_test_data

    async def main():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            worker = Worker(
                load_story(Path("stories/buggy_shop/S02-search.yaml")),
                SHOP,
                page,
                None,
                None,
                None,
                WorkerSettings(),
                make_test_data("S02"),
                9000,
            )
            broken = "data:text/html,<script>throw new Error('widget 12 failed')</script>"
            found = await worker._baseline(broken)
            clean = await worker._baseline(SHOP + "/")
            await browser.close()
            return found, clean

    found, clean = asyncio.run(main())
    assert any(f.endswith(error_signature("widget 99 failed")) for f in found), found
    assert clean == set()


def test_check_replay_compares_against_the_recording_not_the_expected_verdict(tmp_path):
    from web_qa_agent.cli import main

    recorder, _ = client(tmp_path, "record", S02_SCRIPT, cassette="cassettes/S02-none.json")
    result, _ = run(tmp_path, "S02-search.yaml", recorder)
    recorded = tmp_path / "cassettes" / "S02-none.recorded.json"
    assert result.verdict == "pass" and json.loads(recorded.read_text())["verdict"] == "pass"
    args = ["check-replay", "--target", SHOP, "--dir", str(tmp_path / "cassettes")]
    assert main(args) == 0

    tampered = json.loads(recorded.read_text())
    tampered["steps"][2]["code"] = "something else"
    recorded.write_text(json.dumps(tampered))
    assert main(args) == 1
