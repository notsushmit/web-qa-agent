"""`eval run`: execute a campaign, safely restartable at any time.

Each run is one `web-qa-agent suite` process against buggy-shop and its baseline, started with
the run's flags and seed. Its trace-level folder is runs/campaign-<id>/<run>/ (not tracked); its
summary (tracked) is eval/results/<id>/runs/<run>.json and its cassettes (tracked, for the CI
gate) eval/results/<id>/cassettes/<run>/.

- A run with a valid summary is never redone.
- A run folder with a checkpoint but no summary (the process was stopped) is resumed.
- A run that lost flows to the daily quota is marked invalid and started again from scratch.
- Before each run that needs the models, today's remaining slice (docs/eval-method.md, Campaign
  rules) must hold the run's estimate times the start margin, and the campaign and run caps
  must allow it; otherwise the command stops cleanly and says when the quota resets.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from web_qa_agent.eval.settings import RESULTS, load_settings, prompt_hashes
from web_qa_agent.files import write_json
from web_qa_agent.graph.reproduce import behaviour_change, healed_steps
from web_qa_agent.llm.config import ROOT, load_config
from web_qa_agent.llm.ledger import PACIFIC, Ledger

QUOTA_SIGNS = ("LLM unavailable", "daily quota", "quota_exhausted", "no chain entry")


def results_dir(campaign: dict) -> Path:
    return RESULTS / campaign["id"]


def summary_path(campaign: dict, run: dict) -> Path:
    return results_dir(campaign) / "runs" / f"{run['id']}.json"


def run_folder(campaign: dict, run: dict) -> Path:
    return ROOT / "runs" / f"campaign-{campaign['id']}" / run["id"]


def cassette_folder(campaign: dict, run: dict) -> Path:
    return results_dir(campaign) / "cassettes" / run["id"]


# Budget ----------------------------------------------------------------------------------------


def remaining_slice(settings: dict, ledger: Ledger | None = None) -> dict[str, int]:
    """Today's requests left in each planning entry's slice (from the shared ledger)."""
    from web_qa_agent.eval.plan import daily_slices

    ledger = ledger or Ledger()
    return {
        name: max(0, size - ledger.requests(name)) for name, size in daily_slices(settings).items()
    }


def until_reset(now: datetime | None = None) -> str:
    now = (now or datetime.now(UTC)).astimezone(PACIFIC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    hours, rest = divmod(int((midnight - now).total_seconds()), 3600)
    return f"{hours} h {rest // 60} min (Pacific midnight)"


def campaign_calls(campaign: dict) -> int:
    """LLM provider requests the campaign's finished runs used."""
    total = 0
    for path in (results_dir(campaign) / "runs").glob("*.json"):
        total += json.loads(path.read_text())["llm"]["provider_requests"]
    return total


def may_start(campaign: dict, run: dict, settings: dict, ledger: Ledger | None = None):
    """(True, "") or (False, why) for a run that needs live model calls."""
    budget, needed = settings["budget"], run["estimate"]["calls"]
    if needed > budget["max_calls_per_run"]:
        return False, f"{run['id']} is estimated at {needed} calls, over max_calls_per_run"
    used = campaign_calls(campaign)
    if used + needed > budget["max_calls_per_campaign"]:
        return False, f"the campaign cap ({budget['max_calls_per_campaign']}) would be passed"
    left = sum(remaining_slice(settings, ledger).values())
    if needed * budget["start_margin"] > left:
        return False, (
            f"today's slice has {left} requests left; {run['id']} needs about {needed} "
            f"(x{budget['start_margin']} margin). Run again in {until_reset()}"
        )
    return True, ""


# One run ---------------------------------------------------------------------------------------


def start_shop(flags: list[str], seed: str, settings: dict) -> None:
    env = os.environ | {
        "BUG_FLAGS": ",".join(flags) or "none",
        "BUG_SEED": seed,
        "TEST_HOOKS": "1",
        "SHOP_DATE": settings["campaign"]["shop_date"],
    }
    subprocess.run(
        ["docker", "compose", "up", "--build", "--wait", "-d", "buggy-shop", "buggy-shop-baseline"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
    )


def suite_command(run: dict, settings: dict, folder: Path, cassettes: Path) -> list[str]:
    campaign = settings["campaign"]
    command = [
        sys.executable,
        "-m",
        "web_qa_agent.cli",
        "suite",
        "--target",
        campaign["target_url"],
        "--stories",
        campaign["stories"],
        "--only",
        ",".join(run["stories"]),
        "--mode",
        "explore",
        "--workers",
        str(campaign["workers"]),
        "--bug-flags",
        ",".join(run["flags"]) or "none",
        "--seed",
        run["seed"],
        "--reset",
        "--cassettes",
        str(cassettes),
    ]
    resume = (folder / "checkpoints.sqlite").exists()
    return command + (["--resume", str(folder)] if resume else ["--run-dir", str(folder)])


def summarise(run: dict, folder: Path, mode: str, seconds: float) -> dict:
    """What the metrics need from a finished run, without traces."""
    suite = json.loads((folder / "suite.json").read_text())
    events = [json.loads(x) for x in (folder / "events.jsonl").read_text().splitlines() if x]
    calls = [e for e in events if e["event"] == "llm.call"]
    plans = json.loads((folder / "plan.json").read_text())
    criteria = {f["id"]: f["criteria"] for p in plans.values() for f in p["flows"]}
    flows, quota = {}, 0
    for flow_id, outcome in sorted(suite["results"].items()):
        judgement = suite["judgements"].get(flow_id) or {}
        reproduction = suite["reproductions"].get(flow_id)
        change = behaviour_change(reproduction)
        baseline = (reproduction or {}).get("baseline") or {}
        flow_calls = [e for e in calls if e.get("flow") == flow_id]
        reason = (outcome or {}).get("reason", "") + " " + judgement.get("reason", "")
        if any(sign in reason for sign in QUOTA_SIGNS):
            quota += 1
        flows[flow_id] = {
            "story": flow_id.split("-")[0],
            "criteria": criteria.get(flow_id, []),
            "verdict": outcome["verdict"] if outcome else "not run",
            "source": outcome["source"] if outcome else None,
            "steps": outcome["steps"] if outcome else 0,
            "reason": (outcome or {}).get("reason", "")[:300],
            "claimed_bug": bool((outcome or {}).get("claimed_bug")),
            "suspect": (outcome or {}).get("suspect", []),
            "label": judgement.get("label"),
            "judge_label": judgement.get("judge_label"),
            "stage": judgement.get("stage"),
            "audit_label": (judgement.get("audit") or {}).get("label"),
            "overrides": len(judgement.get("overrides", [])),
            "reproduction": (reproduction or {}).get("result"),
            "baseline": baseline.get("result"),
            "baseline_heals": healed_steps(baseline.get("run") or {}),
            "behaviour_changed": change["changed"],
            "behaviour_how": change["how"][:300],
            "llm": {
                "calls": len(flow_calls),
                "provider_requests": sum(not e.get("cache_hit") for e in flow_calls),
                "input_tokens": sum(e.get("input_tokens", 0) for e in flow_calls),
                "output_tokens": sum(e.get("output_tokens", 0) for e in flow_calls),
            },
            "seconds": (outcome or {}).get("seconds", 0.0),
            "cassette_miss": bool((outcome or {}).get("cassette_miss"))
            or "cassette miss" in judgement.get("reason", ""),
        }
    by = lambda key: {  # noqa: E731
        k: sum(1 for e in calls if e.get(key) == k) for k in sorted({e.get(key) for e in calls})
    }
    return {
        "run": {k: run[k] for k in ("id", "config", "kind", "repeat", "flags", "stories", "seed")},
        "mode": mode,
        "prompts": prompt_hashes(),
        "finished": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds": round(seconds, 1),
        "suite_seconds": suite.get("seconds"),
        "llm": {
            "calls": len(calls),
            "provider_requests": sum(not e.get("cache_hit") for e in calls),
            "input_tokens": sum(e.get("input_tokens", 0) for e in calls),
            "output_tokens": sum(e.get("output_tokens", 0) for e in calls),
            "by_role": by("role"),
            "by_model": by("model"),
        },
        "quota_failures": quota,
        "valid": quota == 0,
        "flows": flows,
    }


def execute(campaign: dict, run: dict, settings: dict, mode: str, progress=print) -> dict | None:
    """Run (or resume) one live run; returns its summary, or None if the suite failed."""
    folder, cassettes = run_folder(campaign, run), cassette_folder(campaign, run)
    folder.parent.mkdir(parents=True, exist_ok=True)
    cassettes.mkdir(parents=True, exist_ok=True)
    start_shop(run["flags"], run["seed"], settings)
    command = suite_command(run, settings, folder, cassettes)
    env = os.environ | {"LLM_MODE": mode, "LLM_DAILY_SHARE": str(settings["budget"]["daily_share"])}
    started = time.monotonic()
    progress(f"{run['id']}: {' '.join(command[3:])}")
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    if done.returncode not in (0, 1, 3) or not (folder / "suite.json").exists():
        progress(f"{run['id']}: the suite failed ({done.returncode}): {done.stderr[-800:]}")
        return None
    return summarise(run, folder, mode, time.monotonic() - started)


def run_heal(campaign: dict, progress=print) -> dict:
    from web_qa_agent.heal.evaluate import evaluate

    report = evaluate(progress=progress)
    report["prompts"] = prompt_hashes()
    return report


def discard(campaign: dict, run: dict) -> None:
    """An invalid run is started again: its folder and summary are moved aside (kept)."""
    folder = run_folder(campaign, run)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    if folder.exists():
        folder.rename(folder.with_name(f"{folder.name}-invalid-{stamp}"))
    summary = summary_path(campaign, run)
    if summary.exists():
        summary.rename(summary.with_name(f"{summary.stem}-invalid-{stamp}.json"))


def status(campaign: dict) -> dict:
    done = [r for r in campaign["runs"] if finished(campaign, r)]
    left = [r for r in campaign["runs"] if not finished(campaign, r)]
    return {
        "finished": len(done),
        "runs": len(campaign["runs"]),
        "calls_left": sum(r["estimate"]["calls"] for r in left),
        "next": left[0]["id"] if left else None,
    }


def finished(campaign: dict, run: dict) -> bool:
    if run["kind"] == "heal":
        return (results_dir(campaign) / "heal.json").exists()
    path = summary_path(campaign, run)
    return path.exists() and json.loads(path.read_text()).get("valid", False)


def main(campaign_path: Path, mode: str = "record", only: list[str] | None = None) -> int:
    campaign = json.loads(campaign_path.read_text())
    settings = load_settings()
    if campaign["prompts"] != prompt_hashes():
        print(
            "the prompts changed since this campaign was planned "
            f"({campaign['prompts']} vs {prompt_hashes()}); plan a new campaign",
            file=sys.stderr,
        )
        return 2
    out = results_dir(campaign)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(campaign_path, out / "campaign.json")
    load_config()  # fail early on a broken chain config
    for run in campaign["runs"]:
        if only and run["id"] not in only:
            continue
        if finished(campaign, run):
            continue
        if run["kind"] == "heal":
            print("heal runs: compiled tests x every flag (no LLM)")
            write_json(out / "heal.json", run_heal(campaign))
            continue
        path = summary_path(campaign, run)
        if path.exists():  # a summary that is not valid: lost flows to the quota
            print(f"{run['id']}: invalid before (quota), starting it again")
            discard(campaign, run)
        if mode != "replay":
            ok, why = may_start(campaign, run, settings)
            if not ok:
                print(f"stopped: {why}")
                break
        summary = execute(campaign, run, settings, mode)
        if summary is None:
            print(f"stopped: {run['id']} failed; fix it and run again (finished runs are kept)")
            return 1
        write_json(path, summary)
        flows = summary["flows"].values()
        print(
            f"{run['id']}: {len(summary['flows'])} flows, "
            f"{sum(f['label'] == 'real_bug' for f in flows)} real_bug, "
            f"{sum(bool(f['behaviour_changed']) for f in flows)} behaviour changed, "
            f"{summary['llm']['provider_requests']} requests, {summary['seconds']} s"
            + ("" if summary["valid"] else " (INVALID: quota)")
        )
    state = status(campaign)
    print(
        f"campaign {campaign['id']}: {state['finished']}/{state['runs']} runs finished"
        + (
            f"; next {state['next']}, about {state['calls_left']} calls left"
            if state["next"]
            else "; FINISHED. Next: make eval-report"
        )
    )
    return 0
