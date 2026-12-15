"""Apply recorded heals to a compiled test and its sidecar, explicitly and with a diff."""

import ast
import difflib
import json
import subprocess
import sys
from pathlib import Path

from web_qa_agent.llm.config import ROOT


def _locator_arg(tree: ast.AST, step_id: str) -> ast.expr | None:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "locator"
            and len(node.args) == 2
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == step_id
        ):
            return node.args[1]
    return None


def apply_heals(heals_file: Path, write: bool = True) -> tuple[str, list[str]]:
    """Returns the diff and notes. Only successful, name-based heals are applied."""
    report = json.loads(Path(heals_file).read_text())
    test_file, sidecar_file = Path(report["test_file"]), Path(report["sidecar"])
    source = test_file.read_text()
    sidecar = json.loads(sidecar_file.read_text())
    notes, edits = [], []
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    for heal in report["heals"]:
        step_id = heal["step"]
        if heal["outcome"] != "healed":
            notes.append(f"{step_id}: not applied ({heal['outcome']})")
            continue
        if not heal.get("new_locator_spec"):
            notes.append(f"{step_id}: not applied (only a position-based locator was found)")
            continue
        node = _locator_arg(tree, step_id)
        if node is None:
            notes.append(f"{step_id}: not applied (step not found in {test_file.name})")
            continue
        start = offsets[node.lineno - 1] + node.col_offset
        end = offsets[node.end_lineno - 1] + node.end_col_offset
        edits.append((start, end, heal["new_locator"]))
        entry = sidecar["steps"].setdefault(step_id, {})
        entry["locator"] = heal["new_locator_spec"]
        entry["fingerprint"] = heal.get("new_fingerprint") or entry.get("fingerprint")
        notes.append(f"{step_id}: {heal['old_locator']} -> {heal['new_locator']}")
    updated = source
    for start, end, text in sorted(edits, reverse=True):
        updated = updated[:start] + text + updated[end:]
    diff = "".join(
        difflib.unified_diff(
            source.splitlines(True), updated.splitlines(True), str(test_file), str(test_file)
        )
    )
    if write and edits:
        test_file.write_text(updated)
        subprocess.run(
            [sys.executable, "-m", "ruff", "format", "-q", str(test_file)], cwd=ROOT, check=False
        )
        sidecar_file.write_text(json.dumps(sidecar, indent=1, ensure_ascii=False) + "\n")
    return diff, notes
