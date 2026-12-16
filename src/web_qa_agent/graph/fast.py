"""Fast path: a story's compiled test, run before (or instead of) agent workers."""

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

from web_qa_agent.files import write_json
from web_qa_agent.llm.config import ROOT

COMPILED = ROOT / "tests" / "compiled"
CRITERION_COMMENT = re.compile(r"^\s*# (\d+)\. ", re.MULTILINE)


def compiled_test(target: str, story_id: str) -> Path | None:
    path = COMPILED / target / f"test_{story_id}.py"
    return path if path.exists() else None


def asserted_criteria(test_file: Path) -> set[int]:
    """Criteria a pass of this compiled test may be credited with: those its criterion comments
    name AND its source run supports according to the judge's audit (sidecar). Weak tests and
    tests without an audit are credited with none."""
    from web_qa_agent.graph.audit import credited

    path = test_file.with_name(f"{test_file.stem.removeprefix('test_')}.locators.json")
    sidecar = json.loads(path.read_text()) if path.exists() else {}
    return credited(sidecar, {int(n) for n in CRITERION_COMMENT.findall(test_file.read_text())})


async def run_compiled_test(test_file: Path, target_url: str, out_dir: Path) -> dict:
    """Run one compiled test with healing on and the LLM heal tier off. Never calls a model."""
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ | {"TARGET_URL": target_url, "HEAL": "on", "HEAL_LLM": "off"}
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "pytest",
        str(test_file),
        "-m",
        "compiled",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:warnings",
        "--output",
        str(out_dir / "artifacts"),
        "--tracing",
        "retain-on-failure",
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    heals = []
    for path in (out_dir / "artifacts").glob("*/heals.json"):
        heals += json.loads(path.read_text())["heals"]
    passed = process.returncode == 0
    healed = any(h["outcome"] in ("healed", "healed, then failed") for h in heals)
    status = "pass" if passed else ("healed-then-failed" if healed else "fail")
    if passed and healed:
        status = "healed-pass"
    tail = output.decode(errors="replace").strip().splitlines()[-15:]
    result = {
        "test": test_file.relative_to(ROOT).as_posix(),
        "status": status,
        "passed": passed,
        "heals": heals,
        "seconds": round(time.monotonic() - started, 2),
        "asserted": sorted(asserted_criteria(test_file)),
        "output_tail": tail,
    }
    write_json(out_dir / "result.json", result)
    return result
