"""Audit compiled tests: judge each one's source run and record, in its sidecar, which criteria
the run really supports. Fast mode credits a compiled pass only with those criteria."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from web_qa_agent.files import write_json
from web_qa_agent.graph.judge import judge
from web_qa_agent.graph.judge_eval import CASSETTES, judge_config, story_for
from web_qa_agent.llm import build_client
from web_qa_agent.llm.config import ROOT

COMPILED = ROOT / "tests" / "compiled"


def source_run(sidecar: dict) -> Path | None:
    """The recorded agent run a compiled test came from (latest record-mode run folder)."""
    label = Path(sidecar["source"]).name.replace(".recorded.json", "")
    found = None
    for run in sorted((ROOT / "runs").glob(f"*-{label}")):
        verdict = run / "verdict.json"
        if verdict.exists() and json.loads(verdict.read_text()).get("llm_mode") == "record":
            found = run
    return found


def credited(sidecar: dict, comment_criteria: set[int]) -> set[int]:
    """Criteria a passing compiled test may be credited with: asserted in the test AND
    supported by its source run according to the audit. No audit, or a weak test: none."""
    audit = sidecar.get("audit") or {}
    if sidecar.get("weak_test") or audit.get("label") not in ("supported_pass", "unsupported_pass"):
        return set()
    return comment_criteria - set(audit.get("unsupported_criteria", []))


async def audit_all(entry: str | None) -> list[dict]:
    llm = build_client(cassette_path=CASSETTES / "audit.json", config=judge_config(entry))
    rows = []
    for path in sorted(COMPILED.glob("*/*.locators.json")):
        sidecar = json.loads(path.read_text())
        run = source_run(sidecar)
        if run is None:
            rows.append({"test": path.name, "error": "source run folder not found"})
            continue
        verdict = json.loads((run / "verdict.json").read_text())
        result = await judge(llm, story_for(verdict), None, run, verdict, None)
        sidecar["audit"] = {
            "label": result["label"],
            "judge_label": result["judge_label"],
            "unsupported_criteria": result["unsupported_criteria"],
            "quote": result["quote"],
            "reason": result["reason"],
            "model": result["model"],
            "overrides": result["overrides"],
            "source_run": run.name,
            "date": datetime.now(UTC).strftime("%Y-%m-%d"),
        }
        write_json(path, sidecar)
        rows.append({"test": path.name, **sidecar["audit"]})
    return rows


def main(entry: str | None = None) -> int:
    for row in asyncio.run(audit_all(entry)):
        print(json.dumps(row, ensure_ascii=False))
    return 0
