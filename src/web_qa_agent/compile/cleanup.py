"""Deterministic clean-up of recorded steps before code generation."""

from dataclasses import dataclass, field

from web_qa_agent.compile.source import Step

SAME_KEYS = ("kind", "target", "within", "value", "key", "url", "text", "negate", "checked")
NAVIGATING = ("goto",)


@dataclass
class Cleaned:
    steps: list[Step]
    log: list[str] = field(default_factory=list)
    duplicates: list[int] = field(default_factory=list)  # step indexes that repeat the one before


def same_action(a: dict, b: dict) -> bool:
    return all(a.get(key) == b.get(key) for key in SAME_KEYS)


def clean(steps: list[Step], keep_failure: bool = False) -> Cleaned:
    """keep_failure (repro mode): also keep the failed check, which is the step to reproduce."""
    out = Cleaned([])
    for step in steps:
        kind = step.action["kind"]
        if kind == "done":
            continue  # the final done is not code; refused ones are dropped too
        if keep_failure and step.status == "failed":
            out.steps.append(step)
            continue
        if step.status != "ok":
            out.log.append(f"dropped step {step.index}: {step.status} ({kind})")
            continue
        out.steps.append(step)

    kept: list[Step] = []
    for position, step in enumerate(out.steps):
        following = out.steps[position + 1] if position + 1 < len(out.steps) else None
        if (
            step.action["kind"] == "goto"
            and following is not None
            and following.action["kind"] in NAVIGATING
        ):
            out.log.append(f"dropped step {step.index}: goto superseded by step {following.index}")
            continue
        kept.append(step)
    out.steps = kept

    for previous, step in zip(out.steps, out.steps[1:], strict=False):
        if not step.action["kind"].startswith("expect") and same_action(
            previous.action, step.action
        ):
            out.duplicates.append(step.index)
    return out
