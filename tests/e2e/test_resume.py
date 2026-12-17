"""Kill the recorded suite with a real SIGKILL and resume it (no LLM: replay only).

Needs buggy-shop and buggy-shop-baseline started with the suite's flags (`make resume-test`).
The suite process freezes itself at a known event (WEB_QA_FREEZE_AT), the test sends the OS
SIGKILL to it, then runs the same command with --resume. The resumed run must conclude exactly
what the recording did, without repeating finished work.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from web_qa_agent.graph.events import read_events
from web_qa_agent.graph.resume_audit import audit
from web_qa_agent.llm.cassette import read_log
from web_qa_agent.llm.config import ROOT

pytestmark = pytest.mark.resume

FLAGS = "B01,B02,B05,B07,B08"
EXPECTED = (
    ROOT / f"tests/cassettes/suite/buggy_shop/{FLAGS.replace(',', '+')}-explore.expected.json"
)
SUITE = [
    "--target",
    "http://localhost:8100",
    "--stories",
    "stories/buggy_shop",
    "--only",
    "S02,S05,S07",
    "--mode",
    "explore",
    "--workers",
    "3",
    "--bug-flags",
    FLAGS,
    "--reset",
]


def suite(*extra: str, env: dict | None = None, wait: bool = True):
    command = [sys.executable, "-m", "web_qa_agent.cli", "suite", *SUITE, *extra]
    full_env = os.environ | {"LLM_MODE": "replay"} | (env or {})
    if wait:
        return subprocess.run(command, cwd=ROOT, env=full_env, capture_output=True, text=True)
    return subprocess.Popen(
        command, cwd=ROOT, env=full_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def kill_at(run_dir: Path, point: str) -> str:
    process = suite("--run-dir", str(run_dir), env={"WEB_QA_FREEZE_AT": point}, wait=False)
    frozen = run_dir / "frozen"
    deadline = time.monotonic() + 600
    while not frozen.exists():
        assert process.poll() is None, f"the suite ended before reaching {point}"
        assert time.monotonic() < deadline, f"never reached {point}"
        time.sleep(0.5)
    text = frozen.read_text()
    pid = int(text.split("pid=")[1])
    assert pid == process.pid
    os.kill(pid, signal.SIGKILL)  # a real kill: the OS ends the process, no cleanup runs
    assert process.wait(30) == -signal.SIGKILL
    return text.splitlines()[0]


@pytest.mark.parametrize(
    "point",
    [
        "flow.end:4",  # after k=4 finished flows, the others mid-step
        "reproduce.result:1",  # one reproduction done, the others mid-replay
        "llm.call:judge:4",  # mid-judge: 4 judgements made, the rest in flight
    ],
)
def test_a_killed_suite_resumes_without_repeating_finished_work(point):
    run_dir = ROOT / "runs" / f"resume-test-{time.strftime('%Y%m%dT%H%M%S')}-{point.split(':')[0]}"
    where = kill_at(run_dir, point)
    before = read_events(run_dir / "events.jsonl")
    outcomes_before = {p.parent.name for p in run_dir.glob("flows/*/outcome.json")}
    unfinished = {e["flow"] for e in before if e["event"] == "flow.dispatch"} - outcomes_before
    left_behind = {flow for flow in unfinished if any((run_dir / "flows" / flow).glob("*"))}

    hits = run_dir / "hits-after-resume.jsonl"
    resumed = suite(
        "--resume", str(run_dir), "--check", str(EXPECTED), env={"WEB_QA_CASSETTE_LOG": str(hits)}
    )
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "same as recorded" in resumed.stdout  # suite conclusions equal the uninterrupted run

    report = audit(run_dir, hits)
    assert report["problems"] == [], (where, report)
    # finished flows were not run again: no worker cassette lookups for them after the resume
    for line in read_log(hits):
        if "worker" in Path(line["cassette"]).name:
            assert line["flow"] not in outcomes_before, line
    # what an unfinished flow left behind was moved to attempts/, not mixed with the new run
    for flow in left_behind:
        assert (run_dir / "flows" / flow / "attempts" / "1").is_dir(), flow
    # one copy of every artifact: one outcome per flow, one judgement per judged flow
    summary = json.loads((run_dir / "suite.json").read_text())
    assert len(list(run_dir.glob("flows/*/outcome.json"))) == summary["flows"]
    assert len(list(run_dir.glob("flows/*/judgement.json"))) == len(summary["judgements"])
