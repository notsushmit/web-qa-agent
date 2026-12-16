"""Reads a passing run, from a run folder or from a committed *.recorded.json."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.story import Story, load_story


class NotCompilable(Exception):
    pass


@dataclass
class Step:
    index: int
    action: dict
    status: str
    locator: dict | None
    path_before: str
    path_after: str


@dataclass
class RunSource:
    story_path: Path
    story: Story
    bug_flags: str
    seed: str
    verdict: str
    steps: list[Step]
    origin: str  # where it was read from, for the generated header
    notes: list[str] = field(default_factory=list)
    data_key: str = ""  # what the run's test data was derived from (story or flow id)
    evidence: dict = field(default_factory=dict)  # for failed runs: where it failed


def _steps(raw: list[dict]) -> list[Step]:
    steps, path = [], "/"
    for item in raw:
        result = item.get("result", item)  # run folders nest the result, recordings do not
        after = item.get("path_after") or result.get("url_after") or path
        steps.append(
            Step(
                index=item["index"],
                action=item["action"],
                status=result.get("status", item.get("status")),
                locator=result.get("locator", item.get("locator")),
                path_before=path,
                path_after=after,
            )
        )
        path = after
    return steps


def load_source(path: Path, allow_fail: bool = False) -> RunSource:
    path = Path(path)
    if path.is_dir():
        verdict = json.loads((path / "verdict.json").read_text())
        raw = [json.loads(line) for line in (path / "steps.jsonl").read_text().splitlines()]
        story_path = _story_path(verdict["story"], path)
        flags, seed = verdict["bug_flags"], verdict["seed"]
    else:
        verdict = json.loads(path.read_text())
        raw = verdict["steps"]
        story_path = ROOT / verdict["story"]
        flags, seed = verdict["bug_flags"], verdict["seed"]
    if verdict["verdict"] != "pass" and not allow_fail:
        raise NotCompilable(f"{path} has verdict {verdict['verdict']}; only passing runs compile")
    try:
        origin = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        origin = path.name
    flow = verdict.get("flow") or {}
    return RunSource(
        story_path=story_path,
        story=load_story(story_path),
        bug_flags=str(flags).upper().replace(" ", "") or "NONE",
        seed=str(seed),
        verdict=verdict["verdict"],
        steps=_steps(raw),
        origin=origin,
        data_key=flow.get("id") or verdict["story"] if path.is_dir() else "",
        evidence=verdict.get("evidence") or {},
    )


def _story_path(story_id: str, run_dir: Path) -> Path:
    matches = sorted((ROOT / "stories").glob(f"*/{story_id}-*.yaml"))
    if len(matches) != 1:
        raise NotCompilable(f"cannot find the story file for {story_id} (run {run_dir})")
    return matches[0]


def recorded_runs(root: Path = ROOT / "tests" / "cassettes") -> list[Path]:
    return sorted(root.glob("*/*.recorded.json"))


def pick_for_all(paths: list[Path]) -> tuple[list[Path], list[str]]:
    """One passing recording per story: no flags first, then cosmetic-only; never a bug flag."""
    chosen: dict[str, tuple[int, Path]] = {}
    skipped = []
    for path in paths:
        data = json.loads(path.read_text())
        story = Path(data["story"]).name.split("-")[0]
        flags = [f for f in str(data["bug_flags"]).upper().split(",") if f and f != "NONE"]
        if data["verdict"] != "pass":
            continue
        if any(f.startswith("B") for f in flags):
            skipped.append(f"{path.name}: recorded with a bug flag on, not used as a source")
            continue
        rank = 0 if not flags else 1
        if story not in chosen or rank < chosen[story][0]:
            chosen[story] = (rank, path)
    return [p for _, p in sorted(chosen.values(), key=lambda item: item[1].name)], skipped
