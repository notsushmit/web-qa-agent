"""Typed view of config/eval.toml, and the prompt versions a campaign records."""

import hashlib
import tomllib
from pathlib import Path

from web_qa_agent.llm.config import ROOT

DEFAULT_PATH = ROOT / "config" / "eval.toml"
RESULTS = ROOT / "eval" / "results"


def load_settings(path: Path = DEFAULT_PATH) -> dict:
    with open(path, "rb") as handle:
        return tomllib.load(handle)


def prompt_hashes() -> dict[str, dict[str, str]]:
    """Version and a short hash of every prompt the campaign depends on. The report refuses to
    mix runs made with different hashes."""
    from web_qa_agent.graph import judge, planner
    from web_qa_agent.heal import llm_tier
    from web_qa_agent.worker import prompt

    def entry(version: str, text: str) -> dict[str, str]:
        return {"version": version, "sha256": hashlib.sha256(text.encode()).hexdigest()[:12]}

    return {
        "planner": entry(planner.PLANNER_VERSION, planner.SYSTEM),
        "worker": entry(prompt.WORKER_PROMPT_VERSION, prompt.SYSTEM),
        "judge": entry(judge.JUDGE_PROMPT_VERSION, judge.SYSTEM),
        "heal_llm": entry("1", llm_tier.SYSTEM),
    }
