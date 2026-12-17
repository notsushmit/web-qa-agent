"""Recorded LLM replies, keyed by the request, so tests and CI replay runs without any calls.

The key covers the messages and the schema name only, not the provider or model, so a recording
replays whichever model answered it. Files are plain JSON and contain no keys or headers.

With WEB_QA_CASSETTE_LOG set, every replayed or newly recorded entry is appended to that file
(one JSON line: cassette, key, n, how). It shows which recordings a run used: `cassette-gc`
keeps only those, and resume tests check that finished flows asked for nothing again.
"""

import difflib
import hashlib
import json
import os
from pathlib import Path

from web_qa_agent.llm.errors import CassetteMiss
from web_qa_agent.llm.scope import current_scope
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
        # Per flow (llm.scope): keys looked up and entries added, so a crashed attempt can be
        # undone and its retry asks for the same recordings again.
        self._looked: dict[str | None, list[str]] = {}
        self._added: dict[str | None, list[dict]] = {}

    def lookup(self, messages: list[Message], schema_name: str) -> dict:
        key = request_key(messages, schema_name)
        matches = [i for i in self.interactions if i["key"] == key]
        if not matches:
            raise CassetteMiss(self.explain_miss(messages, schema_name))
        # Identical requests can occur more than once in a run; replay them in order.
        index = self._used.get(key, 0)
        self._used[key] = index + 1
        self._looked.setdefault(current_scope.get(), []).append(key)
        self._log(key, index, "replayed")
        return matches[min(index, len(matches) - 1)]

    def _log(self, key: str, index: int, how: str) -> None:
        path = os.environ.get("WEB_QA_CASSETTE_LOG")
        if not path:
            return
        name = self.path.resolve().as_posix()
        line = json.dumps(
            {"cassette": name, "key": key, "n": index, "how": how, "flow": current_scope.get()}
        )
        with open(path, "a") as handle:
            handle.write(line + "\n")

    def add(self, messages: list[Message], schema_name: str, reply: dict) -> None:
        key = request_key(messages, schema_name)
        index = sum(i["key"] == key for i in self.interactions)
        self._log(key, index, "recorded")
        entry = {"key": key, "schema": schema_name, "request": normalise(messages), **reply}
        self.interactions.append(entry)
        self._added.setdefault(current_scope.get(), []).append(entry)

    def rewind(self, scope: str) -> int:
        """Forget one flow's lookups and new recordings (its attempt crashed): the retry asks
        for the same entries from the start. Returns how many lookups were undone."""
        looked = self._looked.pop(scope, [])
        for key in looked:
            self._used[key] -= 1
        for entry in self._added.pop(scope, []):
            self.interactions.remove(entry)
        return len(looked)

    def save(self) -> None:
        from web_qa_agent.files import write_atomic

        body = {"version": 1, "interactions": self.interactions}
        write_atomic(self.path, json.dumps(body, indent=1, ensure_ascii=False) + "\n")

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


def read_log(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def collect_garbage(cassette: Path, log: list[dict], write: bool = True) -> tuple[int, int]:
    """Keep only the entries a run used (per key, as many as were asked for, in order).
    Returns (kept, removed)."""
    name = cassette.resolve().as_posix()
    used: dict[str, int] = {}
    for line in log:
        if line["cassette"] == name:
            used[line["key"]] = max(used.get(line["key"], 0), line["n"] + 1)
    body = json.loads(cassette.read_text())
    kept, seen = [], {}
    for interaction in body["interactions"]:
        key = interaction["key"]
        if seen.get(key, 0) < used.get(key, 0):
            kept.append(interaction)
            seen[key] = seen.get(key, 0) + 1
    removed = len(body["interactions"]) - len(kept)
    if write and removed:
        from web_qa_agent.files import write_atomic

        body["interactions"] = kept
        write_atomic(cassette, json.dumps(body, indent=1, ensure_ascii=False) + "\n")
    return len(kept), removed
