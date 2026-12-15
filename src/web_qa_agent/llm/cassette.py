"""Recorded LLM replies, keyed by the request, so tests and CI replay runs without any calls.

The key covers the messages and the schema name only, not the provider or model, so a recording
replays whichever model answered it. Files are plain JSON and contain no keys or headers.
"""

import difflib
import hashlib
import json
from pathlib import Path

from web_qa_agent.llm.errors import CassetteMiss
from web_qa_agent.llm.types import Message


def normalise(messages: list[Message]) -> list[dict]:
    return [
        {"role": m.role, "content": "\n".join(line.rstrip() for line in m.content.splitlines())}
        for m in messages
    ]


def request_key(messages: list[Message], schema_name: str) -> str:
    body = json.dumps({"schema": schema_name, "messages": normalise(messages)}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:24]


class Cassette:
    def __init__(self, path: Path):
        self.path = path
        self.interactions: list[dict] = []
        if path.exists():
            self.interactions = json.loads(path.read_text())["interactions"]
        self._used: dict[str, int] = {}

    def lookup(self, messages: list[Message], schema_name: str) -> dict:
        key = request_key(messages, schema_name)
        matches = [i for i in self.interactions if i["key"] == key]
        if not matches:
            raise CassetteMiss(self.explain_miss(messages, schema_name))
        # Identical requests can occur more than once in a run; replay them in order.
        index = self._used.get(key, 0)
        self._used[key] = index + 1
        return matches[min(index, len(matches) - 1)]

    def add(self, messages: list[Message], schema_name: str, reply: dict) -> None:
        self.interactions.append(
            {
                "key": request_key(messages, schema_name),
                "schema": schema_name,
                "request": normalise(messages),
                **reply,
            }
        )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = {"version": 1, "interactions": self.interactions}
        self.path.write_text(json.dumps(body, indent=1, ensure_ascii=False) + "\n")

    def explain_miss(self, messages: list[Message], schema_name: str) -> str:
        wanted = normalise(messages)
        head = f"no recording for this request in {self.path} (schema {schema_name})"
        candidates = [i for i in self.interactions if i["schema"] == schema_name]
        if not candidates:
            return f"{head}; the cassette has no requests with this schema"

        def similarity(interaction: dict) -> float:
            a = json.dumps(interaction["request"])
            return difflib.SequenceMatcher(None, a, json.dumps(wanted), autojunk=False).ratio()

        closest = max(candidates, key=similarity)
        for index, (old, new) in enumerate(zip(closest["request"], wanted, strict=False)):
            if old != new:
                diff = difflib.unified_diff(
                    old["content"].splitlines(),
                    new["content"].splitlines(),
                    "recorded",
                    "requested",
                    n=1,
                    lineterm="",
                )
                lines = list(diff)[:40]
                return f"{head}; closest entry differs in message {index} ({new['role']}):\n" + (
                    "\n".join(lines)
                )
        counts = f"{len(closest['request'])} recorded messages, {len(wanted)} requested"
        return f"{head}; closest entry differs in length ({counts})"
