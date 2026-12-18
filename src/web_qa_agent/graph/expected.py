"""What a recorded suite run concluded, so a replay can be held to it (CI suite-replay)."""

import json
from pathlib import Path

from web_qa_agent.files import write_json
from web_qa_agent.graph.reproduce import behaviour_change


def conclusions(summary: dict) -> dict:
    flows = {}
    for flow_id, outcome in sorted(summary["results"].items()):
        flows[flow_id] = {
            "verdict": outcome["verdict"] if outcome else "not run",
            "source": outcome["source"] if outcome else None,
            "steps": outcome["steps"] if outcome else 0,
            "reproduction": (summary["reproductions"].get(flow_id) or {}).get("result"),
            "baseline": ((summary["reproductions"].get(flow_id) or {}).get("baseline") or {}).get(
                "result"
            ),
            "judge": (summary["judgements"].get(flow_id) or {}).get("label"),
            "behaviour_changed": behaviour_change(summary["reproductions"].get(flow_id))["changed"],
        }
    return {"mode": summary["mode"], "bug_flags": summary["bug_flags"], "flows": flows}


def save(summary: dict, path: Path) -> None:
    write_json(path, conclusions(summary))


def differences(summary: dict, path: Path) -> list[str]:
    expected, actual = json.loads(Path(path).read_text()), conclusions(summary)
    problems = []
    for flow_id in sorted(set(expected["flows"]) | set(actual["flows"])):
        want, got = expected["flows"].get(flow_id), actual["flows"].get(flow_id)
        if want != got:
            problems.append(f"{flow_id}: recorded {want}, replayed {got}")
    return problems
