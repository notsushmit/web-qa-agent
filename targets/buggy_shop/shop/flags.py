"""Optional behaviour switches, read once at start-up."""

import hashlib
import os

BUGS = tuple(f"B{n:02d}" for n in range(1, 11))
COSMETIC = tuple(f"C{n:02d}" for n in range(1, 11))
KNOWN = BUGS + COSMETIC


class Flags:
    def __init__(self, enabled: set[str] | None = None, seed: int = 0):
        enabled = enabled or set()
        if enabled - set(KNOWN):
            raise ValueError("unknown option")
        self.enabled = frozenset(enabled)
        self.seed = seed
        self.reset()

    @classmethod
    def from_env(cls) -> "Flags":
        raw = os.environ.get("BUG_FLAGS", "none").strip().lower()
        if raw in ("", "none"):
            chosen = set()
        elif raw == "all":
            chosen = set(KNOWN)
        else:
            chosen = {part.strip().upper() for part in raw.split(",") if part.strip()}
        return cls(chosen, int(os.environ.get("BUG_SEED", "0")))

    def on(self, flag: str) -> bool:
        return flag in self.enabled

    def reset(self) -> None:
        """Forget all run-time state, as if the app had just started."""
        self.scratch: dict = {}

    def roll(self, chance: float, session: str, number: int) -> bool:
        """True with the given probability. Depends only on the seed, who is shopping and how
        many times this session has done the thing before, so one shopper's pattern does not
        change when other shoppers use the app at the same time."""
        digest = hashlib.sha256(f"{self.seed}:{session}:{number}".encode()).digest()
        return int.from_bytes(digest[:8], "big") / 2**64 < chance
