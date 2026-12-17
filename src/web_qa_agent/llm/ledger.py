"""Daily request and token counts per chain entry, kept on disk between processes."""

import contextlib
import fcntl
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from web_qa_agent.llm.clock import Clock
from web_qa_agent.llm.config import ROOT

PACIFIC = ZoneInfo("America/Los_Angeles")
DEFAULT_PATH = ROOT / ".state" / "llm-ledger.json"


def quota_day(moment: datetime) -> str:
    """Gemini free-tier daily quotas reset at midnight Pacific time."""
    return moment.astimezone(PACIFIC).date().isoformat()


class Ledger:
    """Safe across processes: every change takes an exclusive lock on a side file, reads the
    file as it is now, applies the change and writes it back. Two processes recording requests
    at once both count (see tests). Reads use the file as last written."""

    def __init__(self, path: Path | None = None, clock: Clock | None = None):
        self.path = path or Path(os.environ.get("LLM_LEDGER", DEFAULT_PATH))
        self.clock = clock or Clock()
        self._data = {"day": None, "entries": {}}
        self._load()

    def _load(self) -> None:
        # Missing, or (never with atomic writes) half-written: keep what we had.
        with contextlib.suppress(FileNotFoundError, json.JSONDecodeError):
            self._data = json.loads(self.path.read_text())
        self._roll()

    def _roll(self) -> None:
        today = quota_day(self.clock.now())
        if self._data.get("day") != today:
            self._data = {"day": today, "entries": {}}

    @contextlib.contextmanager
    def _change(self):
        """Lock, re-read, let the caller change self._data, write back, unlock."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                self._load()
                yield
                temporary = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
                temporary.write_text(json.dumps(self._data, indent=2))
                temporary.replace(self.path)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _row(self, name: str) -> dict:
        self._roll()
        return self._data["entries"].setdefault(
            name, {"requests": 0, "input_tokens": 0, "output_tokens": 0, "exhausted": False}
        )

    def requests(self, name: str) -> int:
        self._load()
        return self._row(name)["requests"]

    def remaining(self, name: str, rpd: int) -> int:
        self._load()
        row = self._row(name)
        return 0 if row["exhausted"] else max(rpd - row["requests"], 0)

    def record_request(self, name: str) -> None:
        with self._change():
            self._row(name)["requests"] += 1

    def forget_request(self, name: str) -> None:
        """Undo record_request for a call that never reached the provider (network failure)."""
        with self._change():
            row = self._row(name)
            row["requests"] = max(0, row["requests"] - 1)

    def record_tokens(self, name: str, input_tokens: int, output_tokens: int) -> None:
        with self._change():
            row = self._row(name)
            row["input_tokens"] += input_tokens
            row["output_tokens"] += output_tokens

    def mark_exhausted(self, name: str) -> None:
        with self._change():
            self._row(name)["exhausted"] = True

    def snapshot(self) -> dict:
        self._load()
        return json.loads(json.dumps(self._data))
