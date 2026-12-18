"""`eval report`: metrics.json, to_label.csv and judge_cases.jsonl in eval/results/<id>/, and a
readable report (docs/eval-results.md for the main campaign)."""

import csv
import json
from pathlib import Path

from web_qa_agent.eval.metrics import OUTCOMES, compute, load_runs
from web_qa_agent.eval.settings import RESULTS
from web_qa_agent.files import write_json

LIMITATIONS = """- **Same author.** The bugs and the stories were written by the same person, so the
  stories may fit the bugs better than real stories fit real bugs. Held-out bugs (H01-H09,
  written by someone else) are the countermeasure; see docs/eval-method.md.
- **One measured target.** Only buggy-shop has a ground truth. Juice Shop runs are not measured.
- **One judge model family.** Gemini Flash-Lite labels everything (3.8 Flash is opt-in), so the
  judge's errors are correlated across runs.
- **Coarse rates.** Three repeats per configuration give k of 3 per bug.
- **Shared plans.** Repeats reuse cached plans, so they measure the worker, judge and app, not
  the planner's variance."""


def pct(value) -> str:
    return "-" if value is None else f"{value * 100:.0f}%"


def markdown(metrics: dict, campaign: dict) -> str:
    detection, alarms, heal, cost, judge = (
        metrics[k] for k in ("detection", "alarms", "heal", "cost", "judge")
    )
    lines = [
        f"# Evaluation results: campaign `{campaign['id']}`",
        "",
        "Every number below follows the definitions in [eval-method.md](eval-method.md). "
        f"Live runs: {metrics['runs']} of {metrics['planned_runs']} planned; heal run "
        f"{'done' if metrics['heal_run'] else 'not done'}.",
        "",
        "Prompt versions: "
        + ", ".join(
            f"{name} v{p['version']} `{p['sha256']}`" for name, p in metrics["prompts"].items()
        ),
        "",
        "## Summary",
        "",
        f"- Catch rate, confirmed (`real_bug`): **{pct(detection['confirmed_rate'])}** "
        "(mean over bugs)",
        f"- Catch rate, confirmed or behaviour changed: **{pct(detection['any_rate'])}**",
        f"- False alarms: **{alarms['false_alarms']}**; noise (behaviour changed on no-flag or "
        f"cosmetic runs): **{alarms['noise']}**",
    ]
    if heal:
        lines += [
            f"- Heal rate (heuristic tier): **{pct(heal['heal_rate'])}**; masked bugs: "
            f"**{heal['masked']}**",
        ]
    lines += [
        f"- Judge accuracy (auto-labelled): **{judge['right']}/{judge['auto_labelled']}** "
        f"({pct(judge['accuracy'])}); {judge['to_label']} case(s) left for hand labelling",
    ]
    for mode, row in cost["by_mode"].items():
        lines.append(
            f"- Cost ({mode}): {row['calls_per_flow']} LLM calls, {row['tokens_per_flow']} "
            f"tokens and {row['seconds_per_flow']} s per flow; {row['calls_per_run']} calls "
            "per run"
        )
    lines += [
        "",
        "## Bugs",
        "",
        "| Bug | Runs | Confirmed | Behaviour changed | Flagged only | Missed | Not exercised "
        "| Confirmed k/n | Any k/n | Per repeat |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for bug, row in detection["per_bug"].items():
        repeats = "; ".join(
            f"r{r['repeat']}: {r['outcome'].replace('_', ' ')} ({r['detail']})" for r in row["runs"]
        )
        lines.append(
            f"| {bug}{' (held out)' if row['heldout'] else ''} | {row['n']} "
            + " | ".join(str(row[o]) for o in OUTCOMES)
            + f" | {row['confirmed_k']}/{row['n']} | {row['any_k']}/{row['n']} | {repeats} |"
        )
    lines += [
        "",
        "## False alarms and noise",
        "",
        "| Run type | Runs | Judged flows | False alarms | Rate | Flows with a baseline result "
        "| Noise | Rate |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for kind, row in sorted(alarms["by_kind"].items()):
        lines.append(
            f"| {kind} | {row['runs']} | {row['judged']} | {row['false_alarms']} "
            f"| {pct(row['false_alarm_rate'])} | {row['known_change']} | {row['noise']} "
            f"| {pct(row['noise_rate'])} |"
        )
    for title, items in (
        ("False alarms", alarms["false_alarm_list"]),
        ("Noise", alarms["noise_list"]),
        ("Unattributed behaviour changes (bug runs, for review)", alarms["unattributed"]),
    ):
        if items:
            lines += ["", f"{title}:"]
            lines += [
                f"- {i['run']} {i['flow']}" + (f": {i['how']}" if i.get("how") else "")
                for i in items
            ]
    if heal:
        lines += [
            "",
            "## Self-healing (compiled tests, zero LLM)",
            "",
            "| Flag | Expected breaks | Healed | Healed then failed | Refused | Not healable "
            "| Not exercised | Unaffected | Heal rate |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for flag, row in heal["per_flag"].items():
            lines.append(
                f"| {flag} | {row['expected_breaks']} | {row['healed']} "
                f"| {row['healed_then_failed']} | {row['refused']} | {row['not_healable']} "
                f"| {row['not_exercised']} | {row['unaffected']} | {pct(row['heal_rate'])} |"
            )
        lines += [
            "",
            f"Masked bugs: {heal['masked']}"
            + (f" ({heal['masked_list']})" if heal["masked_list"] else "")
            + f". False heals: {len(heal['false_heals'])}"
            + (f" ({heal['false_heals']})" if heal["false_heals"] else "")
            + f". Bugs with no compiled test of their stories: "
            f"{', '.join(heal['bugs_without_compiled_test']) or 'none'}.",
            "",
            "| Bug | " + " | ".join(heal["compiled_tests"]) + " |",
            "|---" * (len(heal["compiled_tests"]) + 1) + "|",
        ]
        for bug, tests in sorted(heal["bug_tests"].items()):
            lines.append(
                f"| {bug} | "
                + " | ".join(tests.get(t, "-").replace("_", " ") for t in heal["compiled_tests"])
                + " |"
            )
    lines += [
        "",
        "## Judge accuracy",
        "",
        f"{judge['right']} of {judge['auto_labelled']} auto-labelled flows right; "
        f"{judge['to_label']} not auto-labelled (to_label.csv).",
        "",
        "| Truth \\ judge | real_bug | supported_pass | unsupported_pass | other |",
        "|---|---|---|---|---|",
    ]
    for truth in ("bug", "not_bug"):
        cells = [
            str(judge["confusion"].get(f"{truth}|{got}", 0))
            for got in ("real_bug", "supported_pass", "unsupported_pass", "other")
        ]
        lines.append(f"| {truth} | " + " | ".join(cells) + " |")
    wrong = [c for c in judge["cases"] if not c["right"]]
    if wrong:
        lines += ["", "Wrong labels:"]
        lines += [
            f"- {c['run']} {c['flow']}: {c['label']} (truth {c['truth']}; {c['why']})"
            for c in wrong
        ]
    lines += [
        "",
        "## Cost",
        "",
        "| Run | Mode | Flows | LLM calls | Provider requests | Tokens in / out | Seconds "
        "| By role | By model |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in cost["per_run"]:
        lines.append(
            f"| {row['run']} | {row['mode']} | {row['flows']} | {row['calls']} "
            f"| {row['provider_requests']} | {row['input_tokens']} / {row['output_tokens']} "
            f"| {row['seconds']} | {row['by_role']} | {row['by_model']} |"
        )
    lines += [
        "",
        "Per story (mean per run): "
        + "; ".join(
            f"{story} {row['flows']} flows, {row['calls']} calls, {row['seconds']} s"
            for story, row in cost["per_story"].items()
        ),
        "",
        "## Limitations",
        "",
        LIMITATIONS,
        "",
    ]
    return "\n".join(lines)


def write_to_label(rows: list[dict], path: Path) -> None:
    fields = [
        "run",
        "flow",
        "story",
        "criteria",
        "verdict",
        "label",
        "baseline",
        "behaviour_changed",
        "why",
        "your_label",
    ]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                row | {"criteria": " ".join(map(str, row["criteria"])), "your_label": ""}
            )


def main(campaign_path: Path, out: Path) -> int:
    campaign = json.loads(campaign_path.read_text())
    results = RESULTS / campaign["id"]
    results.mkdir(parents=True, exist_ok=True)
    runs = load_runs(results)
    heal_path = results / "heal.json"
    heal = json.loads(heal_path.read_text()) if heal_path.exists() else None
    metrics = compute(campaign, runs, heal)
    judge = metrics["judge"]
    write_to_label(judge.pop("to_label_rows"), results / "to_label.csv")
    with (results / "judge_cases.jsonl").open("w") as handle:
        for case in judge["cases"]:
            handle.write(json.dumps(case, ensure_ascii=False) + "\n")
    write_json(results / "metrics.json", metrics)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown(metrics, campaign))
    print(f"wrote {results / 'metrics.json'} and {out}")
    det = metrics["detection"]
    print(
        f"confirmed {pct(det['confirmed_rate'])}, confirmed or changed {pct(det['any_rate'])}, "
        f"false alarms {metrics['alarms']['false_alarms']}, noise {metrics['alarms']['noise']}, "
        f"judge {judge['right']}/{judge['auto_labelled']}"
    )
    return 0
