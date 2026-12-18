"""The suite graph against buggy-shop (BUG_FLAGS=none) with scripted models. No live calls."""

import asyncio
import json
import random

import pytest
from conftest import SHOP
from fakes import FakeClock, FlowScriptedProvider

from web_qa_agent.graph.events import read_events
from web_qa_agent.graph.suite import run_suite
from web_qa_agent.llm.cassette import Cassette
from web_qa_agent.llm.client import LLMClient
from web_qa_agent.llm.config import load_config
from web_qa_agent.llm.ledger import Ledger
from web_qa_agent.llm.ratelimit import RateLimiter

pytestmark = pytest.mark.e2e
BOX = {"role": "searchbox", "name": "Search products"}


def search(term):
    return [
        {"kind": "fill", "target": BOX, "value": term},
        {"kind": "press", "target": BOX, "key": "Enter"},
    ]


PLAN = {
    "flows": [
        {
            "criteria": [1, 2, 3],
            "preconditions": [],
            "instruction": "Search for mug, LINEN, linen and baker's; check each result.",
        },
        {
            "criteria": [4, 5],
            "preconditions": [],
            "instruction": "Search for bicycle, then search for mug and open the Speckled Mug.",
        },
    ]
}
F1 = [
    *search("mug"),
    {"kind": "expect_visible", "target": {"role": "link", "name": "Speckled Mug"}, "criterion": 1},
    *search("linen"),
    {"kind": "expect_text", "text": "Baker's Linen Apron", "criterion": 2},
    *search("baker's"),
    {"kind": "expect_text", "text": "Baker's Linen Apron", "criterion": 3},
    {"kind": "done"},
]
F2 = [
    *search("bicycle"),
    {"kind": "expect_text", "text": "Nothing found", "criterion": 4},
    *search("mug"),
    {"kind": "click", "target": {"role": "link", "name": "Speckled Mug"}},
    {
        "kind": "expect_visible",
        "target": {"role": "heading", "name": "Speckled Mug"},
        "criterion": 5,
    },
    {"kind": "done"},
]


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_QA_PLANS", str(tmp_path / "plans"))
    return tmp_path


def factory(tmp_path, scripts):
    providers = {}

    def make(role, cassette, resume):
        if role not in scripts and role == "judge":
            return None  # no judge in this test
        clock = FakeClock()
        provider = providers.setdefault(role, FlowScriptedProvider(scripts.get(role, {})))
        return LLMClient(
            load_config(),
            {"gemini": provider},
            RateLimiter(clock),
            Ledger(tmp_path / f"{role}-ledger.json", clock),
            "record",
            Cassette(tmp_path / f"{role}.json"),
            clock,
            random.Random(0),
        )

    return make, providers


def suite(tmp_path, make, mode, run_dir=None, workers=2):
    return asyncio.run(
        run_suite(
            SHOP,
            "stories/buggy_shop",
            mode,
            workers,
            "none",
            "0",
            "S02",
            run_dir or tmp_path / "suite-test",
            make,
        )
    )


def test_explore_runs_flows_in_parallel_and_writes_the_run_folder(isolated):
    scripts = {
        "planner": {None: [json.dumps(PLAN)]},
        "worker": {"S02-F1": [json.dumps(a) for a in F1], "S02-F2": [json.dumps(a) for a in F2]},
    }
    make, providers = factory(isolated, scripts)
    summary, run_dir = suite(isolated, make, "explore")
    assert summary["verdicts"] == {"pass (agent)": 2}, summary["results"]
    for name in (
        "plan.json",
        "suite.json",
        "report.md",
        "judgements.json",
        "events.jsonl",
        "checkpoints.sqlite",
        "flows/S02-F1/steps.jsonl",
        "flows/S02-F2/trace.zip",
        "flows/S02-F1/outcome.json",
        "flows/S02-F2/verdict.json",
    ):
        assert (run_dir / name).exists(), name
    events = read_events(run_dir / "events.jsonl")
    names = {e["event"] for e in events}
    assert {
        "suite.start",
        "node.start",
        "node.end",
        "plan.made",
        "flow.dispatch",
        "flow.end",
        "llm.call",
        "suite.end",
    } <= names
    worker_events = [(e["event"], e["flow"]) for e in events if e.get("node") == "worker"]
    assert [kind for kind, _ in worker_events[:2]] == ["node.start", "node.start"]  # parallel
    assert all(e["flow"] for e in events if e["event"] == "llm.call" and e["role"] == "worker")
    report = (run_dir / "report.md").read_text()
    assert "Mode: **explore**" in report and "| S02-F2 | [4, 5] | pass | agent |" in report
    assert summary["llm"]["by_role"] == {"planner": 1, "worker": len(F1) + len(F2)}

    # Run the same folder again without its checkpoint: finished flows and the cached plan are
    # reused, so nothing is redone and no model is called.
    (run_dir / "checkpoints.sqlite").unlink()
    calls = {role: len(p.calls) for role, p in providers.items()}
    again, _ = suite(isolated, make, "explore", run_dir)
    assert again["verdicts"] == summary["verdicts"]
    assert {role: len(p.calls) for role, p in providers.items()} == calls

    # A flow whose outcome file was cut short (a crash mid-write) is not finished: it runs again.
    outcome = run_dir / "flows" / "S02-F2" / "outcome.json"
    outcome.write_text(outcome.read_text()[:40])
    (run_dir / "checkpoints.sqlite").unlink()
    providers["worker"].scripts["S02-F2"] = [json.dumps(a) for a in F2]
    third, _ = suite(isolated, make, "explore", run_dir)
    assert third["verdicts"] == summary["verdicts"]
    reran = [flow for flow, _ in providers["worker"].calls[calls["worker"] :]]
    assert set(reran) == {"S02-F2"} and len(reran) == len(F2)


def test_fast_mode_uses_the_compiled_test_and_no_model(isolated):
    # S02's compiled test passes, but its audit says criterion 2 is not really supported by the
    # run it came from, so the flow holding criterion 2 is not credited.
    scripts = {
        "planner": {None: [json.dumps(PLAN)]},
        "worker": {"S02-F1": [json.dumps(a) for a in F1]},
    }
    make, providers = factory(isolated, scripts)
    summary, run_dir = suite(isolated, make, "fast")
    assert summary["compiled"] == {"S02": "pass"}
    assert summary["verdicts"] == {"pass (compiled)": 1, "not checked (fast mode)": 1}
    assert summary["results"]["S02-F2"]["source"] == "compiled"  # criteria 4 and 5
    assert "criteria [2]" in summary["results"]["S02-F1"]["reason"]
    assert summary["llm"]["by_role"] == {"planner": 1}  # the plan; no worker calls
    report = (run_dir / "report.md").read_text()
    assert "no agent explored that flow" in report and "Not checked (fast mode)" in report

    both, _ = suite(isolated, make, "both", isolated / "suite-both")
    assert both["verdicts"] == {"pass (compiled)": 1, "pass (agent)": 1}
    assert both["results"]["S02-F1"]["source"] == "agent"
    assert len(providers["planner"].calls) == 1  # plan came from the cache


def test_failed_flows_are_reproduced_before_judging(isolated):
    failing = [*search("LINEN"), {"kind": "expect_text", "text": "Nothing found", "criterion": 2}]
    scripts = {
        "planner": {None: [json.dumps(PLAN)]},
        "worker": {
            "S02-F1": [json.dumps(a) for a in failing],
            "S02-F2": [json.dumps(a) for a in F2],
        },
    }
    make, _ = factory(isolated, scripts)
    summary, run_dir = suite(isolated, make, "explore")
    assert summary["verdicts"] == {"fail (agent)": 1, "pass (agent)": 1}
    assert summary["reproductions"]["S02-F1"]["result"] == "reproducible"
    # a pass is replayed once, after judging, for its baseline comparison (behaviour_changed)
    passed = summary["reproductions"]["S02-F2"]
    assert passed["point"]["kind"] == "pass" and passed["matches"] == ["same"]
    assert passed["baseline"]["result"] == "passes_on_baseline"
    assert (run_dir / "flows/S02-F1/repro/test_repro.py").exists()
    events = [
        e
        for e in read_events(run_dir / "events.jsonl")
        if e["event"] in ("reproduce.result", "judge.decision")
    ]
    order = [(e["event"], e["flow"]) for e in events]  # (this suite has no judge)
    assert order == [("reproduce.result", "S02-F1"), ("reproduce.result", "S02-F2")]
    assert "reproducible (3/3)" in (run_dir / "report.md").read_text()


def test_judge_labels_are_held_to_the_reproduction(isolated):
    failing = [*search("LINEN"), {"kind": "expect_text", "text": "Nothing found", "criterion": 2}]

    def verdict(label, quote):
        return json.dumps({"label": label, "quote": quote, "criterion": 2, "reason": "r"})

    scripts = {
        "planner": {None: [json.dumps(PLAN)]},
        "worker": {
            "S02-F1": [json.dumps(a) for a in failing],
            "S02-F2": [json.dumps(a) for a in F2],
        },
        "judge": {
            "S02-F1": [verdict("flaky", "Nothing found")],
            "S02-F2": [verdict("supported_pass", "Nothing found")],
        },
    }
    make, providers = factory(isolated, scripts)
    summary, run_dir = suite(isolated, make, "explore")
    judged = summary["judgements"]
    assert judged["S02-F1"]["judge_label"] == "flaky"
    assert judged["S02-F1"]["label"] == "unconfirmed"  # reproduced 3/3, so it cannot be flaky
    assert "intermittent" in judged["S02-F1"]["overrides"][0]
    assert judged["S02-F2"]["label"] == "supported_pass"
    events = read_events(run_dir / "events.jsonl")
    assert {e["flow"] for e in events if e["event"] == "judge.override"} == {"S02-F1"}
    # the baseline (the same app here) fails the same way, and the judge did not quote it
    assert summary["reproductions"]["S02-F1"]["baseline"]["result"] == "fails_on_baseline"
    assert judged["S02-F1"]["overrides"][1] == "the baseline result is not quoted from the evidence"
    assert {e["flow"] for e in events if e["event"] == "judge.decision"} == {"S02-F1", "S02-F2"}
    assert (run_dir / "flows/S02-F1/judgement.json").exists()
    assert "| unconfirmed |" in (run_dir / "report.md").read_text()
