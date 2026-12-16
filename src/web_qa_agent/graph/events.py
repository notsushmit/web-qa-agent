"""Structured event log (events.jsonl). Names are stable: Phase 6 maps them to spans.

suite.start, suite.end, node.start, node.end, plan.cached, plan.made, flow.dispatch,
flow.end, compiled.result, llm.call, llm.fallback, llm.spill, llm.note (skips, waits, repairs),
heal, reproduce.result, judge.decision, judge.override
"""

import contextvars
import json
import time
from datetime import UTC, datetime
from pathlib import Path

current_flow: contextvars.ContextVar[str | None] = contextvars.ContextVar("flow", default=None)


class EventLog:
    def __init__(self, path: Path, suite_id: str):
        self.path, self.suite_id = path, suite_id
        path.parent.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()

    def emit(self, event: str, **fields) -> None:
        record = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "t": round(time.monotonic() - self.started, 3),
            "event": event,
            "suite": self.suite_id,
            "flow": fields.pop("flow", None) or current_flow.get(),
            **fields,
        }
        with self.path.open("a") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def llm_listener(self, role: str):
        """Hook for LLMClient: one llm.call per completion, plus its fallback and spill events."""

        def listen(metrics) -> None:
            self.emit(
                "llm.call",
                role=role,
                entry=metrics.entry,
                model=metrics.model,
                latency_ms=metrics.latency_ms,
                input_tokens=metrics.input_tokens,
                output_tokens=metrics.output_tokens,
                cache_hit=metrics.cache_hit,
                wait_ms=metrics.wait_ms,
            )
            for item in metrics.events:
                name = {"spill": "llm.spill", "fallback": "llm.fallback"}.get(
                    item["event"], "llm.note"
                )
                self.emit(
                    name,
                    role=role,
                    **{k: v for k, v in item.items() if k != "event"},
                    kind=item["event"],
                )

        return listen


def read_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
