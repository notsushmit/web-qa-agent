"""Every metric in docs/eval-method.md, computed from stored run summaries and the heal report.
The section names below follow that file; change a definition there first, never only here."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from web_qa_agent.eval.truth import HELDOUT_TRUTH, Flag, load_flags

EXERCISED = ("pass", "suspect", "fail", "agent_error")
OUTCOMES = ("caught_confirmed", "caught_behaviour", "flagged_only", "missed", "not_exercised")
PASS_LABELS = ("supported_pass", "unsupported_pass")


def load_runs(results: Path) -> list[dict]:
    """Valid run summaries (invalid ones were moved aside with an -invalid- suffix)."""
    runs = []
    for path in sorted((results / "runs").glob("*.json")):
        if "-invalid-" in path.stem:
            continue
        summary = json.loads(path.read_text())
        if summary.get("valid", True):
            runs.append(summary)
    return runs


def all_flags(heldout: bool = True) -> dict[str, Flag]:
    flags = load_flags()
    if heldout and HELDOUT_TRUTH.exists():  # read here, at report time, and nowhere else
        flags |= load_flags(HELDOUT_TRUTH, heldout=True)
    return flags


def bugs_on(run: dict, flags: dict[str, Flag]) -> list[Flag]:
    return [flags[f] for f in run["run"]["flags"] if f in flags and flags[f].type == "bug"]


def matching(flow: dict, enabled: list[Flag]) -> list[str]:
    return [f.id for f in enabled if f.matches(flow["story"], flow["criteria"])]


# Bug detection --------------------------------------------------------------------------------


def bug_outcome(flag: Flag, flows: dict) -> tuple[str, str]:
    """(outcome, detail) for one bug in one run; the first rule that applies wins."""
    matched = {k: f for k, f in flows.items() if flag.matches(f["story"], f["criteria"])}
    hits = lambda test: sorted(k for k, f in matched.items() if test(f))  # noqa: E731
    if found := hits(lambda f: f["label"] == "real_bug"):
        return "caught_confirmed", ", ".join(found)
    if found := hits(lambda f: f["behaviour_changed"] is True):
        return "caught_behaviour", ", ".join(found)
    if found := hits(lambda f: f["verdict"] == "suspect" or f["label"] == "unconfirmed"):
        return "flagged_only", ", ".join(found)
    if found := hits(lambda f: f["verdict"] in EXERCISED):
        return "missed", ", ".join(found)
    if not matched:
        return "not_exercised", "no matching flow was planned"
    verdicts = Counter(f["verdict"] for f in matched.values())
    return "not_exercised", "matching flows ended " + ", ".join(
        f"{v} x{n}" for v, n in sorted(verdicts.items())
    )


def bug_detection(runs: list[dict], flags: dict[str, Flag]) -> dict:
    per_bug: dict[str, dict] = {}
    for run in runs:
        for flag in bugs_on(run, flags):
            outcome, detail = bug_outcome(flag, run["flows"])
            row = per_bug.setdefault(
                flag.id, {"heldout": flag.heldout, "runs": [], **dict.fromkeys(OUTCOMES, 0)}
            )
            row[outcome] += 1
            row["runs"].append(
                {
                    "run": run["run"]["id"],
                    "repeat": run["run"]["repeat"],
                    "outcome": outcome,
                    "detail": detail,
                }
            )
    for row in per_bug.values():
        n = len(row["runs"])
        row["n"] = n
        row["confirmed_k"] = row["caught_confirmed"]
        row["any_k"] = row["caught_confirmed"] + row["caught_behaviour"]
        row["confirmed_rate"] = round(row["confirmed_k"] / n, 3) if n else None
        row["any_rate"] = round(row["any_k"] / n, 3) if n else None

    def mean(key: str, heldout: bool) -> float | None:
        rows = [r for r in per_bug.values() if r["heldout"] == heldout and r["n"]]
        return round(sum(r[key] for r in rows) / len(rows), 3) if rows else None

    return {
        "per_bug": dict(sorted(per_bug.items())),
        "confirmed_rate": mean("confirmed_rate", False),
        "any_rate": mean("any_rate", False),
        "heldout_confirmed_rate": mean("confirmed_rate", True),
        "heldout_any_rate": mean("any_rate", True),
    }


# False alarms and noise -----------------------------------------------------------------------


def alarms_and_noise(runs: list[dict], flags: dict[str, Flag]) -> dict:
    kinds: dict[str, dict] = {}
    false_alarms, noise, unattributed = [], [], []
    for run in runs:
        kind, enabled = run["run"]["kind"], bugs_on(run, flags)
        row = kinds.setdefault(
            kind,
            {"runs": 0, "judged": 0, "false_alarms": 0, "known_change": 0, "noise": 0},
        )
        row["runs"] += 1
        for flow_id, flow in sorted(run["flows"].items()):
            where = {"run": run["run"]["id"], "flow": flow_id, "story": flow["story"]}
            matched = matching(flow, enabled)
            if flow["label"] not in (None, "not_judged"):
                row["judged"] += 1
            if flow["label"] == "real_bug" and not matched:
                row["false_alarms"] += 1
                false_alarms.append(where)
            if flow["behaviour_changed"] is not None:
                row["known_change"] += 1
            if flow["behaviour_changed"] is True:
                if kind in ("no_flags", "cosmetic_only"):
                    row["noise"] += 1
                    noise.append(where | {"how": flow["behaviour_how"]})
                elif not matched:
                    unattributed.append(where | {"how": flow["behaviour_how"]})
    for row in kinds.values():
        row["false_alarm_rate"] = (
            round(row["false_alarms"] / row["judged"], 3) if row["judged"] else None
        )
        row["noise_rate"] = (
            round(row["noise"] / row["known_change"], 3) if row["known_change"] else None
        )
    return {
        "by_kind": kinds,
        "false_alarms": len(false_alarms),
        "false_alarm_list": false_alarms,
        "noise": len(noise),
        "noise_list": noise,
        "unattributed": unattributed,
    }


# Self-healing ---------------------------------------------------------------------------------


def heal_metrics(heal: dict | None, flags: dict[str, Flag]) -> dict | None:
    if not heal:
        return None
    cells = heal["cells"]
    baseline_heals = {
        (story, h["step"])
        for story, row in cells.items()
        for h in row.get("none", {}).get("heals", [])
        if h["outcome"].startswith("healed")
    }
    per_flag, false_heals = {}, []
    for flag in sorted((f for f in flags.values() if f.type == "cosmetic"), key=lambda f: f.id):
        counts = Counter()
        steps = []
        for test, wanted in flag.compiled.items():
            story = test.removeprefix("test_").removesuffix(".py")
            cell = cells.get(story, {}).get(flag.id)
            for step in wanted:
                outcome = break_outcome(cell, step)
                counts[outcome] += 1
                steps.append({"test": test, "step": step, "outcome": outcome})
        expected = {
            (t.removeprefix("test_").removesuffix(".py"), s)
            for t, ss in flag.compiled.items()
            for s in ss
        }
        for story, row in cells.items():
            for record in row.get(flag.id, {}).get("heals", []):
                key = (story, record["step"])
                unexpected = key not in expected and key not in baseline_heals
                if record["outcome"].startswith("healed") and unexpected:
                    false_heals.append({"flag": flag.id, "story": story, "step": record["step"]})
        exercised = sum(n for o, n in counts.items() if o not in ("not_exercised", "unaffected"))
        per_flag[flag.id] = {
            "expected_breaks": sum(counts.values()),
            **{
                o: counts.get(o, 0)
                for o in (
                    "healed",
                    "healed_then_failed",
                    "refused",
                    "not_healable",
                    "not_exercised",
                    "unaffected",
                )
            },
            "heal_rate": round(counts.get("healed", 0) / exercised, 3) if exercised else None,
            "steps": steps,
        }
    healed = sum(r["healed"] for r in per_flag.values())
    exercised = sum(
        r["expected_breaks"] - r["not_exercised"] - r["unaffected"] for r in per_flag.values()
    )
    masked, bug_tests = [], {}
    for story, row in cells.items():
        for flag_id, cell in row.items():
            if flag_id in flags and flags[flag_id].type == "bug":
                outcome = {"masked": "masked", "not exercised": "compiled_miss"}.get(
                    cell["class"], "compiled_catch" if not cell["passed"] else "compiled_miss"
                )
                bug_tests.setdefault(flag_id, {})[story] = outcome
                if outcome == "masked":
                    masked.append({"flag": flag_id, "story": story})
    tested = {t for row in bug_tests.values() for t in row}
    not_exercised = sorted(
        f.id
        for f in flags.values()
        if f.type == "bug" and not f.heldout and not set(f.stories) & set(cells)
    )
    return {
        "per_flag": per_flag,
        "heal_rate": round(healed / exercised, 3) if exercised else None,
        "false_heals": false_heals,
        "masked": len(masked),
        "masked_list": masked,
        "bug_tests": bug_tests,
        "bugs_without_compiled_test": not_exercised,
        "compiled_tests": sorted(cells),
        "tested_stories": sorted(tested),
        "llm_requests": heal.get("llm_requests_during_eval"),
    }


def break_outcome(cell: dict | None, step: str) -> str:
    if cell is None:
        return "not_exercised"
    records = [h for h in cell["heals"] if h["step"] == step]
    if records:
        outcome = records[-1]["outcome"]
        if outcome == "not healed":
            return "refused"
        if outcome == "healed" and cell["passed"]:
            return "healed"
        return "healed_then_failed"
    if cell["passed"]:
        return "unaffected"
    if "contain text" in cell.get("message", "") or "to_contain_text" in cell.get("message", ""):
        return "not_healable"
    return "not_exercised"


# Cost -----------------------------------------------------------------------------------------


def cost(runs: list[dict]) -> dict:
    per_run, by_mode = [], defaultdict(lambda: Counter())
    story_totals: dict[str, list[dict]] = defaultdict(list)
    for run in runs:
        flows = list(run["flows"].values())
        mode = "fast" if run["run"]["kind"] == "fast" else "explore"
        per_run.append(
            {
                "run": run["run"]["id"],
                "mode": mode,
                "flows": len(flows),
                "calls": run["llm"]["calls"],
                "provider_requests": run["llm"]["provider_requests"],
                "input_tokens": run["llm"]["input_tokens"],
                "output_tokens": run["llm"]["output_tokens"],
                "seconds": run["suite_seconds"] or run["seconds"],
                "by_role": run["llm"]["by_role"],
                "by_model": run["llm"]["by_model"],
            }
        )
        stories = defaultdict(Counter)
        for flow in flows:
            stories[flow["story"]].update(
                {
                    "calls": flow["llm"]["calls"],
                    "input_tokens": flow["llm"]["input_tokens"],
                    "output_tokens": flow["llm"]["output_tokens"],
                    "seconds": flow["seconds"],
                    "flows": 1,
                }
            )
        for story, totals in stories.items():
            story_totals[story].append(dict(totals))
        by_mode[mode].update(
            {
                "runs": 1,
                "flows": len(flows),
                "calls": run["llm"]["calls"],
                "input_tokens": run["llm"]["input_tokens"],
                "output_tokens": run["llm"]["output_tokens"],
                "seconds": per_run[-1]["seconds"] or 0,
            }
        )
    modes = {}
    for mode, t in by_mode.items():
        modes[mode] = {
            **dict(t),
            "calls_per_flow": round(t["calls"] / t["flows"], 2) if t["flows"] else None,
            "tokens_per_flow": round((t["input_tokens"] + t["output_tokens"]) / t["flows"])
            if t["flows"]
            else None,
            "seconds_per_flow": round(t["seconds"] / t["flows"], 1) if t["flows"] else None,
            "calls_per_run": round(t["calls"] / t["runs"], 1),
        }
    per_story = {
        story: {
            key: round(sum(r[key] for r in rows) / len(rows), 1)
            for key in ("flows", "calls", "input_tokens", "output_tokens", "seconds")
        }
        for story, rows in sorted(story_totals.items())
    }
    return {"per_run": per_run, "by_mode": modes, "per_story": per_story}


# Judge accuracy -------------------------------------------------------------------------------


def judge_truth(flow: dict, enabled: list[Flag]) -> tuple[str | None, list[str], str]:
    """(truth, accepted labels, why) from the ground truth, flags and baseline; truth None means
    it cannot be auto-labelled."""
    matched = matching(flow, enabled)
    passed = flow["verdict"] == "pass"
    if not matched:
        accept = (
            list(PASS_LABELS)
            if passed
            else ["flaky", "agent_error", "story_ambiguous", "pre_existing", "unconfirmed"]
        )
        return "not_bug", accept, "matches no flag that is on"
    confirmed = (
        flow["baseline"] == "passes_on_baseline"
        if flow["verdict"] in ("fail", "agent_error")
        else flow["behaviour_changed"] is True
    )
    if confirmed:
        return "bug", ["unsupported_pass"] if passed else ["real_bug"], f"matches {matched}"
    return None, [], f"matches {matched} but the baseline does not confirm a difference"


def judge_accuracy(runs: list[dict], flags: dict[str, Flag]) -> dict:
    cases, to_label = [], []
    for run in runs:
        enabled = bugs_on(run, flags)
        for flow_id, flow in sorted(run["flows"].items()):
            if flow["label"] in (None, "not_judged"):
                continue
            truth, accept, why = judge_truth(flow, enabled)
            row = {
                "run": run["run"]["id"],
                "flow": flow_id,
                "story": flow["story"],
                "criteria": flow["criteria"],
                "verdict": flow["verdict"],
                "label": flow["label"],
                "baseline": flow["baseline"],
                "behaviour_changed": flow["behaviour_changed"],
                "why": why,
            }
            if truth is None:
                to_label.append(row)
                continue
            cases.append(row | {"truth": truth, "accept": accept, "right": flow["label"] in accept})
    confusion = Counter()
    for case in cases:
        got = case["label"] if case["label"] in ("real_bug", *PASS_LABELS) else "other"
        confusion[f"{case['truth']}|{got}"] += 1
    right = sum(c["right"] for c in cases)
    return {
        "auto_labelled": len(cases),
        "right": right,
        "accuracy": round(right / len(cases), 3) if cases else None,
        "confusion": dict(sorted(confusion.items())),
        "to_label": len(to_label),
        "cases": cases,
        "to_label_rows": to_label,
    }


# All ------------------------------------------------------------------------------------------


def prompt_sets(runs: list[dict]) -> list[dict]:
    seen = []
    for run in runs:
        if run["prompts"] not in seen:
            seen.append(run["prompts"])
    return seen


def compute(campaign: dict, runs: list[dict], heal: dict | None) -> dict:
    prompts = prompt_sets(runs + ([heal] if heal and "prompts" in heal else []))
    if len(prompts) > 1:
        raise ValueError(f"runs were made with different prompts: {prompts}")
    flags = all_flags()
    return {
        "campaign": campaign["id"],
        "runs": len(runs),
        "planned_runs": sum(r["kind"] != "heal" for r in campaign["runs"]),
        "heal_run": heal is not None,
        "prompts": prompts[0] if prompts else campaign.get("prompts"),
        "detection": bug_detection(runs, flags),
        "alarms": alarms_and_noise(runs, flags),
        "heal": heal_metrics(heal, flags),
        "cost": cost(runs),
        "judge": judge_accuracy(runs, flags),
    }
