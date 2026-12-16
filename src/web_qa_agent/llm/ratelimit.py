"""Requests-per-minute and tokens-per-minute limits per chain entry, shared by every caller.

Daily limits live in the ledger. One limiter per process: parallel workers must share it.
"""

import asyncio
from collections import deque
from dataclasses import dataclass, field

from web_qa_agent.llm.clock import Clock
from web_qa_agent.llm.config import ChainEntry

WINDOW = 60.0


@dataclass
class _Window:
    requests: deque = field(default_factory=deque)  # times
    tokens: deque = field(default_factory=deque)  # [time, tokens] pairs, adjustable
    blocked_until: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class Reservation:
    entry: str
    token_slot: list
    waited: float = 0.0  # seconds spent waiting for this slot


class RateLimiter:
    def __init__(self, clock: Clock | None = None, headroom: float = 1.0):
        self.clock = clock or Clock()
        self.headroom = headroom
        self._windows: dict[str, _Window] = {}

    def rpm(self, entry: ChainEntry) -> int:
        return max(1, int(entry.rpm * self.headroom))

    def tpm(self, entry: ChainEntry) -> int:
        return max(1, int(entry.tpm * self.headroom))

    def _window(self, name: str) -> _Window:
        return self._windows.setdefault(name, _Window())

    def _prune(self, window: _Window, now: float) -> None:
        while window.requests and window.requests[0] <= now - WINDOW:
            window.requests.popleft()
        while window.tokens and window.tokens[0][0] <= now - WINDOW:
            window.tokens.popleft()

    def wait_time(self, entry: ChainEntry, tokens: int) -> float:
        """Seconds until a call of `tokens` estimated tokens may start. inf if it never can."""
        rpm, tpm = self.rpm(entry), self.tpm(entry)
        if tokens > tpm:
            return float("inf")
        window, now = self._window(entry.name), self.clock.monotonic()
        self._prune(window, now)
        waits = [window.blocked_until - now]
        if len(window.requests) >= rpm:
            waits.append(window.requests[0] + WINDOW - now)
        used = sum(t for _, t in window.tokens)
        if used + tokens > tpm:
            freed = 0
            for moment, amount in window.tokens:
                freed += amount
                if used - freed + tokens <= tpm:
                    waits.append(moment + WINDOW - now)
                    break
        return max(0.0, *waits)

    async def acquire(self, entry: ChainEntry, tokens: int, max_wait: float) -> Reservation | None:
        """Reserve a slot, waiting up to max_wait. None means try another entry."""
        window = self._window(entry.name)
        waited = 0.0
        async with window.lock:
            while True:
                wait = self.wait_time(entry, tokens)
                if wait == 0:
                    now = self.clock.monotonic()
                    window.requests.append(now)
                    slot = [now, tokens]
                    window.tokens.append(slot)
                    return Reservation(entry.name, slot, waited)
                if wait > max_wait:
                    return None
                await self.clock.sleep(wait)
                waited += wait

    def reconcile(self, reservation: Reservation, actual_tokens: int) -> None:
        """Replace the estimate with what the provider reported."""
        reservation.token_slot[1] = actual_tokens

    def block(self, entry: ChainEntry, seconds: float) -> None:
        """Honour a provider's retry-after."""
        window = self._window(entry.name)
        window.blocked_until = max(window.blocked_until, self.clock.monotonic() + seconds)
