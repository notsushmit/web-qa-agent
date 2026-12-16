"""Judge code rules and evidence, with no model calls."""

import json

from web_qa_agent.graph.judge import Judgement, apply_rules, evidence_text
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.story import load_story

EVIDENCE = "1. fill searchbox -> ok\n3. expect_text text='Nothing found' -> failed: no match"
FAIL = {"verdict": "fail", "evidence": {"message": "Locator expected to contain text"}}
APP_ERROR = {"verdict": "fail", "evidence": {"message": "HTTP 500 from GET /search?q=x"}}
PASS = {"verdict": "pass", "evidence": {}}


def judged(label, quote="expect_text text='Nothing found'", unsupported=()):
    return Judgement(label=label, quote=quote, unsupported_criteria=list(unsupported))


def test_real_bug_needs_a_reproducible_failure_or_an_app_error():
    assert (
        apply_rules(judged("real_bug"), FAIL, {"result": "reproducible"}, EVIDENCE)[0] == "real_bug"
    )
    label, problems = apply_rules(judged("real_bug"), FAIL, {"result": "not reproduced"}, EVIDENCE)
    assert label == "unconfirmed" and "reproducible" in problems[0]
    assert apply_rules(judged("real_bug"), APP_ERROR, {"result": "unreplayable"}, EVIDENCE)[0] == (
        "real_bug"
    )


def test_flaky_needs_an_intermittent_reproduction():
    assert apply_rules(judged("flaky"), FAIL, {"result": "intermittent"}, EVIDENCE)[0] == "flaky"
    assert apply_rules(judged("flaky"), FAIL, {"result": "reproducible"}, EVIDENCE)[0] == (
        "unconfirmed"
    )


def test_labels_must_fit_the_outcome_and_quotes_must_be_real():
    assert apply_rules(judged("agent_error"), FAIL, None, EVIDENCE)[0] == "agent_error"
    assert apply_rules(judged("story_ambiguous"), FAIL, {"result": "reproducible"}, EVIDENCE)[
        0
    ] == ("story_ambiguous")
    assert apply_rules(judged("supported_pass"), FAIL, None, EVIDENCE)[0] == "unconfirmed"
    assert apply_rules(judged("real_bug"), PASS, None, EVIDENCE)[0] == "unconfirmed"
    assert apply_rules(judged("unsupported_pass", unsupported=[2]), PASS, None, EVIDENCE)[0] == (
        "unsupported_pass"
    )
    assert apply_rules(judged("unsupported_pass"), PASS, None, EVIDENCE)[0] == "unconfirmed"
    assert apply_rules(judged("supported_pass", unsupported=[2]), PASS, None, EVIDENCE)[0] == (
        "unconfirmed"
    )
    label, problems = apply_rules(
        judged("agent_error", "the tester clicked Buy"), FAIL, None, EVIDENCE
    )
    assert label == "unconfirmed" and "quote" in problems[0]


def test_evidence_shows_flow_criteria_steps_failure_and_reproduction():
    fixture = ROOT / "tests/fixtures/judge/S04-none-double-add"
    story = load_story(ROOT / "stories/buggy_shop/S04-manage-basket.yaml")
    text = evidence_text(
        story, None, fixture, {"result": "reproducible", "matches": ["same", "same", "same"]}
    )
    assert "5. Every time I press" in text and "3. click button" in text
    assert "Failure evidence at /basket" in text and "£50.00" in text
    assert "reproducible (3 of 3 failed the same way)" in text
    assert json.loads((fixture / "verdict.json").read_text())["verdict"] in text


def test_labelled_set_is_complete_and_evidence_builds_for_every_case():
    from web_qa_agent.files import read_finished
    from web_qa_agent.graph.judge import FAILURE_LABELS, PASS_LABELS
    from web_qa_agent.graph.judge_eval import cases, story_for

    found = cases()
    assert len(found) >= 10
    for case in found:
        label = json.loads((case / "label.json").read_text())["expected"]
        verdict = json.loads((case / "verdict.json").read_text())
        allowed = PASS_LABELS if verdict["verdict"] == "pass" else FAILURE_LABELS
        assert label in allowed, case.name
        repro = read_finished(case / "repro" / "reproduction.json", ("result",))
        assert (repro is not None) == (verdict["verdict"] == "fail"), case.name
        text = evidence_text(story_for(verdict), None, case, repro)
        assert "Steps:" in text and len(text) < 12_000, case.name


def test_judge_eval_scores_a_scripted_judge(tmp_path):
    import asyncio
    import random

    from fakes import FakeClock, ScriptedProvider

    from web_qa_agent.graph.judge_eval import cases, evaluate
    from web_qa_agent.llm.cassette import Cassette
    from web_qa_agent.llm.client import LLMClient
    from web_qa_agent.llm.config import load_config
    from web_qa_agent.llm.ledger import Ledger
    from web_qa_agent.llm.ratelimit import RateLimiter

    replies = []
    for case in cases():
        expected = json.loads((case / "label.json").read_text())["expected"]
        quote = json.loads((case / "verdict.json").read_text())["verdict"]
        unsupported = [1] if expected == "unsupported_pass" else []
        replies.append(
            json.dumps(
                {
                    "label": expected,
                    "quote": f"Result: {quote}",
                    "unsupported_criteria": unsupported,
                }
            )
        )
    clock = FakeClock()
    llm = LLMClient(
        load_config().for_role("judge"),
        {"gemini": ScriptedProvider(replies)},
        RateLimiter(clock),
        Ledger(tmp_path / "l.json", clock),
        "live",
        Cassette(tmp_path / "c.json"),
        clock,
        random.Random(0),
    )
    report = asyncio.run(evaluate(llm=llm))
    assert report["correct"] == report["cases"], [r for r in report["rows"] if not r["correct"]]


def test_fast_mode_credits_only_criteria_the_audit_supports(tmp_path):
    import shutil

    from web_qa_agent.graph.fast import asserted_criteria

    test = tmp_path / "test_S02.py"
    shutil.copy(ROOT / "tests/compiled/buggy_shop/test_S02.py", test)
    sidecar = json.loads((ROOT / "tests/compiled/buggy_shop/S02.locators.json").read_text())
    sidecar.pop("audit", None)
    (tmp_path / "S02.locators.json").write_text(json.dumps(sidecar))
    assert asserted_criteria(test) == set()  # no audit, no credit

    sidecar["audit"] = {"label": "unsupported_pass", "unsupported_criteria": [2]}
    (tmp_path / "S02.locators.json").write_text(json.dumps(sidecar))
    assert asserted_criteria(test) == {1, 3, 4, 5}  # criterion 2 is not credited

    sidecar["audit"] = {"label": "unconfirmed", "unsupported_criteria": []}
    (tmp_path / "S02.locators.json").write_text(json.dumps(sidecar))
    assert asserted_criteria(test) == set()
