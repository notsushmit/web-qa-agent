"""`eval plan`: the campaign, built from the ground truth (docs/eval-method.md, Campaign rules).

Runs, in order: the heal runs (compiled tests, zero LLM), then repeat 1 of every live
configuration, then repeat 2, then repeat 3, so a campaign that stops early still covers every
configuration once. Each run carries an estimate of its LLM calls.
"""

import json
import math
from datetime import UTC, datetime
from pathlib import Path

from web_qa_agent.eval.settings import load_settings, prompt_hashes
from web_qa_agent.eval.truth import HELDOUT_TRUTH, Flag, load_flags
from web_qa_agent.llm.config import ROOT, load_config

PLANS = ROOT / "plans"
ALL_STORIES = [f"S{n:02d}" for n in range(1, 13)]


def group_bugs(flags: dict[str, Flag]) -> list[list[str]]:
    """Greedy groups in id order: a bug joins the first group none of whose bugs shares one of
    its stories. An intermittent bug (trigger_rate) always runs alone."""
    groups: list[list[str]] = []
    for flag in sorted((f for f in flags.values() if f.type == "bug"), key=lambda f: f.id):
        if flag.trigger_rate is not None:
            groups.append([flag.id])
            continue
        for group in groups:
            alone = any(flags[g].trigger_rate is not None for g in group)
            if not alone and not shared_stories([flags[g] for g in group] + [flag]):
                group.append(flag.id)
                break
        else:
            groups.append([flag.id])
    return groups


def shared_stories(flags: list[Flag]) -> set[str]:
    seen, shared = set(), set()
    for flag in flags:
        shared |= seen & set(flag.stories)
        seen |= set(flag.stories)
    return shared


def check_groups(groups: list[list[str]], flags: dict[str, Flag]) -> None:
    """The grouping rule, checked against the ground truth (raises if broken)."""
    for group in groups:
        if shared := shared_stories([flags[g] for g in group]):
            raise ValueError(f"group {group} shares stories {sorted(shared)}")
        if len(group) > 1 and any(flags[g].trigger_rate is not None for g in group):
            raise ValueError(f"group {group} mixes an intermittent bug with others")
    covered = sorted(g for group in groups for g in group)
    wanted = sorted(f.id for f in flags.values() if f.type == "bug")
    if covered != wanted:
        raise ValueError(f"groups cover {covered}, expected {wanted}")


def cached_flows(story: str, target: str) -> int | None:
    from web_qa_agent.graph.planner import PLANNER_VERSION

    path = PLANS / target / f"{story}.json"
    if not path.exists():
        return None
    plan = json.loads(path.read_text())
    return len(plan["flows"]) if plan.get("planner_version") == PLANNER_VERSION else None


def estimate(stories: list[str], settings: dict, planned: set[str]) -> dict[str, float]:
    """Expected LLM calls for one run, by role. `planned` holds stories already planned earlier
    in the campaign (their plan is cached by then)."""
    rates, target = settings["estimate"], settings["campaign"]["target"]
    flows = planner = 0.0
    for story in stories:
        known = cached_flows(story, target)
        flows += known if known is not None else rates["flows_per_story"]
        if known is None and story not in planned:
            planner += rates["planner_calls_per_new_story"]
    return {
        "planner": round(planner, 1),
        "worker": round(flows * rates["worker_calls_per_flow"], 1),
        "judge": round(flows * rates["judge_calls_per_flow"], 1),
        "flows": round(flows, 1),
    }


def configurations(flags: dict[str, Flag], settings: dict, heldout: bool) -> list[dict]:
    groups = group_bugs(flags)
    check_groups(groups, flags)
    configs = [{"config": "none", "kind": "no_flags", "flags": [], "stories": ALL_STORIES}]
    for n, group in enumerate(groups, 1):
        stories = sorted({s for g in group for s in flags[g].stories})
        configs.append(
            {"config": f"bugs-g{n}", "kind": "bug_group", "flags": group, "stories": stories}
        )
    cosmetic = sorted(f.id for f in flags.values() if f.type == "cosmetic")
    touched = sorted({s for c in cosmetic for s in flags[c].stories})
    configs.append(
        {"config": "cosmetic", "kind": "cosmetic_only", "flags": cosmetic, "stories": touched}
    )
    if heldout:
        configs.append(
            {
                "config": "heldout",
                "kind": "heldout",
                "flags": list(settings["campaign"]["heldout_flags"]),
                "stories": ALL_STORIES,
            }
        )
    return configs


def daily_slices(settings: dict) -> dict[str, int]:
    """Each planning entry's share of its requests per day."""
    share = settings["budget"]["daily_share"]
    config = load_config()
    entries = {e.name: e for e in config.chain + config.judge_chain}
    return {
        name: math.floor(entries[name].rpd * share)
        for name in settings["budget"]["planning_entries"]
    }


def by_model(total: float, slices: dict[str, int]) -> dict[str, int]:
    """Calls per model if each day fills the entries in chain order up to their slices."""
    per_day = sum(slices.values())
    days, left, counts = math.ceil(total / per_day) if per_day else 0, total, {}
    for name in slices:
        counts[name] = 0
    for _ in range(days):
        for name, size in slices.items():
            used = min(size, left)
            counts[name] += round(used)
            left -= used
    return counts


def build(
    campaign_id: str = "main",
    repeats: int | None = None,
    pilot: bool = False,
    settings: dict | None = None,
) -> dict:
    settings = settings or load_settings()
    flags = load_flags()
    heldout = HELDOUT_TRUTH.exists() and not pilot  # existence only: never read here
    configs = configurations(flags, settings, heldout)
    repeats = repeats or (1 if pilot else settings["campaign"]["repeats"])
    if pilot:  # no flags on 4 stories, the smallest bug group with a non-B10 bug, cosmetic
        bugs = [c for c in configs if c["kind"] == "bug_group" and len(c["flags"]) > 1]
        pilot_bugs = min(bugs, key=lambda c: len(c["stories"]))
        configs = [
            {**configs[0], "stories": ["S02", "S04", "S05", "S07"]},
            pilot_bugs,
            {**configs[-1], "stories": ["S01", "S02", "S07"]},
        ]
    runs = [
        {
            "id": "heal",
            "config": "heal",
            "kind": "heal",
            "repeat": 0,
            "flags": [],
            "stories": [],
            "estimate": {"planner": 0, "worker": 0, "judge": 0, "flows": 0, "calls": 0},
        }
    ]
    planned: set[str] = set()
    for repeat in range(1, repeats + 1):
        for config in configs:
            guess = estimate(config["stories"], settings, planned)
            planned |= set(config["stories"])
            guess["calls"] = round(guess["planner"] + guess["worker"] + guess["judge"])
            runs.append(
                {
                    "id": f"{config['config']}-r{repeat}",
                    **config,
                    "repeat": repeat,
                    "seed": str(repeat),
                    "estimate": guess,
                }
            )
    total = sum(r["estimate"]["calls"] for r in runs)
    slices = daily_slices(settings)
    per_day = sum(slices.values())
    return {
        "id": campaign_id,
        "created": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "prompts": prompt_hashes(),
        "repeats": repeats,
        "groups": {c["config"]: c["flags"] for c in configs if c["kind"] == "bug_group"},
        "heldout": heldout,
        "runs": runs,
        "estimate": {
            "calls": total,
            "by_role": {
                role: round(sum(r["estimate"][role] for r in runs))
                for role in ("planner", "worker", "judge")
            },
            "daily_slices": slices,
            "by_model": by_model(total, slices),
            "days": math.ceil(total / per_day) if per_day else None,
            "assumptions": (
                f"{settings['estimate']['worker_calls_per_flow']} worker and "
                f"{settings['estimate']['judge_calls_per_flow']} judge calls per flow; cached "
                f"plans give the flow count, else {settings['estimate']['flows_per_story']} per "
                f"story; each day {int(settings['budget']['daily_share'] * 100)}% of each "
                "planning entry's requests per day"
            ),
        },
    }


def write(campaign: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(campaign, indent=1, ensure_ascii=False) + "\n")


def describe(campaign: dict) -> str:
    est = campaign["estimate"]
    lines = [
        f"campaign {campaign['id']}: {len(campaign['runs'])} runs "
        f"({campaign['repeats']} repeat(s); groups {campaign['groups']})",
    ]
    for run in campaign["runs"]:
        lines.append(
            f"  {run['id']:16} {','.join(run['flags']) or 'no flags':42} "
            f"{len(run['stories']):2} stories  ~{run['estimate']['calls']} calls"
        )
    lines.append(
        f"estimated calls: {est['calls']} {est['by_role']}; by model {est['by_model']}; "
        f"daily slices {est['daily_slices']}; about {est['days']} day(s)"
    )
    return "\n".join(lines)
