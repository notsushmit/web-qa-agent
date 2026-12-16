"""Test doubles for the LLM layer: a fake clock and a scripted provider."""

from datetime import UTC, datetime, timedelta

from web_qa_agent.llm.types import RawReply

GOOD = '{"answer": "yes"}'


class FakeClock:
    def __init__(self, start=datetime(2026, 12, 15, 12, 0, tzinfo=UTC)):
        self.start, self.t, self.slept = start, 0.0, []

    def monotonic(self):
        return self.t

    def now(self):
        return self.start + timedelta(seconds=self.t)

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


class FakeProvider:
    """Replies from a script per model: strings are replies, exceptions are raised."""

    def __init__(self, script=None, available=True, tokens=(100, 10)):
        self.script, self._available, self.tokens, self.calls = script or {}, available, tokens, []

    def available(self):
        return self._available

    async def generate(self, entry, messages, schema):
        self.calls.append((entry.model, messages))
        queue = self.script.get(entry.model, [GOOD])
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return RawReply(item, *self.tokens)


class ScriptedProvider(FakeProvider):
    """Answers every call with the next reply in one list, whatever the model."""

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)

    async def generate(self, entry, messages, schema):
        self.calls.append((entry.model, messages))
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return RawReply(item, 1000, 40)


class FlowScriptedProvider(FakeProvider):
    """Replies per flow (the graph's current flow), so parallel flows get their own script.
    Calls outside a flow (the planner) use the None key."""

    def __init__(self, scripts: dict):
        super().__init__()
        self.scripts = {key: list(replies) for key, replies in scripts.items()}

    async def generate(self, entry, messages, schema):
        from web_qa_agent.graph.events import current_flow

        key = current_flow.get()
        self.calls.append((key, messages))
        return RawReply(self.scripts[key].pop(0), 500, 30)
