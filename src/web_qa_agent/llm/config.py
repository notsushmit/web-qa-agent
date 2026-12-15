"""Typed view of config/llm.toml."""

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

    def entry(self, name: str) -> ChainEntry:
        return next(e for e in self.chain if e.name == name)


def load_config(path: Path = DEFAULT_PATH) -> LLMConfig:
    with open(path, "rb") as handle:
        return LLMConfig.model_validate(tomllib.load(handle))
