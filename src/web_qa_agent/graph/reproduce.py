"""Deterministic reproduction of a failed agent flow, with no model involved.

The flow's own recorded steps (up to and including the failing check) are compiled into a
throwaway script in the flow's folder and run three times, each in a fresh browser context:

  same failure 3/3 -> reproducible     same failure 1-2/3 -> intermittent
  passes 3/3       -> not reproduced   cannot reach the failure point -> unreplayable
"""

import asyncio
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from web_qa_agent.compile import _format
from web_qa_agent.compile.cleanup import clean
from web_qa_agent.compile.render import Renderer
from web_qa_agent.compile.source import load_source
from web_qa_agent.files import read_finished, write_json
from web_qa_agent.llm.config import ROOT

RUNS = 3
CONFTEST = '''"""Fixtures for throwaway reproduction scripts (web_qa_agent.graph.reproduce)."""

import json
import os
from pathlib import Path

import pytest

from web_qa_agent.heal import Healer
from web_qa_agent.heal.guard import forbid_llm_calls
from web_qa_agent.worker.testdata import fresh_test_data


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
    return fresh_test_data()


@pytest.fixture
def h(page):
    return Healer(page, Path("no-sidecar.json"))  # HEAL=off: plain Playwright


@pytest.fixture
def progress(page, target_url):
    state = {"reached": 0, "app_errors": [], "typed": set()}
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
    if failed:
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
    script.write_text(Renderer(source, repro=True).render(cleaned.steps, cleaned.log, {}))
    _format(script)
    return script, point


async def run_once(script: Path, target_url: str, attempt: int) -> dict:
    out = script.parent / f"run-{attempt}"
    out.mkdir(exist_ok=True)
    progress, junit = out / "progress.json", out / "junit.xml"
    env = os.environ | {
        "TARGET_URL": target_url,
        "HEAL": "off",
        "HEAL_LLM": "off",
        "REPRO_PROGRESS": str(progress),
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
    message = ""
    if junit.exists():
        for case in ET.parse(junit).getroot().iter("testcase"):
            failure = (
                case.find("failure") if case.find("failure") is not None else case.find("error")
            )
            if failure is not None:
                message = (failure.get("message") or "").splitlines()[0][:300]
    return {
        "passed": process.returncode == 0,
        "reached": state["reached"],
        "app_errors": state["app_errors"],
        "message": message,
    }


def same_failure(run: dict, point: dict) -> str:
    """'same', 'passed' or 'diverged' (failed somewhere else, before the recorded failure)."""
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


async def reproduce(flow_dir: Path, target_url: str, runs: int = RUNS) -> dict:
    saved = read_finished(flow_dir / "repro" / "reproduction.json", ("result",))
    if saved is not None:
        return saved
    try:
        script, point = build_script(flow_dir)
    except Unreplayable as reason:
        result = {"result": "unreplayable", "reason": str(reason), "runs": []}
        write_json(flow_dir / "repro" / "reproduction.json", result)
        return result
    attempts = [await run_once(script, target_url, n) for n in range(1, runs + 1)]
    matches = [same_failure(run, point) for run in attempts]
    result = {
        "result": classify(matches),
        "point": point,
        "matches": matches,
        "runs": attempts,
        "script": script.relative_to(flow_dir).as_posix(),
    }
    write_json(flow_dir / "repro" / "reproduction.json", result)
    return result


def summary_line(result: dict) -> str:
    matches = result.get("matches") or []
    return (
        f"{result['result']} ({matches.count('same')}/{len(matches)} same failure)"
        if matches
        else f"{result['result']}: {result.get('reason', '')}"
    )


__all__ = ["reproduce", "summary_line", "json"]
