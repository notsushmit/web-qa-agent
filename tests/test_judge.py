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

    from web_qa_agent.files import read_finished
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
        repro = read_finished(case / "repro" / "reproduction.json") or {}
        baseline = (repro.get("baseline") or {}).get("result", "")
        replies.append(
            json.dumps(
                {
                    "label": expected,
                    "quote": f"Result: {quote}",
                    "baseline_quote": f"Baseline result: {baseline}" if baseline else "",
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


PASSES = {"result": "reproducible", "baseline": {"result": "passes_on_baseline", "run": {}}}
FAILS = {
    "result": "reproducible",
    "baseline": {"result": "fails_on_baseline", "match": "same", "run": {"reached": 3}},
}
NONE = {"result": "reproducible", "baseline": {"result": "no_baseline"}}


def with_baseline(label, base, quote="expect_text text='Nothing found'"):
    return Judgement(label=label, quote=quote, baseline_quote=f"Baseline result: {base}")


def evidence_with(reproduction):
    from web_qa_agent.graph.reproduce import baseline_line

    return EVIDENCE + "\n" + (baseline_line(reproduction) or "")


def test_real_bug_needs_the_steps_to_pass_on_the_baseline():
    ok = apply_rules(
        with_baseline("real_bug", "passes_on_baseline"), FAIL, PASSES, evidence_with(PASSES)
    )
    assert ok == ("real_bug", [])
    label, problems = apply_rules(
        with_baseline("real_bug", "fails_on_baseline"), FAIL, FAILS, evidence_with(FAILS)
    )
    assert label == "unconfirmed" and "baseline too" in problems[0]
    # an app error counts on its own, but never when the baseline fails the same way
    assert (
        apply_rules(
            with_baseline("real_bug", "passes_on_baseline"),
            APP_ERROR,
            {**PASSES, "result": "unreplayable"},
            evidence_with(PASSES),
        )[0]
        == "real_bug"
    )
    assert (
        apply_rules(
            with_baseline("real_bug", "fails_on_baseline"), APP_ERROR, FAILS, evidence_with(FAILS)
        )[0]
        == "unconfirmed"
    )
    # no baseline: the rules are as before
    assert apply_rules(judged("real_bug"), FAIL, NONE, EVIDENCE)[0] == "real_bug"


def test_pre_existing_needs_a_failure_on_the_baseline():
    assert (
        apply_rules(
            with_baseline("pre_existing", "fails_on_baseline"), FAIL, FAILS, evidence_with(FAILS)
        )[0]
        == "pre_existing"
    )
    assert (
        apply_rules(
            with_baseline("pre_existing", "passes_on_baseline"), FAIL, PASSES, evidence_with(PASSES)
        )[0]
        == "unconfirmed"
    )
    assert apply_rules(judged("pre_existing"), FAIL, NONE, EVIDENCE)[0] == "unconfirmed"
    for label in ("agent_error", "story_ambiguous"):
        assert (
            apply_rules(
                with_baseline(label, "fails_on_baseline"), FAIL, FAILS, evidence_with(FAILS)
            )[0]
            == label
        )


def test_the_baseline_result_must_be_quoted():
    label, problems = apply_rules(judged("agent_error"), FAIL, FAILS, evidence_with(FAILS))
    assert label == "unconfirmed" and "baseline result is not quoted" in problems[0]
    wrong = with_baseline("agent_error", "passes_on_baseline")
    assert apply_rules(wrong, FAIL, FAILS, evidence_with(FAILS))[0] == "unconfirmed"


def test_baseline_evidence_reads_plainly():
    from web_qa_agent.graph.reproduce import baseline_line

    assert baseline_line(NONE) is None and baseline_line(None) is None
    assert "the failure is new" in baseline_line(PASSES)
    run = {"reached": 9, "message": "AssertionError: x", "soft_failures": []}
    line = baseline_line({"baseline": {"result": "fails_on_baseline", "match": "same", "run": run}})
    assert line.startswith("Baseline result: fails_on_baseline") and "step 9" in line
    soft = {"reached": 9, "soft_failures": [{"step": 6, "message": "Nothing found"}]}
    line = baseline_line({"baseline": {"result": "passes_on_baseline", "run": soft}})
    assert "earlier checks that failed there but passed on the target: step 6" in line


def test_fixture_baselines_match_the_ground_truth():
    """Every labelled real bug passes on the baseline; every non-bug failure fails there too."""
    from web_qa_agent.files import read_finished
    from web_qa_agent.graph.judge_eval import cases

    for case in cases():
        expected = json.loads((case / "label.json").read_text())["expected"]
        repro = read_finished(case / "repro" / "reproduction.json")
        if repro is None:
            continue
        baseline = repro["baseline"]["result"]
        want = "passes_on_baseline" if expected == "real_bug" else "fails_on_baseline"
        assert baseline == want, case.name


def test_a_real_bug_whose_baseline_pass_needed_heals_is_marked_baseline_healed():
    from web_qa_agent.files import read_finished
    from web_qa_agent.graph.judge import baseline_healed
    from web_qa_agent.graph.report import judge_cell
    from web_qa_agent.graph.reproduce import healed_steps

    clean = {**PASSES, "baseline": {**PASSES["baseline"], "run": {"heals": []}}}
    healed_run = {
        "heals": [{"step": "step-04", "outcome": "healed"}, {"step": "x", "outcome": "not healed"}]
    }
    healed = {**PASSES, "baseline": {**PASSES["baseline"], "run": healed_run}}
    assert healed_steps(healed_run) == 1
    assert not baseline_healed("real_bug", clean)
    assert baseline_healed("real_bug", healed)
    # only a real_bug resting on a baseline pass is marked
    assert not baseline_healed("unconfirmed", healed)
    fails = {**FAILS, "baseline": {**FAILS["baseline"], "run": healed_run}}
    assert not baseline_healed("real_bug", fails)
    cell = judge_cell(
        {"label": "real_bug", "baseline": "passes_on_baseline", "baseline_healed": True}, FAIL
    )
    assert "baseline_healed" in cell
    # the labelled set has one: S04-B03's baseline pass healed the quantity field's locator
    repro = read_finished(
        ROOT / "tests/fixtures/judge/S04-B03-quantity-reverts/repro/reproduction.json"
    )
    assert baseline_healed("real_bug", repro)


def test_opt_in_chain_entries_stay_out_unless_named(monkeypatch):
    from web_qa_agent.graph.judge_eval import judge_config
    from web_qa_agent.llm.config import load_config

    monkeypatch.delenv("LLM_OPT_IN", raising=False)
    names = [e.name for e in load_config().for_role("judge").chain]
    assert "flash-3.8" not in names and names[0] == "flash-lite-3.5"
    monkeypatch.setenv("LLM_OPT_IN", "flash-3.8")
    assert load_config().for_role("judge").chain[0].name == "flash-3.8"
    monkeypatch.delenv("LLM_OPT_IN")
    assert [e.name for e in judge_config("flash-3.8").chain] == ["flash-3.8"]


def test_a_pass_with_a_bug_note_or_an_unsupported_label_is_suspect():
    from web_qa_agent.graph.nodes import suspect_reasons

    agent_pass = {"source": "agent", "verdict": "pass", "claimed_bug": None}
    assert suspect_reasons(agent_pass, {"label": "supported_pass"}) == []
    noted = {**agent_pass, "claimed_bug": "accepted sam@example"}
    assert suspect_reasons(noted, {"label": "supported_pass"}) == [
        "the tester noted a bug: accepted sam@example"
    ]
    unsupported = {"label": "unsupported_pass", "unsupported_criteria": [2]}
    assert suspect_reasons(agent_pass, unsupported) == [
        "the judge found criteria its checks do not test: 2"
    ]
    assert len(suspect_reasons(noted, unsupported)) == 2
    assert suspect_reasons(noted, None)  # no judge: the note alone is enough
    # failures, compiled passes and set-up failures are never suspect
    assert suspect_reasons({**noted, "verdict": "fail"}, unsupported) == []
    assert suspect_reasons({**noted, "source": "compiled"}, unsupported) == []
    # the judge audits a suspect like any pass
    label, problems = apply_rules(
        judged("supported_pass", quote="Result: pass"),
        {"verdict": "suspect", "evidence": {}},
        None,
        "Result: pass (every criterion has a passing check)",
    )
    assert (label, problems) == ("supported_pass", [])


def test_a_suspect_baseline_lists_every_difference():
    from web_qa_agent.graph.reproduce import suspect_baseline, suspect_line

    same = suspect_baseline({"passed": True, "reached": 6, "soft_failures": [], "heals": []})
    assert same["result"] == "passes_on_baseline"
    soft = {"passed": True, "reached": 6, "soft_failures": [{"step": 5, "message": "4 found"}]}
    assert suspect_baseline(soft)["result"] == "fails_on_baseline"
    stopped = {"passed": False, "reached": 8, "message": "Timeout", "soft_failures": []}
    assert suspect_baseline(stopped)["result"] == "fails_on_baseline"
    assert suspect_baseline({"passed": False, "setup_failed": "x"})["result"] == "no_baseline"
    line = suspect_line(
        {"result": "reproducible", "matches": ["same"] * 3, "baseline": suspect_baseline(soft)}
    )
    assert "3/3 passed again" in line and "differs on the baseline: step 5 (4 found)" in line


def test_behaviour_changed_is_computed_from_the_replay_and_the_baseline():
    from web_qa_agent.graph.reproduce import behaviour_change

    def repro(point, baseline, target_errors=()):
        return {
            "point": point,
            "runs": [{"app_errors": list(target_errors)}],
            "baseline": baseline,
        }

    check = {"kind": "check", "step": 4}
    passed_there = {"result": "passes_on_baseline", "run": {"passed": True, "app_errors": []}}
    same_there = {
        "result": "fails_on_baseline",
        "match": "same",
        "run": {"passed": False, "reached": 4, "app_errors": [], "soft_failures": []},
    }
    assert behaviour_change(repro(check, passed_there))["changed"] is True
    assert behaviour_change(repro(check, same_there))["changed"] is False
    # an earlier check that passed on the target but failed on the baseline is a difference
    soft = {
        **same_there,
        "run": {**same_there["run"], "soft_failures": [{"step": 2, "message": "x"}]},
    }
    assert "step 2 passed on the target" in behaviour_change(repro(check, soft))["how"]
    # a different HTTP error is a difference
    error = {"kind": "app_error", "step": 2}
    same_error = {
        **same_there,
        "run": {**same_there["run"], "app_errors": ["HTTP 500 from GET /x"]},
    }
    assert behaviour_change(repro(error, same_error, ["HTTP 500 from GET /x"]))["changed"] is False
    other = {**same_there, "run": {**same_there["run"], "app_errors": ["HTTP 404 from GET /x"]}}
    assert (
        "HTTP errors differ"
        in behaviour_change(repro(error, other, ["HTTP 500 from GET /x"]))["how"]
    )
    # a pass whose steps fail on the baseline
    passing = {"kind": "pass", "step": 6}
    differs = {
        "result": "fails_on_baseline",
        "run": {
            "passed": True,
            "app_errors": [],
            "soft_failures": [{"step": 5, "message": "4 found"}],
        },
    }
    assert behaviour_change(repro(passing, differs))["changed"] is True
    assert behaviour_change(repro(passing, passed_there))["changed"] is False
    # nothing to compare
    assert behaviour_change(None)["changed"] is None
    none = {"result": "no_baseline", "reason": "the target declares no baseline"}
    assert behaviour_change(repro(check, none))["changed"] is None
    failed_setup = {"result": "no_baseline", "run": {"setup_failed": "x"}}
    assert behaviour_change(repro(check, failed_setup))["changed"] is None


def test_a_suspect_is_judged_again_with_the_failure_labels():
    suspect = {"verdict": "suspect", "evidence": {}, "suspect": ["the tester noted a bug: x"]}
    replayed = {"result": "reproducible", "point": {"kind": "pass", "step": 6}}
    differs = {
        **replayed,
        "baseline": {"result": "fails_on_baseline", "run": {"passed": False, "reached": 8}},
    }
    same = {**replayed, "baseline": {"result": "passes_on_baseline", "run": {"passed": True}}}
    from web_qa_agent.graph.reproduce import baseline_line

    def rules(label, reproduction):
        line = baseline_line(reproduction)
        judgement = Judgement(
            label=label, quote="Result: suspect", baseline_quote=line.split(" (")[0]
        )
        evidence = f"Result: suspect (every check passed)\n\n{line}"
        return apply_rules(judgement, suspect, reproduction, evidence, "suspect")

    assert "behave differently there" in baseline_line(differs)
    assert rules("real_bug", differs) == ("real_bug", [])
    assert rules("real_bug", same)[0] == "unconfirmed"
    assert rules("pre_existing", same) == ("pre_existing", [])
    assert rules("pre_existing", differs)[0] == "unconfirmed"
    assert rules("supported_pass", differs)[0] == "unconfirmed"  # pass labels are not allowed
