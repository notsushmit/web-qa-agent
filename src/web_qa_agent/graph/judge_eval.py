"""Judge accuracy on the labelled set in tests/fixtures/judge (one folder per case)."""

import asyncio
import json
from pathlib import Path

from web_qa_agent.files import read_finished
from web_qa_agent.graph.judge import judge
from web_qa_agent.llm import build_client
from web_qa_agent.llm.config import ROOT, load_config
from web_qa_agent.worker.story import Flow, load_story

FIXTURES = ROOT / "tests" / "fixtures" / "judge"
CASSETTE = ROOT / "tests" / "cassettes" / "judge" / "fixtures.json"


def cases(root: Path = FIXTURES) -> list[Path]:
    return sorted(p for p in root.iterdir() if (p / "label.json").exists())


def story_for(verdict: dict):
    matches = sorted((ROOT / "stories").glob(f"*/{verdict['story']}-*.yaml"))
    return load_story(matches[0])


async def evaluate(root: Path = FIXTURES, llm=None) -> dict:
    llm = llm or build_client(cassette_path=CASSETTE, config=load_config().for_role("judge"))
    rows = []
    for case in cases(root):
        label = json.loads((case / "label.json").read_text())
        verdict = json.loads((case / "verdict.json").read_text())
        flow = Flow(**verdict["flow"]) if verdict.get("flow") else None
        reproduction = read_finished(case / "repro" / "reproduction.json", ("result",))
        result = await judge(llm, story_for(verdict), flow, case, verdict, reproduction)
        rows.append(
            {
                "case": case.name,
                "expected": label["expected"],
                **result,
                "correct": result["label"] == label["expected"],
            }
        )
    correct = sum(r["correct"] for r in rows)
    return {
        "cases": len(rows),
        "correct": correct,
        "rows": rows,
        "llm": llm.summary(),
        "accuracy": round(correct / len(rows), 3) if rows else None,
    }


def main() -> int:
    report = asyncio.run(evaluate())
    for row in report["rows"]:
        mark = "ok " if row["correct"] else "NO "
        print(
            f"{mark} {row['case']:30} expected {row['expected']:17} got {row['label']:17} "
            f"(judge said {row['judge_label']}; {row.get('model')})"
        )
    print(f"judge accuracy: {report['correct']}/{report['cases']}; calls {report['llm']['calls']}")
    return 0
