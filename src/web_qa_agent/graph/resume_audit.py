"""Checks that a run which was killed and then resumed did not repeat finished work.

Reads the run folder's events.jsonl (both processes append to it; the resumed one starts with
a suite.start that says resume=true) and, if given, the resumed process's cassette hit log.
"""

import json
from pathlib import Path

from web_qa_agent.graph.events import read_events
from web_qa_agent.llm.cassette import read_log


def split_at_resume(events: list[dict]) -> tuple[list[dict], list[dict]]:
    starts = [i for i, e in enumerate(events) if e["event"] == "suite.start" and e.get("resume")]
    if not starts:
        return events, []
    return events[: starts[-1]], events[starts[-1] :]


def audit(run_dir: Path, hits: Path | None = None) -> dict:
    events = read_events(run_dir / "events.jsonl")
    before, after = split_at_resume(events)
    problems: list[str] = []
    if not after:
        problems.append("no resumed run in events.jsonl")
    finished = {e["flow"] for e in before if e["event"] == "flow.end"}
    # A suspect is judged twice (first, then stage "suspect"); a flow's judging is finished
    # when its last stage was decided before the kill.
    suspects = {e["flow"] for e in events if e["event"] == "flow.suspect"}
    decided = {
        (e["flow"], e.get("stage", "first")) for e in before if e["event"] == "judge.decision"
    }
    judged = {flow for flow, stage in decided if stage == "suspect" or (flow not in suspects)}
    started = {e["flow"] for e in before if e["event"] == "flow.dispatch"}
    partial = sorted(started - finished)
    reproduced = {e["flow"] for e in before if e["event"] == "reproduce.result"}
    for e in after:
        flow, role = e.get("flow"), e.get("role")
        if e["event"] == "reproduce.result" and flow in reproduced and not e.get("read_back"):
            problems.append(f"{flow} was reproduced before the kill and was reproduced again")
        if e["event"] == "judge.decision" and (flow, e.get("stage", "first")) in decided:
            problems.append(f"{flow} was judged before the kill and was judged again")
        if e["event"] == "llm.call" and role == "worker" and flow in finished:
            problems.append(f"{flow} finished before the kill but asked the worker model again")
        if e["event"] == "llm.call" and role == "judge" and flow in judged:
            problems.append(f"{flow} was judged before the kill but the judge was asked again")
        if e["event"] == "flow.end" and flow in finished:
            problems.append(f"{flow} finished before the kill and ran again")
    used = read_log(hits) if hits else []
    for line in used:
        if line["flow"] in finished and "worker" in Path(line["cassette"]).name:
            problems.append(f"{line['flow']}: worker cassette entry used again after resume")
    for flow_id in partial:
        folder = run_dir / "flows" / flow_id
        moved = [e for e in after if e["event"] == "flow.moved" and e.get("flow") == flow_id]
        if (folder / "attempts").exists() and not moved:
            problems.append(f"{flow_id}: attempts/ exists but no flow.moved event")
    for outcome in sorted(run_dir.glob("flows/*/outcome.json")):
        flow_id = outcome.parent.name
        ends = [e for e in events if e["event"] == "flow.end" and e.get("flow") == flow_id]
        if len(ends) != 1:
            problems.append(f"{flow_id}: {len(ends)} flow.end events, expected 1")
        stray = [p.name for p in outcome.parent.glob("*.tmp")]
        if stray:
            problems.append(f"{flow_id}: leftover temporary files {stray}")
        for name in ("steps.jsonl", "verdict.json"):
            data = outcome.parent / name
            if json.loads(outcome.read_text())["verdict"] not in ("infra_error",) and not (
                data.exists()
            ):
                problems.append(f"{flow_id}: {name} missing")
    for name in ("reproduce.result", "judge.decision"):
        seen = [
            (e["flow"], e.get("stage"))
            for e in events
            if e["event"] == name and not e.get("read_back")
        ]
        for key in sorted({f for f in seen if seen.count(f) > 1}, key=str):
            stage = f" (stage {key[1]})" if key[1] else ""
            problems.append(f"{key[0]}: {seen.count(key)} {name} events{stage}, expected 1")
    allowed = {"run-1", "run-2", "run-3", "baseline", "conftest.py", "test_repro.py"}
    allowed |= {"locators.json", "reproduction.json", "__pycache__"}
    for repro in sorted(run_dir.glob("flows/*/repro")):
        stray = sorted(p.name for p in repro.iterdir() if p.name not in allowed)
        if stray:
            problems.append(f"{repro.parent.name}: unexpected files in repro/: {stray}")
        for run in repro.glob("run-*"):
            if not (run / "progress.json").exists() and not (run / "junit.xml").exists():
                problems.append(f"{repro.parent.name}: {run.name} was left unfinished")
    return {
        "finished_before_kill": sorted(finished),
        "reproduced_before_kill": sorted(reproduced),
        "judged_before_kill": sorted(judged),
        "partial_at_kill": partial,
        "moved_to_attempts": sorted(
            e["flow"] for e in after if e["event"] == "flow.moved" and e.get("flow")
        ),
        "worker_calls_after_resume": sum(
            1 for e in after if e["event"] == "llm.call" and e.get("role") == "worker"
        ),
        "problems": problems,
    }
