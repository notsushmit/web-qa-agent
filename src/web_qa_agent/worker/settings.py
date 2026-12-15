import tomllib
from pathlib import Path

from pydantic import BaseModel

from web_qa_agent.llm.config import ROOT


class WorkerSettings(BaseModel):
    max_steps: int = 40
    history_full_steps: int = 4
    action_timeout_ms: int = 5000
    navigation_timeout_ms: int = 15000
    max_locator_errors: int = 4
    max_early_done: int = 1


def target_settings(target: str, path: Path = ROOT / "config" / "targets.toml") -> dict:
    """Observation settings for one target (story folder name); empty if none."""
    with open(path, "rb") as handle:
        return tomllib.load(handle).get(target, {})


def load_settings(path: Path = ROOT / "config" / "worker.toml") -> WorkerSettings:
    with open(path, "rb") as handle:
        return WorkerSettings(**tomllib.load(handle)["worker"])
