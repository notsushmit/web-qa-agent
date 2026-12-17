"""Structured event log (events.jsonl). Names are stable: Phase 6 maps them to spans.

suite.start, suite.end, node.start, node.end, plan.cached, plan.made, flow.dispatch,
flow.end, flow.crashed, flow.moved, browser.relaunched, compiled.result, llm.call,
llm.fallback, llm.spill, llm.note (skips, waits, repairs), heal, reproduce.result,
judge.decision, judge.override, fault.injected, fault.recovered, fault.unrecovered,
stale_page.detected, action.timeout
"""

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from web_qa_agent.llm.scope import current_scope as current_flow  # noqa: E402


class EventLog:
    def __init__(self, path: Path, suite_id: str):
        self.path, self.suite_id = path, suite_id
        path.parent.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()
        # Test hook: WEB_QA_FREEZE_AT="event[:role]:n" stops the whole process right after the
        # n-th such event, so a test can SIGKILL it at a known point (see tests/e2e).
        self.freeze, self.seen = freeze_point(), 0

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
        freeze = self.freeze
        if freeze and event == freeze[0] and freeze[1] in (None, fields.get("role")):
            self.seen += 1
            if self.seen == freeze[2]:
                frozen = f"{event} #{self.seen}\npid={os.getpid()}\n"
                (self.path.parent / "frozen").write_text(frozen)
                while True:  # blocks the event loop: nothing else in this process moves
                    time.sleep(60)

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


def freeze_point() -> tuple[str, str | None, int] | None:
    raw = os.environ.get("WEB_QA_FREEZE_AT", "")
    if not raw:
        return None
    parts = raw.split(":")
    event, count = parts[0], int(parts[-1])
    return event, (parts[1] if len(parts) == 3 else None), count


def read_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
