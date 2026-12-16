"""Deterministic reproduction of failed runs, against buggy-shop (BUG_FLAGS=none). No LLM."""

import asyncio
import json
import shutil

import pytest
from conftest import SHOP
from test_worker import client, run, search

from web_qa_agent.graph.reproduce import classify, reproduce, same_failure

pytestmark = pytest.mark.e2e


def failed_run(tmp_path):
    llm, _ = client(
        tmp_path,
        "live",
        [
            *search("LINEN"),
            {"kind": "expect_text", "text": "Nothing found", "criterion": 2},
        ],
    )
    result, run_dir = run(tmp_path, "S02-search.yaml", llm)
    assert result.verdict == "fail"
    return run_dir


def test_a_deterministic_failure_reproduces_three_times(tmp_path):
    run_dir = failed_run(tmp_path)
    result = asyncio.run(reproduce(run_dir, SHOP))
    assert result["result"] == "reproducible", result
    assert result["point"] == {"kind": "check", "step": 3}
    assert [r["reached"] for r in result["runs"]] == [3, 3, 3]
    script = (run_dir / "repro" / "test_repro.py").read_text()
    assert "reached(3)" in script and "not_to_contain_text" not in script
    assert asyncio.run(reproduce(run_dir, SHOP)) == result  # saved: not run again


def test_a_failure_that_does_not_happen_again_is_not_reproduced(tmp_path):
    run_dir = failed_run(tmp_path)
    steps = [json.loads(line) for line in (run_dir / "steps.jsonl").read_text().splitlines()]
    steps[-1]["action"]["text"] = "Baker's Linen Apron"  # now a check that passes
    (run_dir / "steps.jsonl").write_text("\n".join(json.dumps(s) for s in steps) + "\n")
    assert asyncio.run(reproduce(run_dir, SHOP))["result"] == "not reproduced"


def test_a_replay_that_cannot_reach_the_failure_is_unreplayable(tmp_path):
    run_dir = failed_run(tmp_path)
    copy = tmp_path / "diverged"
    shutil.copytree(run_dir, copy)
    steps = [json.loads(line) for line in (copy / "steps.jsonl").read_text().splitlines()]
    missing = {"role": "button", "name": "Gift wrap", "exact": True, "within": None}
    steps[0]["action"] = {"kind": "click", "target": {"role": "button", "name": "Gift wrap"}}
    steps[0]["result"]["locator"] = missing
    (copy / "steps.jsonl").write_text("\n".join(json.dumps(s) for s in steps) + "\n")
    result = asyncio.run(reproduce(copy, SHOP))
    assert result["result"] == "unreplayable" and set(result["matches"]) == {"diverged"}


def test_classification_rules():
    point = {"kind": "check", "step": 7}
    assert same_failure({"passed": True, "reached": 7, "app_errors": []}, point) == "passed"
    assert same_failure({"passed": False, "reached": 7, "app_errors": []}, point) == "same"
    assert same_failure({"passed": False, "reached": 4, "app_errors": []}, point) == "diverged"
    app = {"kind": "app_error", "step": 5, "message": "HTTP 500"}
    assert same_failure({"passed": False, "reached": 5, "app_errors": ["HTTP 500"]}, app) == "same"
    assert classify(["same"] * 3) == "reproducible"
    assert classify(["same", "passed", "same"]) == "intermittent"
    assert classify(["passed"] * 3) == "not reproduced"
    assert classify(["diverged", "passed", "passed"]) == "unreplayable"
