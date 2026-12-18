"""Heal and mask evaluation: every compiled buggy-shop test against no flags, each cosmetic
flag and each bug flag its story is meant to catch. Zero LLM calls."""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

import yaml

from web_qa_agent.heal.ladder import settings
from web_qa_agent.llm.config import ROOT

TESTS = ROOT / "tests" / "compiled" / "buggy_shop"
OUT = ROOT / "runs" / "heal-eval"


def cosmetic_flags() -> list[str]:
    truth = yaml.safe_load((ROOT / "eval" / "ground_truth.yaml").read_text())["flags"]
    return sorted(entry["id"] for entry in truth if entry["type"] == "cosmetic")


COSMETIC = cosmetic_flags()


def story_of(test_file: Path) -> str:
    return test_file.stem.removeprefix("test_")


def bug_flags_for(stories: list[str]) -> dict[str, list[str]]:
    truth = yaml.safe_load((ROOT / "eval" / "ground_truth.yaml").read_text())["flags"]
    return {
        entry["id"]: [s for s in stories if s in entry["stories"]]
        for entry in truth
        if entry["type"] == "bug" and any(s in entry["stories"] for s in stories)
    }


def restart_shop(flags: str) -> None:
    env = os.environ | {"BUG_FLAGS": flags, "TEST_HOOKS": "0"}
    subprocess.run(
        ["docker", "compose", "up", "--build", "--wait", "-d", "buggy-shop"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
    )


def run_tests(label: str, target_url: str) -> dict[str, dict]:
    out = OUT / label
    junit = out / "junit.xml"
    env = os.environ | {"TARGET_URL": target_url, "HEAL": "on", "HEAL_LLM": "off"}
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(TESTS),
            "-m",
            "compiled",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:warnings",
            "--output",
            str(out / "artifacts"),
            "--tracing",
            "retain-on-failure",
            f"--junitxml={junit}",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    heals_by_story: dict[str, list] = {}
    for path in (out / "artifacts").glob("*/heals.json"):
        report = json.loads(path.read_text())
        heals_by_story.setdefault(story_of(Path(report["test_file"])), []).extend(report["heals"])
    results = {}
    for case in ET.parse(junit).getroot().iter("testcase"):
        story = story_of(Path(case.get("file") or case.get("classname").replace(".", "/") + ".py"))
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
        message = (
            (failure.get("message") or "").splitlines()[0][:200] if failure is not None else ""
        )
        results[story] = {
            "passed": failure is None,
            "seconds": round(float(case.get("time", 0)), 2),
            "message": message,
            "heals": heals_by_story.get(story, []),
        }
    return results


def classify(result: dict, bug: bool) -> str:
    healed = [h for h in result["heals"] if h["outcome"] in ("healed", "healed, then failed")]
    refused = [h for h in result["heals"] if h["outcome"] == "not healed"]
    if result["passed"]:
        if bug:
            return "masked" if healed else "not exercised"
        return "healed-pass" if healed else "pass"
    if healed:
        return "healed-then-failed"
    return "fail (heal refused)" if refused else "fail"


def agent_seconds(label: str) -> float | None:
    """Wall time of the latest recorded agent run with this label (story-flags)."""
    best = None
    for run in sorted((ROOT / "runs").glob(f"*-{label}")):
        verdict = run / "verdict.json"
        if not verdict.exists() or json.loads(verdict.read_text()).get("llm_mode") != "record":
            continue
        started = datetime.strptime(run.name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        best = verdict.stat().st_mtime - started.timestamp()
    return round(best, 1) if best is not None else None


def ledger_requests() -> int:
    path = ROOT / ".state" / "llm-ledger.json"
    if not path.exists():
        return 0
    return sum(e["requests"] for e in json.loads(path.read_text())["entries"].values())


def evaluate(target_url: str = "http://localhost:8100", progress=print) -> dict:
    tests = sorted(TESTS.glob("test_*.py"))
    stories = [story_of(t) for t in tests]
    bugs = bug_flags_for(stories)
    calls_before = ledger_requests()
    cells: dict[str, dict] = {}
    for flags in ["none", *COSMETIC, *sorted(bugs)]:
        progress(f"running compiled tests with BUG_FLAGS={flags}")
        restart_shop(flags)
        results = run_tests(flags, target_url)
        for story, result in results.items():
            is_bug = flags in bugs
            if is_bug and story not in bugs[flags]:
                continue
            result["class"] = classify(result, is_bug)
            cells.setdefault(story, {})[flags] = result
    restart_shop("none")
    sources = {
        story: json.loads((TESTS / f"{story}.locators.json").read_text())["source"]
        for story in stories
    }
    report = {
        "date": datetime.now(UTC).strftime("%Y-%m-%d"),
        "thresholds": {k: settings()[k] for k in ("threshold", "margin")},
        "weights": settings()["weights"],
        "bug_flags": bugs,
        "cells": cells,
        "sources": sources,
        "agent_seconds": {
            s: agent_seconds(Path(src).name.replace(".recorded.json", ""))
            for s, src in sources.items()
        },
        "llm_requests_during_eval": ledger_requests() - calls_before,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    return report


def matrix_markdown(report: dict) -> str:
    """Test x flag matrix; '-' where a bug flag is not one the test's story should catch."""
    flags = ["none", *COSMETIC, *sorted(report["bug_flags"])]
    lines = ["| Test | " + " | ".join(flags) + " |", "|---" * (len(flags) + 1) + "|"]
    for story, row in sorted(report["cells"].items()):
        cells = [row[f]["class"] if f in row else "-" for f in flags]
        lines.append(f"| {story} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
