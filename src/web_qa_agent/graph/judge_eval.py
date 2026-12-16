"""Judge accuracy on the labelled set in tests/fixtures/judge (one folder per case)."""

import asyncio
import json
from pathlib import Path

from web_qa_agent.files import read_finished
from web_qa_agent.graph.judge import judge
from web_qa_agent.llm import CassetteMiss, LLMAgentError, build_client
from web_qa_agent.llm.config import ROOT, load_config
from web_qa_agent.worker.story import Flow, load_story

FIXTURES = ROOT / "tests" / "fixtures" / "judge"
CASSETTES = ROOT / "tests" / "cassettes" / "judge"


def judge_config(entry: str | None):
    """The judge chain, or exactly one of its entries (no spill, for per-model accuracy)."""
    config = load_config().for_role("judge")
    if entry is None:
        return config
    chosen = [e for e in config.chain if e.name == entry]
    if not chosen:
        raise SystemExit(f"no judge chain entry named {entry}")
    return config.model_copy(update={"chain": chosen})


def cases(root: Path = FIXTURES) -> list[Path]:
    return sorted(p for p in root.iterdir() if (p / "label.json").exists())


def story_for(verdict: dict):
    matches = sorted((ROOT / "stories").glob(f"*/{verdict['story']}-*.yaml"))
    return load_story(matches[0])


async def evaluate(root: Path = FIXTURES, llm=None, entry: str | None = None) -> dict:
    name = f"fixtures-{entry}.json" if entry else "fixtures.json"
    # fresh=False: a retried evaluation reuses the cases it already recorded.
    llm = llm or build_client(
        cassette_path=CASSETTES / name, config=judge_config(entry), fresh=False
    )
    rows = []
    for case in cases(root):
        label = json.loads((case / "label.json").read_text())
        verdict = json.loads((case / "verdict.json").read_text())
        flow = Flow(**verdict["flow"]) if verdict.get("flow") else None
        reproduction = read_finished(case / "repro" / "reproduction.json", ("result",))
        try:
            result = await judge(llm, story_for(verdict), flow, case, verdict, reproduction)
        except (LLMAgentError, CassetteMiss) as error:
            result = {
                "label": "not_judged",
                "judge_label": None,
                "model": None,
                "reason": str(error)[:200],
                "overrides": [],
            }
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


def confusion(rows: list[dict]) -> str:
    labels = [
        "real_bug",
        "flaky",
        "agent_error",
        "story_ambiguous",
        "supported_pass",
        "unsupported_pass",
        "unconfirmed",
    ]
    used = [x for x in labels if any(r["expected"] == x or r["label"] == x for r in rows)]
    lines = ["| expected \\ got | " + " | ".join(used) + " |", "|---" * (len(used) + 1) + "|"]
    for expected in used:
        if not any(r["expected"] == expected for r in rows):
            continue
        counts = [
            sum(r["expected"] == expected and r["label"] == got for r in rows) for got in used
        ]
        lines.append(f"| {expected} | " + " | ".join(str(c) if c else "." for c in counts) + " |")
    return "\n".join(lines)


def main(entry: str | None = None) -> int:
    report = asyncio.run(evaluate(entry=entry))
    out = ROOT / "runs" / "judge-eval"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{entry or 'chain'}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    for row in report["rows"]:
        mark = "ok " if row["correct"] else "NO "
        print(
            f"{mark} {row['case']:30} expected {row['expected']:17} got {row['label']:17} "
            f"(judge said {row['judge_label']}; {row.get('model')})"
        )
    print(f"judge accuracy: {report['correct']}/{report['cases']}; calls {report['llm']['calls']}")
    print(confusion(report["rows"]))
    return 0
