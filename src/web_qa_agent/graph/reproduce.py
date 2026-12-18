"""Deterministic reproduction of a failed agent flow, with no model involved.

The flow's own recorded steps (up to and including the failing check) are compiled into a
throwaway script in the flow's folder and run three times, each in a fresh browser context:

  same failure 3/3 -> reproducible     same failure 1-2/3 -> intermittent
  passes 3/3       -> not reproduced   cannot reach the failure point -> unreplayable

Then, if the target has a baseline (a build without the change under test), the same script
runs once there with fresh state:

  passes_on_baseline -> the failing check passes there: the failure is new (a regression)
  fails_on_baseline  -> the same check fails the same way there: not caused by the change
  no_baseline        -> nothing to compare with: no baseline URL, nothing to replay, or the
                        steps could not reach the failing check on the baseline

Two differences from the target runs keep the comparison about the failing check: locators heal
(HEAL=on, no LLM, from fingerprints recorded in target run 1), because labels and counts may
differ on the baseline; and checks before the failing one are recorded but not fatal, because
an agent sometimes asserts the very behaviour that is wrong ("Nothing found for LINEN").

A suspect pass (the tester noted a bug, or the judge found a criterion its checks do not test)
is replayed the same way, with its last step as the point: reproducible means the passing steps
pass again 3/3. On the baseline every check is soft, so all differences are listed:

  passes_on_baseline -> every step and check also passes there: the checks see no difference
  fails_on_baseline  -> a step or check fails there: the baseline behaves differently

A flow that started from precondition recipes gets the same recipes before every run, in a
fresh context with a fresh user; the browser state they leave is handed to the script.
"""

import asyncio
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from web_qa_agent.compile import _format
from web_qa_agent.compile.cleanup import clean
from web_qa_agent.compile.render import Renderer
from web_qa_agent.compile.source import load_source
from web_qa_agent.files import read_finished, write_json
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.testdata import fresh_test_data

RUNS = 3
BASELINE_RESULTS = ("passes_on_baseline", "fails_on_baseline", "no_baseline")
CONFTEST = '''"""Fixtures for throwaway reproduction scripts (web_qa_agent.graph.reproduce)."""

import json
import os
from pathlib import Path

import pytest

from web_qa_agent.heal import Healer
from web_qa_agent.heal.guard import forbid_llm_calls
from web_qa_agent.worker.testdata import TestData, fresh_test_data


@pytest.fixture(scope="session", autouse=True)
def no_llm_calls():
    with forbid_llm_calls():
        yield


@pytest.fixture(scope="session")
def base_url():
    return None


@pytest.fixture
def target_url():
    return os.environ["TARGET_URL"].rstrip("/")


@pytest.fixture
def data():
    given = os.environ.get("REPRO_DATA")
    return TestData(**json.loads(given)) if given else fresh_test_data()


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    """Start from the browser state the precondition recipes left, if there were any."""
    state = os.environ.get("REPRO_STATE")
    return {**browser_context_args, "storage_state": state} if state else browser_context_args


@pytest.fixture
def context(context):
    script = os.environ.get("REPRO_SESSION_SCRIPT")
    if script:
        context.add_init_script(script)
    yield context


@pytest.fixture
def start_path():
    return os.environ.get("REPRO_START", "/")


@pytest.fixture
def h(page):
    """HEAL=off on the target (plain Playwright), record in run 1, on for the baseline."""
    run_dir = Path(os.environ["REPRO_PROGRESS"]).parent
    healer = Healer(page, Path(os.environ.get("REPRO_SIDECAR", "no-sidecar.json")), run_dir)
    yield healer
    if healer.mode == "record":
        healer.finish(failed=False)  # the run is meant to fail; keep its fingerprints
    elif healer.heals:
        healer.finish(failed=True)


@pytest.fixture
def soft(progress):
    """A check before the failing one: fatal, unless REPRO_SOFT_CHECKS=1 (the baseline run)."""
    lenient = os.environ.get("REPRO_SOFT_CHECKS") == "1"

    def check(step, run):
        if not lenient:
            return run()
        try:
            run()
        except AssertionError as error:
            first = (str(error).splitlines() or [""])[0][:200]
            progress["soft_failures"].append({"step": step, "message": first})
            progress["save"]()

    return check


@pytest.fixture
def progress(page, target_url):
    state = {"reached": 0, "app_errors": [], "typed": set(), "soft_failures": []}
    path = Path(os.environ["REPRO_PROGRESS"])

    def save():
        saved = {k: v for k, v in state.items() if k != "save"}
        path.write_text(json.dumps({**saved, "typed": sorted(state["typed"])}))

    def on_response(response):
        request = response.request
        if response.status >= 500:
            state["app_errors"].append(f"HTTP {response.status} from {request.method} "
                                       f"{response.url.replace(target_url, '')}")
        elif (response.status == 404 and request.is_navigation_request()
              and response.url not in state["typed"]):
            state["app_errors"].append(f"HTTP 404 on navigation to "
                                       f"{response.url.replace(target_url, '')}")

    page.on("response", on_response)
    state["save"] = save
    yield state
    state.pop("save")
    save()
    if state["app_errors"]:
        pytest.fail("app error: " + "; ".join(state["app_errors"]))


@pytest.fixture
def reached(progress):
    def mark(step):
        progress["reached"] = step
        progress["save"]()

    return mark


@pytest.fixture
def go(page, target_url, progress):
    def navigate(path):
        progress["typed"].add(target_url + path)
        page.goto(target_url + path)

    return navigate
'''


class Unreplayable(Exception):
    pass


def build_script(flow_dir: Path) -> tuple[Path, dict]:
    """Write the repro script for a failed flow; returns it and the failure point to match."""
    source = load_source(flow_dir, allow_fail=True)
    cleaned = clean(source.steps, keep_failure=True)
    for step in cleaned.steps:
        targeted = step.action.get("target") is not None
        if targeted and not step.locator and step.action["kind"] != "expect_text":
            raise Unreplayable(f"step {step.index} has no recorded locator")
    failed = [s.index for s in source.steps if s.status == "failed"]
    evidence = source.evidence
    if source.verdict == "pass":
        point = {"kind": "pass", "step": source.steps[-1].index if source.steps else 0}
    elif failed:
        point = {"kind": "check", "step": failed[-1]}
    elif evidence.get("message", "").startswith(("HTTP", "uncaught")):
        point = {
            "kind": "app_error",
            "step": evidence.get("step") or 0,
            "message": evidence["message"],
        }
    else:
        raise Unreplayable("no failing check or app error to reproduce")
    out = flow_dir / "repro"
    out.mkdir(exist_ok=True)
    (out / "conftest.py").write_text(CONFTEST)
    script = out / "test_repro.py"
    # A pass has no failing check: every check is soft (fatal on the target only).
    renderer = Renderer(
        source, repro=True, point_step=None if point["kind"] == "pass" else point["step"]
    )
    script.write_text(renderer.render(cleaned.steps, cleaned.log, {}))
    _format(script)
    write_json(out / "locators.json", renderer.sidecar_json())  # fingerprints come in run 1
    return script, point


async def run_once(
    script: Path, target_url: str, attempt: int | str, setup=None, heal: str = "off"
) -> dict:
    """One run of the script in a fresh browser. `setup(url, data, out)` runs the flow's
    precondition recipes first and returns the state to start from (see graph.nodes).
    heal: off (target), record (target run 1: fingerprints), on (baseline, soft checks)."""
    (script.parent / "conftest.py").write_text(CONFTEST)  # untracked in fixtures; keep current
    out = script.parent / (f"run-{attempt}" if isinstance(attempt, int) else attempt)
    if out.exists():
        shutil.rmtree(out)  # left by an interrupted run: start this attempt cleanly
    out.mkdir()
    progress, junit = out / "progress.json", out / "junit.xml"
    env = os.environ | {
        "TARGET_URL": target_url,
        "HEAL": heal,
        "HEAL_LLM": "off",
        "REPRO_PROGRESS": str(progress),
        "REPRO_SIDECAR": str(script.parent / "locators.json"),
        "REPRO_SOFT_CHECKS": "1" if heal == "on" else "0",
    }
    if setup is not None:
        data = fresh_test_data()
        prepared = await setup(target_url, data, out)
        if not prepared["ok"]:
            return {
                "passed": False,
                "reached": 0,
                "app_errors": [],
                "message": "",
                "setup_failed": prepared["error"],
            }
        env |= {
            "REPRO_DATA": json.dumps(data.as_dict()),
            "REPRO_STATE": str(prepared["state"]),
            "REPRO_SESSION_SCRIPT": prepared.get("session_script", ""),
            "REPRO_START": prepared.get("start_path", "/"),
        }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "pytest",
        str(script),
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:warnings",
        "-m",
        "compiled",
        "--output",
        str(out / "artifacts"),
        f"--junitxml={junit}",
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await process.wait()
    state = read_finished(progress) or {"reached": 0, "app_errors": []}
    heals = read_finished(out / "heals.json", ("heals",))
    message = ""
    if junit.exists():
        for case in ET.parse(junit).getroot().iter("testcase"):
            failure = (
                case.find("failure") if case.find("failure") is not None else case.find("error")
            )
            if failure is not None:
                message = (failure.get("message") or "").splitlines()[0][:300]
    run = {
        "passed": process.returncode == 0,
        "reached": state["reached"],
        "app_errors": state["app_errors"],
        "message": message,
    }
    if heal == "on":
        run["soft_failures"] = state.get("soft_failures", [])
        run["heals"] = [
            {"step": h["step"], "outcome": h["outcome"]} for h in (heals or {}).get("heals", [])
        ]
    if message.startswith("failed on setup"):  # the harness, not the app: never a failure
        run["setup_failed"] = f"pytest setup: {message}"
    return run


def same_failure(run: dict, point: dict) -> str:
    """'same', 'passed', 'diverged' (failed somewhere else, before the recorded failure) or
    'setup_failed' (a precondition recipe failed, so the steps never ran)."""
    if run.get("setup_failed"):
        return "setup_failed"
    if point["kind"] == "pass":  # a suspect pass: "same" is passing again
        return "same" if run["passed"] else "diverged"
    if run["passed"]:
        return "passed"
    if point["kind"] == "app_error":
        return "same" if run["app_errors"] and run["reached"] >= point["step"] else "diverged"
    if run["app_errors"] and run["reached"] < point["step"]:
        return "diverged"
    return "same" if run["reached"] == point["step"] else "diverged"


def classify(matches: list[str]) -> str:
    same = matches.count("same")
    if same == len(matches):
        return "reproducible"
    if same == 0:
        return "not reproduced" if all(m == "passed" for m in matches) else "unreplayable"
    return "intermittent"


async def reproduce(
    flow_dir: Path,
    target_url: str,
    runs: int = RUNS,
    baseline_url: str | None = None,
    setup=None,
) -> dict:
    """Replay a failed flow on the target, then once on the baseline. Finished parts are read
    back from reproduction.json, so a resumed suite does not repeat them."""
    path = flow_dir / "repro" / "reproduction.json"
    saved = read_finished(path, ("result",))
    if saved is not None and "baseline" in saved:
        return saved
    if saved is None:
        try:
            script, point = build_script(flow_dir)
        except Unreplayable as reason:
            result = {
                "result": "unreplayable",
                "reason": str(reason),
                "runs": [],
                "baseline": {"result": "no_baseline", "reason": "nothing to replay"},
            }
            write_json(path, result)
            return result
        attempts = [
            await run_once(script, target_url, n, setup, "record" if n == 1 else "off")
            for n in range(1, runs + 1)
        ]
        matches = [same_failure(run, point) for run in attempts]
        saved = {
            "result": classify(matches),
            "point": point,
            "matches": matches,
            "runs": attempts,
            "script": script.relative_to(flow_dir).as_posix(),
        }
        write_json(path, saved)  # the target runs are done even if the baseline is interrupted
    saved["baseline"] = await baseline_check(flow_dir, saved, baseline_url, setup)
    write_json(path, saved)
    return saved


async def baseline_check(flow_dir: Path, saved: dict, baseline_url: str | None, setup=None):
    if not baseline_url:
        return {"result": "no_baseline", "reason": "the target declares no baseline"}
    if not saved.get("script"):
        return {"result": "no_baseline", "reason": "nothing to replay"}
    run = await run_once(flow_dir / saved["script"], baseline_url, "baseline", setup, "on")
    if saved["point"]["kind"] == "pass":
        return suspect_baseline(run)
    match = same_failure(run, saved["point"])
    result = {"passed": "passes_on_baseline", "same": "fails_on_baseline"}.get(match)
    if result is None:
        why = run.get("setup_failed") or run.get("message") or "; ".join(run["app_errors"])
        return {
            "result": "no_baseline",
            "reason": f"could not reach the failing check on the baseline: {why}"[:300],
            "match": match,
            "run": run,
        }
    return {"result": result, "match": match, "run": run, "heals": healed_steps(run)}


def suspect_baseline(run: dict) -> dict:
    """A suspect pass on the baseline: does any step or check behave differently there?"""
    if run.get("setup_failed"):
        reason = f"could not set up the flow on the baseline: {run['setup_failed']}"
        return {"result": "no_baseline", "reason": reason[:300], "run": run}
    differ = bool(run.get("soft_failures")) or not run["passed"]
    return {
        "result": "fails_on_baseline" if differ else "passes_on_baseline",
        "match": "diverged" if differ else "passed",
        "run": run,
        "heals": healed_steps(run),
    }


def differences(run: dict) -> list[str]:
    """Where a baseline run of a passing flow went differently: soft checks that failed, and
    the step where it stopped."""
    where = [f"step {f['step']} ({f['message']})" for f in run.get("soft_failures", [])]
    if not run.get("passed", True):
        where.append(f"stopped at step {run.get('reached')}: {run.get('message') or '-'}")
    return where or ["-"]


def _statuses(errors: list[str]) -> list[str]:
    return sorted(e.split()[1] for e in errors if e.startswith("HTTP ") and len(e.split()) > 1)


def behaviour_change(reproduction: dict | None) -> dict:
    """Did the flow's recorded steps reach a different result on the baseline? Computed in code,
    for any replayed flow (pass, suspect or fail), beside the judge's label. `changed` is True,
    False, or None when there is nothing to compare (no baseline, nothing replayed, or set-up
    failed there). On a real change request intended changes show up here too."""
    baseline = (reproduction or {}).get("baseline") or {}
    run, point = baseline.get("run") or {}, (reproduction or {}).get("point") or {}
    if not run or run.get("setup_failed"):
        return {"changed": None, "how": baseline.get("reason") or "nothing to compare"}
    target_runs = (reproduction or {}).get("runs") or [{}]
    target, there = (
        _statuses(target_runs[0].get("app_errors", [])),
        _statuses(run.get("app_errors", [])),
    )
    how = []
    if target != there:
        how.append(f"HTTP errors differ: target {target or 'none'}, baseline {there or 'none'}")
    if point.get("kind") == "pass":
        if baseline.get("result") == "fails_on_baseline":
            how.append(
                "passes on the target, differs on the baseline: " + "; ".join(differences(run))
            )
    elif baseline.get("result") == "passes_on_baseline":
        how.append(f"the failing check (step {point.get('step')}) passes on the baseline")
    elif baseline.get("match") == "diverged":
        how.append(
            f"the steps stop earlier on the baseline, at step {run.get('reached')}: "
            f"{run.get('message') or '-'}"
        )
    for soft in run.get("soft_failures", []) if point.get("kind") != "pass" else []:
        how.append(f"step {soft['step']} passed on the target but failed on the baseline")
    return {"changed": bool(how), "how": "; ".join(how) or "same result on the baseline"}


def suspect_line(reproduction: dict | None) -> str:
    """How a suspect pass's replay and baseline read in the report."""
    if not reproduction:
        return "not replayed"
    text = f"replay {summary_line(reproduction).replace('same failure', 'passed again')}"
    baseline = reproduction.get("baseline") or {}
    run = baseline.get("run") or {}
    if baseline.get("result") == "fails_on_baseline":
        where = [f"step {f['step']} ({f['message']})" for f in run.get("soft_failures", [])]
        if not run.get("passed"):
            where.append(f"stopped at step {run.get('reached')}: {run.get('message') or '-'}")
        text += "; differs on the baseline: " + "; ".join(where)
    elif baseline.get("result") == "passes_on_baseline":
        text += "; the same steps and checks pass on the baseline"
    else:
        text += f"; {baseline.get('reason', 'no baseline')}"
    return text


def healed_steps(run: dict) -> int:
    """Steps whose recorded locator had to be healed in a baseline run."""
    return sum(h["outcome"].startswith("healed") for h in run.get("heals", []))


def baseline_line(reproduction: dict | None) -> str | None:
    """How the baseline check reads in the judge's evidence and the report; None if there is
    nothing to compare with."""
    baseline = (reproduction or {}).get("baseline") or {}
    result = baseline.get("result")
    if result in (None, "no_baseline"):
        return None
    run = baseline.get("run") or {}
    if ((reproduction or {}).get("point") or {}).get("kind") == "pass":
        if result == "passes_on_baseline":
            detail = "every step and check of this passing run also passes there: no difference"
        else:
            detail = "the same steps behave differently there: " + "; ".join(differences(run))
        return f"Baseline result: {result} ({detail})"
    if result == "passes_on_baseline":
        detail = "the failing check passed there, so the failure is new"
    else:
        detail = f"the failing check, step {run.get('reached')}, failed the same way there"
        if run.get("message"):
            detail += f": {run['message']}"
        if run.get("app_errors"):
            detail += f"; app errors: {'; '.join(run['app_errors'])[:200]}"
    differ = [f"step {f['step']} ({f['message']})" for f in run.get("soft_failures", [])]
    if differ:
        detail += "; earlier checks that failed there but passed on the target: " + "; ".join(
            differ
        )
    return f"Baseline result: {result} ({detail})"


def summary_line(result: dict) -> str:
    matches = result.get("matches") or []
    return (
        f"{result['result']} ({matches.count('same')}/{len(matches)} same failure)"
        if matches
        else f"{result['result']}: {result.get('reason', '')}"
    )


__all__ = ["reproduce", "summary_line", "json"]
