"""Graph state: plain, serialisable data only. Browsers, clients and locks live in Runtime.

Per-flow results are dictionaries keyed by flow id and merged, so a node that runs twice (after
a resume) replaces its own entry instead of adding a second one.
"""

from operator import or_
from typing import Annotated, TypedDict

from pydantic import BaseModel, Field


def merge(left: dict | None, right: dict | None) -> dict:
    return or_(left or {}, right or {})


class StoryRef(BaseModel):
    id: str
    path: str
    title: str
    criteria: list[str]
    target: str


class FlowOutcome(BaseModel):
    """What one flow ended with, from a compiled test or an agent run."""

    flow_id: str
    story_id: str
    criteria: list[int]
    # pass | suspect | fail | agent_error | setup_failed | infra_error | not_checked
    verdict: str
    source: str  # compiled | agent
    reason: str = ""
    evidence: dict = Field(default_factory=dict)
    criteria_checks: dict[str, list[int]] = Field(default_factory=dict)
    steps: int = 0
    claimed_bug: str | None = None
    llm: dict = Field(default_factory=dict)
    run_dir: str = ""
    cassette_miss: bool = False
    seconds: float = 0.0
    detail: dict = Field(default_factory=dict)  # compiled: heals and test file
    suspect: list[str] = Field(default_factory=list)  # why a pass became `suspect`


class SuiteState(TypedDict, total=False):
    suite_id: str
    run_dir: str
    target_url: str
    baseline_url: str  # a build without the change under test; "" if the target has none
    target: str
    stories_dir: str
    mode: str  # fast | explore | both
    workers: int
    bug_flags: str
    seed: str
    only: str  # comma-separated story ids, or "" for every story in the folder
    stories: dict[str, dict]  # story id -> StoryRef
    plans: dict[str, dict]  # story id -> plan file content
    compiled: dict[str, dict]  # story id -> compiled test result (fast path)
    results: Annotated[dict[str, dict], merge]  # flow id -> FlowOutcome
    reproductions: Annotated[dict[str, dict], merge]  # flow id -> reproduction
    judgements: Annotated[dict[str, dict], merge]  # flow id -> judgement
    finished: bool


class WorkerInput(TypedDict):
    """What one Send branch receives: the flow and its story, nothing else."""

    flow: dict
    story: dict
    suite: dict  # target_url, bug_flags, seed
