"""A short human-readable report.md for a run folder."""

from collections import Counter
from pathlib import Path

from web_qa_agent.worker.loop import RunResult
from web_qa_agent.worker.story import Story


def _cell(text: str, limit: int = 90) -> str:
    text = " ".join(str(text).split())
    text = text if len(text) <= limit else text[: limit - 1] + "…"
    return text.replace("|", "\\|")


def render_report(story: Story, result: RunResult, verdict: dict) -> str:
    llm = result.llm
    lines = [
        f"# {story.id}: {story.title}",
        "",
        f"**Verdict: {result.verdict}** ({result.reason})",
        "",
        f"- Target: {verdict['target']} with bug flags `{verdict['bug_flags']}`",
        f"- LLM mode: {verdict['llm_mode']}, test data seed `{verdict['seed']}`",
        f"- Steps: {len(result.steps)}",
    ]
    if result.claimed_bug:
        lines.append(
            f"- The model noted a possible bug (a note only, not the verdict): "
            f"{_cell(result.claimed_bug, 300)}"
        )
    if result.evidence:
        evidence = result.evidence
        lines += [
            "",
            "## Evidence",
            "",
            f"- Step: {evidence.get('step')}",
            f"- Page: `{evidence.get('url')}`",
        ]
        if evidence.get("screenshot"):
            lines.append(f"- Screenshot: [{evidence['screenshot']}]({evidence['screenshot']})")
        lines += ["", "```", evidence.get("message", "").strip(), "```"]

    lines += [
        "",
        "## Acceptance criteria",
        "",
        "| # | Criterion | Passing checks |",
        "|---|---|---|",
    ]
    for number, text in enumerate(story.acceptance_criteria, 1):
        checks = result.criteria.get(number) or result.criteria.get(str(number)) or []
        shown = ", ".join(f"step {n}" for n in checks) if checks else "not verified"
        lines.append(f"| {number} | {_cell(text)} | {shown} |")

    lines += [
        "",
        "## Steps",
        "",
        "| # | Action | Result | Snapshot tokens | Model |",
        "|---|---|---|---|---|",
    ]
    for step in result.steps:
        outcome = step["result"]["status"]
        if step["result"].get("message"):
            outcome += ": " + step["result"]["message"].splitlines()[0]
        flags = " (unstable page)" if step["observation"].get("unstable_snapshot") else ""
        model = step["llm"]["model"] or "-"
        if step["llm"].get("cache_hit"):
            model += " (replay)"
        lines.append(
            f"| {step['index']} | {_cell(step['summary'], 70)} | {_cell(outcome, 70)}{flags} "
            f"| {step['observation']['snapshot_tokens']} | {model} |"
        )

    events = [e for step in result.steps for e in step["llm"].get("events", [])]
    lines += [
        "",
        "## LLM",
        "",
        f"- Calls: {llm.get('calls', 0)} ({llm.get('provider_requests', 0)} provider requests, "
        f"{llm.get('cache_hits', 0)} replayed)",
        f"- Tokens: {llm.get('input_tokens', 0)} in, {llm.get('output_tokens', 0)} out",
        "- Models: " + (", ".join(f"{m} ×{n}" for m, n in llm.get("models", {}).items()) or "none"),
        f"- Calls that used a fallback: {llm.get('fallbacks', 0)}; repaired replies: "
        f"{llm.get('repairs', 0)}",
    ]
    if events:
        counts = Counter(f"{e['event']} on {e['entry']}: {e['detail']}" for e in events)
        lines += ["", "Fallback events:", ""] + [f"- {k} (×{n})" for k, n in counts.items()]
    lines += [
        "",
        "## Files",
        "",
        "- `trace.zip`: open at https://trace.playwright.dev or with "
        "`uv run playwright show-trace trace.zip`",
        "- `video.webm`, `steps.jsonl` (one line per step), `verdict.json`",
        "",
    ]
    return "\n".join(lines)


def write_report(run_dir: Path, story: Story, result: RunResult, verdict: dict) -> None:
    (run_dir / "report.md").write_text(render_report(story, result, verdict))
