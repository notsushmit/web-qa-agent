"""Typed view of config/llm.toml."""

import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / "config" / "llm.toml"


class ChainEntry(BaseModel):
    name: str
    provider: Literal["gemini", "groq"]
    model: str
    rpm: int
    tpm: int
    rpd: int
    structured_output: bool = True
    thinking_level: str | None = None
    timeout_seconds: float = 60
    max_output_tokens: int = 600
    # Left out of its chain unless named in LLM_OPT_IN (comma-separated) or chosen explicitly.
    opt_in: bool = False


class Limits(BaseModel):
    max_prompt_tokens: int
    snapshot_token_budget: int
    rate_headroom: float = Field(0.8, gt=0, le=1)


class Retry(BaseModel):
    max_wait_seconds: float = 20
    backoff_base_seconds: float = 1.0
    backoff_cap_seconds: float = 8.0
    jitter: float = 0.5
    max_passes: int = 2


class LLMConfig(BaseModel):
    limits: Limits
    retry: Retry = Retry()
    chain: list[ChainEntry]
    judge_chain: list[ChainEntry] = []

    def for_role(self, role: str, opt_in: tuple[str, ...] | None = None) -> "LLMConfig":
        """The judge uses its own chain; everything else the main chain. Opt-in entries are
        left out unless named in `opt_in` (default: LLM_OPT_IN)."""
        if opt_in is None:
            opt_in = tuple(n.strip() for n in os.environ.get("LLM_OPT_IN", "").split(",") if n)
        chain = self.judge_chain if role == "judge" and self.judge_chain else self.chain
        chain = [e for e in chain if not e.opt_in or e.name in opt_in]
        return self.model_copy(update={"chain": chain})

    def entry(self, name: str) -> ChainEntry:
        return next(e for e in self.chain if e.name == name)


def load_config(path: Path = DEFAULT_PATH) -> LLMConfig:
    with open(path, "rb") as handle:
        return LLMConfig.model_validate(tomllib.load(handle))
