"""Optional behaviour switches, read once at start-up."""

import os
import random
import threading

BUGS = tuple(f"B{n:02d}" for n in range(1, 11))
COSMETIC = tuple(f"C{n:02d}" for n in range(1, 6))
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
        self._random = random.Random(self.seed)
        self._lock = threading.Lock()
        self.scratch: dict = {}

    def roll(self, chance: float) -> bool:
        """True with the given probability, following the seeded sequence."""
        with self._lock:
            return self._random.random() < chance
