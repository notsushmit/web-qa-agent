"""The healing ladder for one step.

1. The recorded locator matches exactly one element: use it.
2. Heuristic: score same-role candidates against the recorded fingerprint; accept the best only
   above a threshold and ahead of the runner-up by a margin.
3. Optional LLM tier (HEAL_LLM=on): one call picks a candidate by number, or none.
4. Otherwise fail with a report.

Guards: never across roles; assertion targets only move to an element with exactly the same
accessible name; asserted text and values are never touched.
"""

import difflib
import json
import os
import time
import tomllib
import warnings

from playwright.sync_api import Locator

from web_qa_agent.compile.render import locator_code
from web_qa_agent.heal.fingerprint import accessible_name, describe
from web_qa_agent.llm.config import ROOT


class HealFailed(AssertionError):
    pass


class HealWarning(UserWarning):
    pass


def settings() -> dict:
    with open(ROOT / "config" / "heal.toml", "rb") as handle:
        return tomllib.load(handle)


def similarity(a: str, b: str) -> float:
    a, b = (a or "").lower().strip(), (b or "").lower().strip()
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def inside(candidate: Locator, container: Locator) -> bool:
    handle = candidate.element_handle()
    for box in container.element_handles():
        if box.evaluate("(box, el) => box.contains(el)", handle):
            return True
    return False


def container_for(page, within: dict | None) -> Locator | None:
    if not within:
        return None
    scope = (
        page.get_by_role(within["role"], name=within["name"])
        if within.get("name")
        else (page.get_by_role(within["role"]))
    )
    if within.get("has_text"):
        scope = scope.filter(has_text=within["has_text"])
    return scope


def score(fingerprint: dict, facts: dict, in_container: bool | None, weights: dict) -> dict:
    """Per-feature similarity in [0, 1] and the weighted total over features that apply."""
    parts = {
        "name": similarity(fingerprint["name"], facts["name"]),
        "landmark": float(fingerprint.get("landmark") == facts.get("landmark")),
        "heading": similarity(fingerprint.get("heading"), facts.get("heading")),
        "tag": float(fingerprint.get("tag") == facts.get("tag")),
        "index": float(fingerprint.get("index_in_landmark") == facts.get("index_in_landmark")),
    }
    if fingerprint.get("label") or fingerprint.get("placeholder"):
        parts["label"] = max(
            similarity(fingerprint.get("label"), facts.get("label")),
            similarity(fingerprint.get("placeholder"), facts.get("placeholder")),
        )
    if fingerprint.get("text"):
        parts["text"] = similarity(fingerprint["text"], facts.get("text"))
    if in_container is not None:
        parts["within"] = float(in_container)
    total = sum(weights[k] * v for k, v in parts.items()) / sum(weights[k] for k in parts)
    return {"total": round(total, 3), **{k: round(v, 3) for k, v in parts.items()}}


def unique_locator(page, role: str, name: str, facts: dict, container: Locator | None):
    """The most readable locator that points at exactly the chosen element."""
    options = []
    if name:
        options.append((page.get_by_role(role, name=name, exact=True), {"name": name}))
        if container is not None and container.count() == 1:
            options.append((container.get_by_role(role, name=name, exact=True), {"in": "within"}))
        landmark = facts.get("landmark") or {}
        if landmark.get("name"):
            scope = page.get_by_role(landmark["role"], name=landmark["name"])
            options.append(
                (
                    scope.get_by_role(role, name=name, exact=True),
                    {"in": "landmark", "landmark": landmark},
                )
            )
    for locator, how in options:
        if locator.count() == 1:
            return locator, how
    return None, None


def describe_locator(role: str, name: str, how: dict, within: dict | None) -> tuple[str, dict]:
    new = {"role": role, "name": name, "exact": True, "within": None}
    if how.get("in") == "within":
        new["within"] = within
    elif how.get("in") == "landmark":
        new["within"] = {"role": how["landmark"]["role"], "name": how["landmark"]["name"]}
    return locator_code(new), new


def resolve(healer, step_id: str, locator: Locator) -> Locator:
    config = settings()
    page = healer.page
    deadline = time.monotonic() + config["wait_ms"] / 1000
    count = locator.count()
    while count == 0 and time.monotonic() < deadline:
        page.wait_for_timeout(100)
        count = locator.count()
    if count == 1:
        return locator

    step = healer.step(step_id)
    fingerprint = step.get("fingerprint")
    record = {
        "step": step_id,
        "kind": step.get("kind"),
        "assertion": bool(step.get("assertion")),
        "old_locator": locator_code(step["locator"]) if step.get("locator") else None,
        "matched": count,
        "tier": None,
        "outcome": "not healed",
    }
    healer.heals.append(record)
    if not fingerprint:
        record["reason"] = "no fingerprint recorded for this step"
        raise HealFailed(
            f"{step_id}: locator matched {count} elements and cannot heal: no fingerprint"
        )

    role = fingerprint["role"]
    peers_locator = page.get_by_role(role)
    peers = peers_locator.element_handles()[: config["max_candidates"]]
    container = container_for(page, fingerprint.get("within"))
    scored = []
    for index in range(len(peers)):
        candidate = peers_locator.nth(index)
        try:
            facts = describe(page, role, candidate, peers)
        except Exception:  # noqa: BLE001 - an element that vanished is not a candidate
            continue
        if record["assertion"] and facts["name"] != fingerprint["name"]:
            continue  # assertion targets only move, they are never renamed
        in_container = inside(candidate, container) if container is not None else None
        scored.append((score(fingerprint, facts, in_container, config["weights"]), facts, index))
    scored.sort(key=lambda item: -item[0]["total"])
    record["candidates"] = [
        {
            "name": facts["name"],
            "landmark": facts["landmark"],
            "heading": facts["heading"],
            "scores": parts,
        }
        for parts, facts, _ in scored[:5]
    ]
    record["fingerprint"] = fingerprint

    choice = None
    if scored:
        top = scored[0][0]["total"]
        runner_up = scored[1][0]["total"] if len(scored) > 1 else 0.0
        record["top"], record["runner_up"] = top, runner_up
        if top >= config["threshold"] and top - runner_up >= config["margin"]:
            choice, record["tier"] = scored[0], "heuristic"
    if choice is None and os.environ.get("HEAL_LLM") == "on" and scored:
        from web_qa_agent.heal.llm_tier import pick

        picked = pick(healer, step_id, fingerprint, scored[:8])
        if picked is not None:
            choice, record["tier"] = scored[picked], "llm"
    if choice is None:
        reason = (
            "no candidate with the same role"
            + (" and exactly the same name" if record["assertion"] else "")
            if not scored
            else f"best {record['top']:.2f}, runner-up {record['runner_up']:.2f}: below threshold "
            f"{config['threshold']} or margin {config['margin']}"
        )
        record["reason"] = reason
        raise HealFailed(
            f"{step_id}: recorded locator matched {count} elements and healing refused "
            f"({reason}).\nFingerprint: {json.dumps(fingerprint)}\nTop candidates: "
            f"{json.dumps(record['candidates'], ensure_ascii=False)}"
        )

    _, facts, index = choice
    new_locator, how = unique_locator(page, role, facts["name"], facts, container)
    if new_locator is None:
        new_locator, how = peers_locator.nth(index), {"in": "position", "index": index}
        record["new_locator"] = f"page.get_by_role({json.dumps(role)}).nth({index})"
        record["new_locator_spec"] = None
    else:
        record["new_locator"], record["new_locator_spec"] = describe_locator(
            role, facts["name"], how, fingerprint.get("within")
        )
    record["new_fingerprint"] = {**fingerprint, **facts}
    record["outcome"] = "healed"
    warnings.warn(
        HealWarning(
            f"{step_id} healed ({record['tier']}): {record['old_locator']} -> "
            f"{record['new_locator']}"
        ),
        stacklevel=3,
    )
    return new_locator


__all__ = ["HealFailed", "HealWarning", "accessible_name", "resolve"]
