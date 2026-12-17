"""`make chaos`: replay the recorded suite once clean, then once per fault spec, and say for every
fault what was injected, whether it was recovered, what the recovery cost and whether any result
changed. Runs in replay mode only: every LLM call must come from the cassettes.

A spec may declare flows whose result is meant to change, e.g. a worker that crashes twice:
    [expect]
    "S02-F1" = "infra_error"
Any other change, an unrecovered fault outside those flows, a fault that never fired, or a live
LLM call makes the command fail.
"""

import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from web_qa_agent.faults import LLM_KINDS, STEP_KINDS
from web_qa_agent.files import write_json
from web_qa_agent.graph.events import read_events
from web_qa_agent.graph.expected import conclusions
from web_qa_agent.llm.config import ROOT


def run_suite(suite_args: list[str], run_dir: Path, spec: Path | None) -> int:
    command = [sys.executable, "-m", "web_qa_agent.cli", "suite", *suite_args, "--reset"]
    command += ["--run-dir", str(run_dir)] + (["--faults", str(spec)] if spec else [])
    env = os.environ | {"LLM_MODE": "replay"}
    return subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL).returncode


def flows_of(run_dir: Path) -> dict:
    return conclusions(json.loads((run_dir / "suite.json").read_text()))["flows"]


def analyse(run_dir: Path, spec: Path, expected: dict, clean: dict) -> dict:
    """One row per fault in the spec, plus the run's totals."""
    raw = tomllib.loads(spec.read_text())
    meant = raw.get("expect", {})
    events = read_events(run_dir / "events.jsonl")
    flows = flows_of(run_dir)
    calls = [e for e in events if e["event"] == "llm.call"]
    crashed = [e for e in events if e["event"] == "flow.crashed"]
    rows = []
    for fault in raw.get("fault", []):
        fid = fault["id"]
        fired = [e for e in events if e["event"] == "fault.injected" and e["fault"] == fid]
        done = [
            e
            for e in events
            if e["event"] in ("fault.recovered", "fault.unrecovered") and e["fault"] == fid
        ]
        kind, flow = fault["kind"], fired[0]["flow"] if fired else fault.get("flow")
        affected = {flow} if flow else set()
        crashes = [e for e in crashed if e["flow"] == flow]
        if kind == "browser_crash" and fired:
            # every flow in flight on the killed browser crashed with it
            after = fired[0]["t"]
            crashes = [
                e for e in crashed if e["t"] >= after and e["cause"].startswith("browser crash")
            ]
            affected |= {e["flow"] for e in crashes}
        recovered = bool(done) and all(e["event"] == "fault.recovered" for e in done)
        if kind in STEP_KINDS:
            retries = len(crashes) - (0 if recovered else 1)
            replayed_again = sum(e.get("undone_lookups", 0) for e in crashes)
        elif kind in LLM_KINDS:
            retries = sum(e.get("fallbacks", 0) for e in done)
            replayed_again = 0
        else:
            said = " ".join(e.get("how", "") for e in done)
            retries = 0 if "arrived late" in said else (1 if done else 0)
            replayed_again = 0
        how = "; ".join(sorted({e.get("how") or "" for e in done} - {""}))
        if kind == "worker_crash":
            how = "retried in a fresh context" if recovered else "crashed again: infra_error"
        elif kind == "browser_crash":
            how = "browser relaunched; every flow in flight retried"
        elif kind in LLM_KINDS and done:
            how = f"fell back to {done[-1].get('answered_by')}"
            if kind == "rate_limit_day":
                spent = fault.get("entry")
                later = [
                    e
                    for e in calls
                    if e["t"] > done[-1]["t"] and e["role"] == fault["role"] and e["entry"] == spent
                ]
                how += f"; {spent} spent for the day ({len(later)} later calls on it)"
        live = sum(not e.get("cache_hit") for e in calls if e.get("flow") in affected)
        unchanged = all(flows.get(f) == expected["flows"].get(f) for f in affected)
        intended = all(flows.get(f, {}).get("verdict") == meant.get(f) for f in affected)
        rows.append(
            {
                "fault": fid,
                "kind": kind,
                "where": fired[0]["where"] if fired else "-",
                "injected": len(fired),
                "recovered": sum(e["event"] == "fault.recovered" for e in done),
                "unrecovered": sum(e["event"] == "fault.unrecovered" for e in done),
                "how": how or "-",
                "live_calls": live,
                "retries": retries,
                "recovery_s": round(done[-1]["t"] - fired[0]["t"], 1) if fired and done else None,
                "affected": sorted(affected),
                "replayed_again": replayed_again,
                "result": "unchanged"
                if unchanged
                else ("changed as declared" if meant and intended else "CHANGED"),
            }
        )
    seconds = json.loads((run_dir / "suite.json").read_text())["seconds"]
    changed = sorted(f for f in flows if flows[f] != expected["flows"].get(f))
    return {
        "spec": spec.name,
        "run_dir": run_dir.as_posix(),
        "rows": rows,
        "seconds": seconds,
        "llm_calls": len(calls),
        "live_calls": sum(not e.get("cache_hit") for e in calls),
        "changed_flows": changed,
        "declared": meant,
        "clean_calls": clean["llm_calls"],
        "clean_seconds": clean["seconds"],
    }


def problems_of(result: dict) -> list[str]:
    problems = []
    if result["live_calls"]:
        problems.append(f"{result['spec']}: {result['live_calls']} LLM calls missed the cassettes")
    for flow in result["changed_flows"]:
        if flow not in result["declared"]:
            problems.append(f"{result['spec']}: {flow} changed")
    for row in result["rows"]:
        if not row["injected"]:
            problems.append(f"{result['spec']}: {row['fault']} never fired")
        elif row["result"] == "CHANGED":
            problems.append(f"{result['spec']}: {row['fault']} changed {row['affected']}")
        elif row["unrecovered"] and not result["declared"]:
            problems.append(f"{result['spec']}: {row['fault']} was not recovered")
    return problems


def table(results: list[dict]) -> str:
    lines = [
        "| Spec | Fault | Kind | Where | Injected | Recovered | Unrecovered | How | Retries "
        "| Recovery time | Flows affected | LLM calls replayed again | Live LLM calls "
        "| Final result |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for result in results:
        for row in result["rows"]:
            seconds = "-" if row["recovery_s"] is None else f"{row['recovery_s']} s"
            lines.append(
                f"| {result['spec']} | {row['fault']} | {row['kind']} | {row['where']} "
                f"| {row['injected']} | {row['recovered']} | {row['unrecovered']} | {row['how']} "
                f"| {row['retries']} | {seconds} | {', '.join(row['affected'])} "
                f"| {row['replayed_again']} | {row['live_calls']} | {row['result']} |"
            )
    lines.append("")
    lines.append("| Spec | Wall time | Clean replay | Extra | LLM calls (all replayed) | Live |")
    lines.append("|---|---|---|---|---|---|")
    for result in results:
        lines.append(
            f"| {result['spec']} | {result['seconds']} s | {result['clean_seconds']} s "
            f"| {round(result['seconds'] - result['clean_seconds'], 1)} s "
            f"| {result['llm_calls']} (clean: {result['clean_calls']}) | {result['live_calls']} |"
        )
    return "\n".join(lines)


def main(suite_args: list[str], expected_path: Path, specs: list[Path]) -> int:
    out = ROOT / "runs" / f"chaos-{time.strftime('%Y%m%dT%H%M%S')}"
    out.mkdir(parents=True)
    expected = json.loads(expected_path.read_text())
    print(f"chaos run folder: {out.relative_to(ROOT)}")
    print("clean replay ...", flush=True)
    if run_suite(suite_args, out / "clean", None) != 0:
        print("the clean replay failed", file=sys.stderr)
        return 1
    clean_flows = flows_of(out / "clean")
    clean_events = read_events(out / "clean" / "events.jsonl")
    clean = {
        "seconds": json.loads((out / "clean" / "suite.json").read_text())["seconds"],
        "llm_calls": sum(e["event"] == "llm.call" for e in clean_events),
    }
    problems = [
        f"clean replay: {f} differs from the recording"
        for f in clean_flows
        if clean_flows[f] != expected["flows"].get(f)
    ]
    results = []
    for spec in specs:
        print(f"replay with {spec} ...", flush=True)
        run_suite(suite_args, out / spec.stem, spec)
        result = analyse(out / spec.stem, spec, expected, clean)
        results.append(result)
        problems += problems_of(result)
    text = table(results)
    (out / "resilience.md").write_text(text + "\n")
    write_json(out / "results.json", {"clean": clean, "results": results, "problems": problems})
    print(text)
    for problem in problems:
        print(f"PROBLEM {problem}")
    print("chaos: every fault recovered or ended as declared" if not problems else "chaos: FAILED")
    return 1 if problems else 0
