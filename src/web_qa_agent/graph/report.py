"""Suite outputs: plan.json, suite.json, judgements.json and report.md in the run folder."""

import json
from collections import Counter
from pathlib import Path

from web_qa_agent.graph.events import read_events
from web_qa_agent.graph.nodes import flow_rows
from web_qa_agent.graph.state import SuiteState

MODES = {
    "fast": "compiled tests first; agent workers only for stories whose compiled test failed "
    "or that have none",
    "explore": "agent workers on every flow; compiled tests not used",
    "both": "compiled tests first, then agent workers on the rest and on flows whose criteria "
    "the compiled test does not assert",
}


def label(outcome: dict | None) -> str:
    if outcome is None:
        return "not run"
    if outcome["verdict"] == "not_checked":
        return "not checked (fast mode)"
    return f"{outcome['verdict']} ({outcome['source']})"


def repro_cell(result: dict | None) -> str:
    if not result:
        return "-"
    matches = result.get("matches") or []
    return (
        f"{result['result']} ({matches.count('same')}/{len(matches)})"
        if matches
        else result["result"]
    )


def cell(text) -> str:
    return " ".join(str(text or "").split()).replace("|", "\\|")[:140]


def write_reports(state: SuiteState, run_dir: Path, seconds: float | None = None) -> dict:
    rows = flow_rows(state)
    events = read_events(run_dir / "events.jsonl")
    llm_calls = [e for e in events if e["event"] == "llm.call"]
    by_model = Counter(e["model"] for e in llm_calls if e.get("model"))
    (run_dir / "plan.json").write_text(json.dumps(state["plans"], indent=1, ensure_ascii=False))
    (run_dir / "judgements.json").write_text(
        json.dumps(state.get("judgements", {}), indent=1, ensure_ascii=False)
    )
    verdicts = Counter(label(r["outcome"]) for r in rows)

    summary = {
        "suite": state["suite_id"],
        "mode": state["mode"],
        "workers": state["workers"],
        "bug_flags": state["bug_flags"],
        "stories": sorted(state["stories"]),
        "flows": len(rows),
        "verdicts": dict(verdicts),
        "compiled": {k: v["status"] for k, v in state.get("compiled", {}).items()},
        "llm": {
            "calls": len(llm_calls),
            "cache_hits": sum(e.get("cache_hit", False) for e in llm_calls),
            "input_tokens": sum(e.get("input_tokens", 0) for e in llm_calls),
            "output_tokens": sum(e.get("output_tokens", 0) for e in llm_calls),
            "models": dict(by_model),
            "by_role": dict(Counter(e["role"] for e in llm_calls)),
            "fallbacks": sum(e["event"] == "llm.fallback" for e in events),
            "spills": sum(e["event"] == "llm.spill" for e in events),
        },
        "seconds": seconds,
        "results": {r["flow"]["id"]: r["outcome"] for r in rows},
        "judgements": state.get("judgements", {}),
        "reproductions": state.get("reproductions", {}),
    }
    (run_dir / "suite.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))

    lines = [
        f"# Suite {state['suite_id']}",
        "",
        f"- Mode: **{state['mode']}**: {MODES[state['mode']]}.",
        f"- Target bug flags: `{state['bug_flags']}`; workers: {state['workers']}",
        f"- Flows: {len(rows)}; " + ", ".join(f"{k}: {v}" for k, v in sorted(verdicts.items())),
        f"- LLM calls: {summary['llm']['calls']} ({summary['llm']['cache_hits']} replayed); "
        f"tokens {summary['llm']['input_tokens']} in / {summary['llm']['output_tokens']} out",
        "",
        "A pass marked **compiled** means the story's compiled Playwright test passed; no agent "
        "explored that flow in this run. A pass marked **agent** means an agent worker checked "
        "every criterion of the flow. **Not checked (fast mode)** means the story's compiled "
        "test passed but does not assert that flow's criteria, and fast mode runs no agent: "
        "nothing in this run checked them.",
        "",
        "| Flow | Criteria | Verdict | Source | Repro | Judge | Reason | Steps | LLM calls |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        outcome, flow = row["outcome"], row["flow"]
        judgement = state.get("judgements", {}).get(flow["id"], {})
        if outcome is None:
            lines.append(f"| {flow['id']} | {flow['criteria']} | not run | - | - | - | - | - | - |")
            continue
        lines.append(
            f"| {flow['id']} | {flow['criteria']} | {outcome['verdict']} | {outcome['source']} "
            f"| {repro_cell(state.get('reproductions', {}).get(flow['id']))} "
            f"| {judgement.get('label', '-')} | {cell(outcome['reason'])} | {outcome['steps']} "
            f"| {outcome.get('llm', {}).get('calls', 0)} |"
        )
    (run_dir / "report.md").write_text("\n".join(lines) + "\n")
    return summary
