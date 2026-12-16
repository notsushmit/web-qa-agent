from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass
class RawReply:
    """What a provider returns: the text and the token counts it reported."""

    text: str
    input_tokens: int
    output_tokens: int


@dataclass
class CallMetrics:
    entry: str | None
    model: str | None
    latency_ms: int
    input_tokens: int
    output_tokens: int
    cache_hit: bool
    fallback_used: bool
    attempts: int
    repaired: bool = False
    events: list[dict] = field(default_factory=list)
    wait_ms: int = 0  # time spent waiting on the rate limiter and backing off
