"""Eval harness: ground truth, campaign plan and metrics, with no browser and no model."""

from web_qa_agent.eval.truth import load_flags, steps_broken_by


def test_cosmetic_flags_list_the_compiled_steps_their_pattern_finds():
    """Keeps ground_truth.yaml honest when the compiled tests are regenerated."""
    for flag in load_flags().values():
        if flag.type == "cosmetic":
            assert steps_broken_by(flag) == flag.compiled, flag.id


def test_bugs_name_criteria_of_their_own_stories():
    flags = load_flags()
    for flag in flags.values():
        if flag.type == "bug":
            assert set(flag.criteria) == set(flag.stories), flag.id
    assert flags["B05"].matches("S02", [2]) and not flags["B05"].matches("S02", [4])
    assert flags["B09"].matches("S06", [4])  # no criteria listed: any criterion of the story
    assert not flags["B01"].matches("S04", [1])


def test_bug_groups_never_share_a_story_and_b10_runs_alone():
    import pytest

    from web_qa_agent.eval.plan import check_groups, group_bugs

    flags = load_flags()
    groups = group_bugs(flags)
    check_groups(groups, flags)
    assert ["B10"] in groups
    assert sorted(g for group in groups for g in group) == [f"B{n:02d}" for n in range(1, 11)]
    with pytest.raises(ValueError, match="shares stories"):
        check_groups(
            [["B01", "B08"], ["B02", "B03", "B04", "B05", "B06", "B07", "B09"], ["B10"]], flags
        )
    with pytest.raises(ValueError, match="intermittent"):
        check_groups(
            [["B10", "B01"], ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B09"]], flags
        )


def test_the_campaign_covers_every_configuration_three_times(monkeypatch, tmp_path):
    from web_qa_agent.eval import plan

    monkeypatch.setattr(plan, "HELDOUT_TRUTH", tmp_path / "absent.yaml")
    campaign = plan.build()
    runs = campaign["runs"]
    assert runs[0]["id"] == "heal" and runs[0]["estimate"]["calls"] == 0
    live = [r for r in runs if r["kind"] != "heal"]
    assert {r["repeat"] for r in live} == {1, 2, 3}
    configs = {r["config"] for r in live}
    assert {"none", "cosmetic"} <= configs and not any(c == "heldout" for c in configs)
    none = next(r for r in live if r["config"] == "none")
    assert len(none["stories"]) == 12 and none["flags"] == []
    for run in live:
        if run["kind"] == "bug_group":  # each group explores only its bugs' stories
            flags = load_flags()
            assert set(run["stories"]) == {s for f in run["flags"] for s in flags[f].stories}
    assert campaign["estimate"]["days"] >= 1
    assert campaign["prompts"]["worker"]["version"] == "2"
    # held-out runs appear only when the held-out truth file exists (its content is not read)
    present = tmp_path / "heldout_truth.yaml"
    present.write_text("not read at plan time")
    monkeypatch.setattr(plan, "HELDOUT_TRUTH", present)
    assert any(r["config"] == "heldout" for r in plan.build()["runs"])


def flow(story, criteria, verdict="pass", label="supported_pass", baseline=None, changed=False):
    return {
        "story": story,
        "criteria": criteria,
        "verdict": verdict,
        "label": label,
        "baseline": baseline,
        "behaviour_changed": changed,
        "behaviour_how": "x" if changed else "same",
        "llm": {"calls": 5, "provider_requests": 5, "input_tokens": 100, "output_tokens": 10},
        "seconds": 3.0,
    }


def summary(run_id, kind, flags, flows, repeat=1):
    return {
        "run": {
            "id": run_id,
            "config": run_id,
            "kind": kind,
            "repeat": repeat,
            "flags": flags,
            "stories": [],
            "seed": "1",
        },
        "prompts": {"worker": {"version": "2", "sha256": "x"}},
        "seconds": 10.0,
        "suite_seconds": 9.0,
        "llm": {
            "calls": 10,
            "provider_requests": 10,
            "input_tokens": 200,
            "output_tokens": 20,
            "by_role": {"worker": 8, "judge": 2},
            "by_model": {"m": 10},
        },
        "valid": True,
        "flows": flows,
    }


def test_bug_outcomes_follow_the_definitions_in_order():
    from web_qa_agent.eval.metrics import bug_outcome

    b05 = load_flags()["B05"]  # S02, criteria 2 and 3
    assert bug_outcome(b05, {"S02-F2": flow("S02", [2], "fail", "real_bug", changed=True)})[0] == (
        "caught_confirmed"
    )
    assert (
        bug_outcome(b05, {"S02-F2": flow("S02", [2], "pass", "supported_pass", changed=True)})[0]
        == "caught_behaviour"
    )
    assert bug_outcome(b05, {"S02-F2": flow("S02", [3], "suspect", "agent_error")})[0] == (
        "flagged_only"
    )
    assert (
        bug_outcome(b05, {"S02-F2": flow("S02", [2], "fail", "unconfirmed")})[0] == "flagged_only"
    )
    assert bug_outcome(b05, {"S02-F2": flow("S02", [2], "pass")})[0] == "missed"
    # a flow on another criterion of the story does not count
    assert bug_outcome(b05, {"S02-F4": flow("S02", [4], "fail", "real_bug")}) == (
        "not_exercised",
        "no matching flow was planned",
    )
    outcome, why = bug_outcome(b05, {"S02-F2": flow("S02", [2], "setup_failed", None)})
    assert outcome == "not_exercised" and "setup_failed" in why


def test_false_alarms_noise_and_judge_truth():
    from web_qa_agent.eval.metrics import alarms_and_noise, all_flags, judge_accuracy

    flags = all_flags(heldout=False)
    runs = [
        summary(
            "none-r1",
            "no_flags",
            [],
            {
                "S02-F1": flow("S02", [1], "fail", "real_bug", "fails_on_baseline"),  # false alarm
                "S02-F2": flow("S02", [2], "pass", changed=True),  # noise
                "S04-F1": flow("S04", [1], "fail", "agent_error", "fails_on_baseline"),
            },
        ),
        summary(
            "bugs-g2-r1",
            "bug_group",
            ["B07", "B08"],
            {
                "S02-F3": flow(
                    "S02", [3], "fail", "real_bug", "passes_on_baseline", True
                ),  # caught
                "S02-F1": flow("S02", [1], "fail", "real_bug", "passes_on_baseline", True),  # false
                "S05-F3": flow("S05", [3], "fail", "pre_existing", "fails_on_baseline"),  # to label
            },
        ),
    ]
    alarms = alarms_and_noise(runs, flags)
    assert alarms["false_alarms"] == 2 and alarms["noise"] == 1
    assert alarms["by_kind"]["no_flags"]["false_alarm_rate"] == round(1 / 3, 3)
    assert [u["flow"] for u in alarms["unattributed"]] == ["S02-F1"]
    judge = judge_accuracy(runs, flags)
    assert judge["auto_labelled"] == 5 and judge["to_label"] == 1
    assert judge["right"] == 3  # the two false alarms are wrong
    assert judge["confusion"]["bug|real_bug"] == 1


def test_heal_metrics_count_expected_breaks_and_masking():
    from web_qa_agent.eval.metrics import all_flags, heal_metrics

    flags = all_flags(heldout=False)
    heals = lambda *records: [{"step": s, "outcome": o} for s, o in records]  # noqa: E731
    report = {
        "cells": {
            "S07": {
                "none": {"passed": True, "heals": [], "class": "pass", "message": ""},
                "C06": {
                    "passed": False,
                    "class": "fail",
                    "message": "x",
                    "heals": heals(
                        ("step-03", "healed, then failed"),
                        ("step-11", "healed, then failed"),
                        ("step-23", "not healed"),
                    ),
                },
            },
            "S02": {
                "none": {"passed": True, "heals": [], "class": "pass", "message": ""},
                "C09": {
                    "passed": False,
                    "heals": [],
                    "class": "fail",
                    "message": "AssertionError: Locator expected to contain text 'Nothing'",
                },
                "B05": {"passed": True, "heals": heals(("step-04", "healed")), "class": "masked"},
            },
        }
    }
    metrics = heal_metrics(report, flags)
    assert metrics["per_flag"]["C06"]["healed_then_failed"] == 2
    assert metrics["per_flag"]["C06"]["refused"] == 1
    assert metrics["per_flag"]["C06"]["heal_rate"] == 0.0
    assert metrics["per_flag"]["C09"]["not_healable"] == 1
    assert metrics["masked"] == 1 and metrics["bug_tests"]["B05"]["S02"] == "masked"


def test_a_run_starts_only_if_it_fits_todays_slice_and_the_caps(tmp_path, monkeypatch):
    from web_qa_agent.eval import run as eval_run
    from web_qa_agent.eval.settings import load_settings
    from web_qa_agent.llm.ledger import Ledger

    monkeypatch.setattr(eval_run, "RESULTS", tmp_path)
    settings = load_settings()
    ledger = Ledger(tmp_path / "ledger.json")
    campaign = {"id": "t"}
    small = {"id": "x-r1", "estimate": {"calls": 100}}
    assert eval_run.may_start(campaign, small, settings, ledger) == (True, "")
    for _ in range(390):
        ledger.record_request("flash-lite-3.5")
    for _ in range(300):
        ledger.record_request("flash-lite-3.1")
    # 10 + 100 left; 100 calls x 1.25 margin does not fit
    ok, why = eval_run.may_start(campaign, small, settings, ledger)
    assert not ok and "110 requests left" in why and "Pacific midnight" in why
    huge = {"id": "y-r1", "estimate": {"calls": settings["budget"]["max_calls_per_run"] + 1}}
    assert (
        "max_calls_per_run"
        in eval_run.may_start(campaign, huge, settings, Ledger(tmp_path / "b.json"))[1]
    )
