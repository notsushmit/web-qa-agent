"""`eval export-cases`: copy auto-labelled campaign flows into the judge's labelled set
(tests/fixtures/judge), with the labels the auto-derived truth accepts."""

import json
import shutil
from pathlib import Path

from web_qa_agent.eval.run import run_folder
from web_qa_agent.eval.settings import RESULTS
from web_qa_agent.graph.judge_eval import FIXTURES

KEEP = ("verdict.json", "steps.jsonl")
REPRO_KEEP = ("reproduction.json", "test_repro.py", "locators.json")


def export(campaign: dict, wanted: list[str], root: Path = FIXTURES) -> list[Path]:
    """wanted: "<run>/<flow>" ids from judge_cases.jsonl."""
    cases = {
        f"{c['run']}/{c['flow']}": c
        for c in map(json.loads, (RESULTS / campaign["id"] / "judge_cases.jsonl").open())
    }
    made = []
    for key in wanted:
        case = cases[key]
        run, flow = key.split("/")
        source = run_folder(campaign, {"id": run}) / "flows" / flow
        target = root / f"{campaign['id']}-{run}-{flow}"
        target.mkdir(parents=True, exist_ok=True)
        for name in KEEP:
            shutil.copy(source / name, target / name)
        if (source / "repro").exists():
            (target / "repro").mkdir(exist_ok=True)
            for name in REPRO_KEEP:
                if (source / "repro" / name).exists():
                    shutil.copy(source / "repro" / name, target / "repro" / name)
        summary = json.loads((RESULTS / campaign["id"] / "runs" / f"{run}.json").read_text())
        outcome = summary["flows"][flow]
        label = {
            "source_run": f"campaign {campaign['id']} {run} {flow}",
            "expected": case["accept"][0],
            "accept": case["accept"],
            "why": f"auto-labelled: truth {case['truth']}, {case['why']}",
        }
        if outcome.get("verdict") == "suspect":
            label |= {"stage": "suspect", "suspect": outcome.get("suspect", [])}
        (target / "label.json").write_text(json.dumps(label, indent=2) + "\n")
        made.append(target)
    return made
