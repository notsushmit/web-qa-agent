"""Compile passing agent runs into plain Playwright tests."""

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from web_qa_agent.compile.cleanup import clean
from web_qa_agent.compile.conftest_template import CONFTEST
from web_qa_agent.compile.render import Renderer
from web_qa_agent.compile.source import NotCompilable, RunSource, load_source
from web_qa_agent.llm.config import ROOT

COMPILED = ROOT / "tests" / "compiled"
WORK = ROOT / "runs" / "compile"
DEFAULT_URLS = {"buggy_shop": "http://localhost:8100", "juice_shop": "http://localhost:3000"}

__all__ = ["CompileResult", "NotCompilable", "compile_source", "load_source", "run_compiled"]


@dataclass
class CompileResult:
    story: str
    accepted: bool
    test_path: Path | None = None
    log: list[str] = field(default_factory=list)
    gate: list[bool] = field(default_factory=list)
    runtimes: list[float] = field(default_factory=list)
    reason: str = ""


def run_compiled(
    test_file: Path, target_url: str, heal: str, output: Path, extra_env: dict | None = None
) -> tuple[bool, float, str]:
    """Run one compiled test file once with pytest. Returns (passed, seconds, output tail)."""
    env = os.environ | {"TARGET_URL": target_url, "HEAL": heal} | (extra_env or {})
    started = time.monotonic()
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "-m",
            "compiled",
            "-q",
            "-p",
            "no:cacheprovider",
            "--output",
            str(output),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    elapsed = time.monotonic() - started
    return process.returncode == 0, elapsed, (process.stdout + process.stderr)[-3000:]


def _format(path: Path) -> None:
    """Format and lint generated code with tests/compiled/ruff.toml."""
    config = ["--config", str(COMPILED / "ruff.toml")]
    for args in (["format", "-q"], ["check", "--fix", "-q"]):
        subprocess.run(
            [sys.executable, "-m", "ruff", *args, *config, str(path)], cwd=ROOT, check=False
        )
    check = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "-q", *config, str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if check.returncode:
        raise NotCompilable(f"generated code fails ruff:\n{check.stdout}")


def compile_source(
    source: RunSource,
    target_url: str | None = None,
    out_root: Path = COMPILED,
    verify: bool = True,
    dedupe_runs: int = 3,
    gate_runs: int = 5,
    progress=print,
) -> CompileResult:
    story, target = source.story, source.story.target
    target_url = target_url or DEFAULT_URLS[target]
    result = CompileResult(story.id, accepted=False)
    cleaned = clean(source.steps)
    result.log = list(cleaned.log)

    work_root = WORK / f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{story.id}"
    work = work_root / target
    work.mkdir(parents=True, exist_ok=True)
    (work_root / "conftest.py").write_text(CONFTEST)
    test_file, sidecar = work / f"test_{story.id}.py", work / f"{story.id}.locators.json"

    def write(steps, kept_notes) -> Renderer:
        renderer = Renderer(source)
        test_file.write_text(renderer.render(steps, result.log, kept_notes))
        sidecar.write_text(json_dump(renderer.sidecar_json()))
        _format(test_file)
        return renderer

    steps, kept_notes = list(cleaned.steps), {}
    by_index = {s.index: s for s in steps}
    for duplicate in cleaned.duplicates:
        previous = steps[steps.index(by_index[duplicate]) - 1]
        if not verify:
            kept_notes[duplicate] = "Repeats the step above; kept (not verified without it)."
            continue
        trial = [s for s in steps if s.index != duplicate]
        write(trial, kept_notes)
        passes = sum(
            run_compiled(test_file, target_url, "off", work / "out")[0] for _ in range(dedupe_runs)
        )
        progress(f"{story.id}: without repeated step {duplicate}: {passes}/{dedupe_runs} passed")
        if passes == dedupe_runs:
            steps = trial
            result.log.append(
                f"dropped step {duplicate}: repeated step {previous.index}; "
                f"the test passed {dedupe_runs}/{dedupe_runs} without it"
            )
        else:
            kept_notes[duplicate] = (
                f"Repeats the step above on purpose: without it the test passed only "
                f"{passes}/{dedupe_runs}."
            )
            result.log.append(f"kept step {duplicate}: repeats step {previous.index}, needed")
    write(steps, kept_notes)

    if not verify:
        result.reason = "not verified (--no-verify); not accepted"
        result.test_path = test_file
        return result

    ok, _, output = run_compiled(test_file, target_url, "record", work / "out")
    if not ok:
        result.reason = "failed while recording fingerprints:\n" + output
        return result
    _format(test_file)
    for _ in range(gate_runs):
        ok, seconds, output = run_compiled(test_file, target_url, "off", work / "out")
        result.gate.append(ok)
        result.runtimes.append(seconds)
    progress(f"{story.id}: flakiness gate {sum(result.gate)}/{gate_runs}")
    if not all(result.gate):
        result.reason = f"passed only {sum(result.gate)}/{gate_runs} times; not accepted\n{output}"
        return result

    destination = out_root / target
    destination.mkdir(parents=True, exist_ok=True)
    if (
        not (out_root / "conftest.py").exists()
        or (out_root / "conftest.py").read_text() != CONFTEST
    ):
        (out_root / "conftest.py").write_text(CONFTEST)
    previous = destination / sidecar.name
    if previous.exists():  # keep the judge's audit while the source run is the same
        import json

        old, new = json.loads(previous.read_text()), json.loads(sidecar.read_text())
        if old.get("audit") and old.get("source") == new.get("source"):
            new["audit"] = old["audit"]
            sidecar.write_text(json_dump(new))
    shutil.copy(test_file, destination / test_file.name)
    shutil.copy(sidecar, destination / sidecar.name)
    result.accepted, result.test_path = True, destination / test_file.name
    return result


def json_dump(data) -> str:
    import json

    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"
