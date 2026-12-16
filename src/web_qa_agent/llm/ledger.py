"""Daily request and token counts per chain entry, kept on disk between processes."""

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
    def __init__(self, path: Path | None = None, clock: Clock | None = None):
        self.path = path or Path(os.environ.get("LLM_LEDGER", DEFAULT_PATH))
        self.clock = clock or Clock()
        self._data = {"day": None, "entries": {}}
        if self.path.exists():
            self._data = json.loads(self.path.read_text())
        self._roll()

    def _roll(self) -> None:
        today = quota_day(self.clock.now())
        if self._data.get("day") != today:
            self._data = {"day": today, "entries": {}}

    def _row(self, name: str) -> dict:
        self._roll()
        return self._data["entries"].setdefault(
            name, {"requests": 0, "input_tokens": 0, "output_tokens": 0, "exhausted": False}
        )

    def requests(self, name: str) -> int:
        return self._row(name)["requests"]

    def remaining(self, name: str, rpd: int) -> int:
        row = self._row(name)
        return 0 if row["exhausted"] else max(rpd - row["requests"], 0)

    def record_request(self, name: str) -> None:
        self._row(name)["requests"] += 1
        self._save()

    def forget_request(self, name: str) -> None:
        """Undo record_request for a call that never reached the provider (network failure)."""
        row = self._row(name)
        row["requests"] = max(0, row["requests"] - 1)
        self._save()

    def record_tokens(self, name: str, input_tokens: int, output_tokens: int) -> None:
        row = self._row(name)
        row["input_tokens"] += input_tokens
        row["output_tokens"] += output_tokens
        self._save()

    def mark_exhausted(self, name: str) -> None:
        self._row(name)["exhausted"] = True
        self._save()

    def snapshot(self) -> dict:
        self._roll()
        return json.loads(json.dumps(self._data))

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._data, indent=2))
        temporary.replace(self.path)
