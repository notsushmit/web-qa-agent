"""Reads the answer key. Only the eval harness imports this module; no target app does."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from web_qa_agent.llm.config import ROOT

GROUND_TRUTH = ROOT / "eval" / "ground_truth.yaml"
HELDOUT_TRUTH = ROOT / "eval" / "heldout_truth.yaml"
COMPILED = ROOT / "tests" / "compiled"


@dataclass
class Flag:
    id: str
    type: str  # bug | cosmetic
    stories: list[str]
    criteria: dict[str, list[int]] = field(default_factory=dict)  # bug: story -> criteria
    compiled: dict[str, list[str]] = field(default_factory=dict)  # cosmetic: test -> steps
    breaks_pattern: str | None = None
    trigger_rate: float | None = None
    heldout: bool = False

    def matches(self, story: str, criteria: list[int]) -> bool:
        """Does a flow on this story checking these criteria test this bug?"""
        if story not in self.stories:
            return False
        wanted = self.criteria.get(story) or []
        return not wanted or bool(set(wanted) & set(criteria))


def load_flags(path: Path = GROUND_TRUTH, heldout: bool = False) -> dict[str, Flag]:
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text())["flags"]
    flags = {}
    for entry in raw:
        flags[entry["id"]] = Flag(
            id=entry["id"],
            type=entry["type"],
            stories=list(entry["stories"]),
            criteria={k: list(v) for k, v in (entry.get("criteria") or {}).items()},
            compiled={k: list(v) for k, v in (entry.get("compiled") or {}).items()},
            breaks_pattern=entry.get("breaks_pattern"),
            trigger_rate=entry.get("trigger_rate"),
            heldout=heldout,
        )
    return flags


def statements(test: Path) -> list[tuple[str | None, str]]:
    """(step id, code) for every locator use and page-wide check in a compiled test, in order.
    Page-wide checks carry no step id in the code; their ids come from the sidecar, in order."""
    found, buffer, depth, body = [], "", 0, False
    for line in test.read_text().splitlines():
        stripped = line.strip()
        body = body or stripped.startswith("def test_")
        if not body:  # the module docstring mentions h.locator(...) too
            continue
        if depth == 0 and stripped.startswith('expect(page.locator("body"))'):
            found.append((None, stripped))
            continue
        if depth == 0 and "h.locator(" not in line:
            continue
        buffer += " " + stripped
        depth += line.count("(") - line.count(")")
        if depth <= 0:
            step = re.search(r'"(step-\d+)"', buffer)
            found.append((step.group(1) if step else None, buffer.strip()))
            buffer, depth = "", 0
    sidecar = test.with_name(test.stem.removeprefix("test_") + ".locators.json")
    if sidecar.exists():
        steps = json.loads(sidecar.read_text())["steps"]
        pagewide = iter(
            k for k, v in sorted(steps.items()) if v["locator"] is None and v["assertion"]
        )
        found = [(step or next(pagewide, None), code) for step, code in found]
    return found


def steps_broken_by(flag: Flag, root: Path = COMPILED / "buggy_shop") -> dict[str, list[str]]:
    """The compiled-test steps whose code matches the flag's breaks_pattern."""
    if not flag.breaks_pattern:
        return {}
    pattern, hits = re.compile(flag.breaks_pattern), {}
    for test in sorted(root.glob("test_*.py")):
        steps = sorted({s for s, code in statements(test) if s and pattern.search(code)})
        if steps:
            hits[test.name] = steps
    return hits
