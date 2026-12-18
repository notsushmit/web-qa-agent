"""The one way to call an LLM: fallback chain, shared limits, quota ledger, cassettes, metrics."""

import json
import logging
import math
import os
import random
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError

from web_qa_agent.llm.cassette import Cassette
from web_qa_agent.llm.clock import Clock
from web_qa_agent.llm.config import ChainEntry, LLMConfig, load_config
from web_qa_agent.llm.errors import CassetteMiss, ChainExhausted, InvalidOutput, ProviderError
from web_qa_agent.llm.ledger import Ledger
from web_qa_agent.llm.providers import Provider, default_providers
from web_qa_agent.llm.ratelimit import RateLimiter
from web_qa_agent.llm.tokens import estimate_tokens
from web_qa_agent.llm.types import CallMetrics, Message, RawReply

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
Mode = Literal["live", "record", "replay"]
NO_RETRY = {"auth", "bad_request"}


@dataclass
class Completion[T: BaseModel]:
    value: T
    text: str
    metrics: CallMetrics


def parse_reply[T: BaseModel](text: str, schema: type[T]) -> T:
    """Validate a reply, tolerating code fences or prose around one JSON object."""
    body = text.strip()
    if not body.startswith("{"):
        start, end = body.find("{"), body.rfind("}")
        if start == -1 or end < start:
            raise ValueError("the reply contains no JSON object")
        body = body[start : end + 1]
    return schema.model_validate_json(body)


class LLMClient:
    def __init__(
        self,
        config: LLMConfig,
        providers: dict[str, Provider],
        limiter: RateLimiter,
        ledger: Ledger | None,
        mode: Mode = "replay",
        cassette: Cassette | None = None,
        clock: Clock | None = None,
        rng: random.Random | None = None,
    ):
        if mode in ("record", "replay") and cassette is None:
            raise ValueError(f"{mode} mode needs a cassette")
        self.config, self.providers, self.limiter, self.ledger = config, providers, limiter, ledger
        self.mode, self.cassette = mode, cassette
        self.clock = clock or limiter.clock
        self.rng = rng or random.Random()
        self.calls: list[CallMetrics] = []
        self.listeners: list = []  # called with each call's metrics (event log)
        # Record mode on a kept cassette (retry or resume): reuse replies already recorded.
        self.reuse_recorded = False
        self.faults = None  # a FaultInjector when faults are injected (web_qa_agent.faults)
        self.role = ""
        self.replay_chain = False  # replay through the fallback chain (only with LLM faults)

    def enable_faults(self, injector, role: str, ledger_path: Path) -> None:
        """Route calls through FaultyProvider. In replay, the cassette is served as a provider,
        so an injected timeout or 429 meets the same fallback, backoff and spill as live, and
        still nothing is sent anywhere. The ledger and limits are then the run's own."""
        from web_qa_agent.faults import FaultyProvider, ReplayProvider

        self.faults, self.role = injector, role
        if self.mode == "replay":
            self.replay_chain = True
            inner = ReplayProvider(self.cassette)
            self.providers = {name: FaultyProvider(inner, injector) for name in self.providers}
            self.limiter = RateLimiter(self.clock, headroom=1000.0)  # no real limits in replay
            self.ledger = Ledger(ledger_path)
        else:
            self.providers = {n: FaultyProvider(p, injector) for n, p in self.providers.items()}

    async def complete(self, messages: list[Message], schema: type[T]) -> Completion[T]:
        if os.environ.get("WEB_QA_FORBID_LLM") == "1":
            from web_qa_agent.heal.guard import LLMCallForbidden

            raise LLMCallForbidden("LLM call attempted while compiled tests forbid them")
        started = self.clock.monotonic()
        fault = None
        if self.faults is not None:
            fault, _number = self.faults.next_call(self.role)
            for provider in self.providers.values():
                provider.pending = fault
        if self.mode == "replay" and not self.replay_chain:
            completion = self._replay(messages, schema, started)
            self._notify(completion)
            return completion
        if self.replay_chain:
            try:
                completion = await self._call_chain(messages, schema, started)
            except Exception as error:
                if fault is not None and fault.fired:
                    self.faults.resolved(fault, False, error=str(error)[:200])
                raise
            completion.metrics.cache_hit = True  # served from the cassette, never sent
            self._fault_outcome(fault, completion)
            self._notify(completion)
            return completion
        if self.mode == "record" and self.reuse_recorded and self.cassette.interactions:
            # Recording on top of a kept cassette (a retried batch): reuse what is recorded.
            try:
                completion = self._replay(messages, schema, started)
            except CassetteMiss:
                completion = None
            if completion is not None:
                self._notify(completion)
                return completion
        completion = await self._call_chain(messages, schema, started)
        self._fault_outcome(fault, completion)
        self._notify(completion)
        if self.mode == "record":
            self.cassette.add(
                messages,
                schema.__name__,
                {
                    "text": completion.text,
                    "entry": completion.metrics.entry,
                    "model": completion.metrics.model,
                    "usage": {
                        "input_tokens": completion.metrics.input_tokens,
                        "output_tokens": completion.metrics.output_tokens,
                    },
                },
            )
            self.cassette.save()
        return completion

    def _fault_outcome(self, fault, completion: Completion) -> None:
        if fault is None or not fault.fired:
            return
        self.faults.resolved(
            fault,
            True,
            answered_by=completion.metrics.entry,
            fallbacks=sum(e["event"] == "fallback" for e in completion.metrics.events),
            waited_ms=completion.metrics.wait_ms,
        )

    def _notify(self, completion: Completion) -> None:
        for listener in self.listeners:
            listener(completion.metrics)

    def _replay(self, messages, schema, started) -> Completion:
        recorded = self.cassette.lookup(messages, schema.__name__)
        metrics = CallMetrics(
            entry=recorded.get("entry"),
            model=recorded.get("model"),
            latency_ms=int((self.clock.monotonic() - started) * 1000),
            input_tokens=recorded.get("usage", {}).get("input_tokens", 0),
            output_tokens=recorded.get("usage", {}).get("output_tokens", 0),
            cache_hit=True,
            fallback_used=False,
            attempts=0,
        )
        self.calls.append(metrics)
        return Completion(parse_reply(recorded["text"], schema), recorded["text"], metrics)

    def _backoff(self, attempt: int) -> float:
        retry = self.config.retry
        delay = min(retry.backoff_cap_seconds, retry.backoff_base_seconds * 2**attempt)
        return delay * (1 + retry.jitter * self.rng.random())

    async def _attempt(
        self, entry: ChainEntry, messages, schema, estimate, waited: list | None = None
    ) -> RawReply | None:
        """One call on one entry. None means the entry was too busy to wait for.
        Time spent waiting for the limiter is added to waited[0]."""
        reservation = await self.limiter.acquire(
            entry, estimate, self.config.retry.max_wait_seconds
        )
        if reservation is None:
            return None
        if waited is not None:
            waited[0] += reservation.waited
        self.ledger.record_request(entry.name)
        try:
            reply = await self.providers[entry.provider].generate(entry, messages, schema)
        except ProviderError as error:
            if error.kind == "network" or getattr(error, "injected", False):
                self.ledger.forget_request(entry.name)  # never reached the provider
            if error.kind == "quota_exhausted":
                self.ledger.mark_exhausted(entry.name)
            if error.retry_after:
                self.limiter.block(entry, error.retry_after)
            raise
        self.limiter.reconcile(reservation, reply.input_tokens + reply.output_tokens)
        self.ledger.record_tokens(entry.name, reply.input_tokens, reply.output_tokens)
        return reply

    async def _call_chain(self, messages, schema, started) -> Completion:
        estimate = sum(estimate_tokens(m.content) for m in messages)
        events: list[dict] = []
        attempts = failures = 0
        waited = [0.0]  # this call's own limiter and backoff waiting (the client is shared)
        totals = Counter()

        def note(kind: str, entry: ChainEntry, detail: str) -> None:
            event = {"event": kind, "entry": entry.name, "detail": detail}
            events.append(event)
            log.info("llm %s on %s: %s", kind, entry.name, detail)

        def needed_for(entry: ChainEntry) -> int:
            return estimate + entry.max_output_tokens

        for _ in range(self.config.retry.max_passes):
            usable = []
            for entry in self.config.chain:
                provider = self.providers.get(entry.provider)
                if provider is None or not provider.available():
                    note("skip", entry, "no API key or provider not installed")
                elif self.ledger.remaining(entry.name, daily_limit(entry)) <= 0:
                    note("skip", entry, "daily quota used up")
                elif needed_for(entry) > self.limiter.tpm(entry):
                    note(
                        "skip",
                        entry,
                        f"request of ~{needed_for(entry)} tokens exceeds "
                        f"{self.limiter.tpm(entry)} usable TPM",
                    )
                else:
                    usable.append(entry)
            # Spill: an entry that has capacity now goes before a busy one ahead of it in the
            # chain. Busy entries are still tried afterwards, waiting up to max_wait_seconds.
            waits = {e.name: self.limiter.wait_time(e, needed_for(e)) for e in usable}
            ready = [e for e in usable if waits[e.name] == 0]
            order = ready + [e for e in usable if waits[e.name] > 0]
            if ready and usable[0] is not ready[0]:
                first = usable[0]
                note(
                    "spill",
                    ready[0],
                    f"{first.name} busy for ~{waits[first.name]:.0f}s; {ready[0].name} free now",
                )
                events[-1]["avoided_wait_s"] = round(min(waits[first.name], 60.0), 1)
            requested, busy = False, []
            for entry in order:
                needed = needed_for(entry)
                try:
                    attempts += 1
                    reply = await self._attempt(entry, messages, schema, needed, waited)
                    if reply is None:
                        attempts -= 1
                        busy.append(self.limiter.wait_time(entry, needed))
                        note("skip", entry, "rate limit wait too long")
                        continue
                    requested = True
                    totals.update(input=reply.input_tokens, output=reply.output_tokens)
                    try:
                        value, text, repaired = parse_reply(reply.text, schema), reply.text, False
                    except (ValidationError, ValueError) as invalid:
                        note("repair", entry, str(invalid).splitlines()[0][:200])
                        repair = [
                            *messages,
                            Message(role="assistant", content=reply.text[:4000]),
                            Message(
                                role="user",
                                content=(
                                    f"Your reply was not valid: {str(invalid)[:600]}\n"
                                    "Reply again with only one JSON object that fits the format."
                                ),
                            ),
                        ]
                        attempts += 1
                        second = await self._attempt(entry, repair, schema, needed + 800, waited)
                        if second is None:
                            # This entry is rate-limited right now; ask the next one afresh.
                            attempts -= 1
                            note("skip", entry, "no capacity to repair an invalid reply")
                            continue
                        totals.update(input=second.input_tokens, output=second.output_tokens)
                        try:
                            value, text, repaired = (
                                parse_reply(second.text, schema),
                                second.text,
                                True,
                            )
                        except (ValidationError, ValueError) as again:
                            raise InvalidOutput(
                                f"{entry.model} gave invalid output twice: {str(again)[:300]}"
                            ) from None
                except ProviderError as error:
                    requested = True
                    failures += 1
                    note("fallback", entry, f"{error.kind}: {error}")
                    if error.kind not in NO_RETRY:
                        backoff = self._backoff(failures - 1)
                        waited[0] += backoff
                        await self.clock.sleep(backoff)
                    continue
                metrics = CallMetrics(
                    entry=entry.name,
                    model=entry.model,
                    latency_ms=int((self.clock.monotonic() - started) * 1000),
                    input_tokens=totals["input"],
                    output_tokens=totals["output"],
                    cache_hit=False,
                    fallback_used=failures > 0,
                    attempts=attempts,
                    repaired=repaired,
                    wait_ms=int(waited[0] * 1000),
                    events=events,
                )
                self.calls.append(metrics)
                return Completion(value, text, metrics)
            if busy and not requested:
                # Every usable entry is only busy: wait for the first free slot (at most a
                # minute, the limiter window) instead of giving up.
                pause = min(min(busy), 65.0)
                note("wait", self.config.chain[0], f"all entries busy; waiting {pause:.0f}s")
                waited[0] += pause
                await self.clock.sleep(pause)
        reasons = "; ".join(f"{e['entry']}: {e['detail']}" for e in events[-6:])
        raise ChainExhausted(f"no model in the chain could answer ({reasons})")

    def summary(self) -> dict:
        return summarize(self.calls)

    @staticmethod
    def metrics_dict(metrics: CallMetrics) -> dict:
        return asdict(metrics)


def summarize(calls: list[CallMetrics]) -> dict:
    """Totals for a list of calls; workers sharing one client summarise their own calls."""
    by_model = Counter(c.model for c in calls if c.model)
    return {
        "calls": len(calls),
        "provider_requests": sum(c.attempts for c in calls),
        "cache_hits": sum(c.cache_hit for c in calls),
        "input_tokens": sum(c.input_tokens for c in calls),
        "output_tokens": sum(c.output_tokens for c in calls),
        "fallbacks": sum(c.fallback_used for c in calls),
        "spills": sum(any(e["event"] == "spill" for e in c.events) for c in calls),
        "repairs": sum(c.repaired for c in calls),
        "models": dict(by_model),
        "latency_ms_total": sum(c.latency_ms for c in calls),
        "wait_ms_total": sum(c.wait_ms for c in calls),
    }


_SHARED: dict[str, object] = {}


def shared_ledger() -> Ledger:
    """One ledger object per process: separate objects over one file overwrote each other's
    counts (found when the planner, worker and judge clients ran in one suite)."""
    if "ledger" not in _SHARED:
        _SHARED["ledger"] = Ledger()
    return _SHARED["ledger"]


def shared_limiter(headroom: float = 1.0) -> RateLimiter:
    """One limiter per process, so parallel workers share the same limits."""
    if "limiter" not in _SHARED:
        _SHARED["limiter"] = RateLimiter(headroom=headroom)
    return _SHARED["limiter"]


def build_client(
    mode: Mode | None = None,
    cassette_path: Path | None = None,
    config: LLMConfig | None = None,
    fresh: bool = True,
) -> LLMClient:
    mode = mode or os.environ.get("LLM_MODE", "replay")
    if mode not in ("live", "record", "replay"):
        raise ValueError(f"LLM_MODE must be live, record or replay, not {mode!r}")
    cassette = Cassette(cassette_path) if cassette_path and mode != "live" else None
    if mode == "record" and cassette and cassette.interactions and fresh:
        cassette.interactions = []  # a new recording replaces the old one (not on resume)
    config = config or load_config()
    client = LLMClient(
        config,
        default_providers(),
        shared_limiter(config.limits.rate_headroom),
        None if mode == "replay" else shared_ledger(),
        mode,
        cassette,
    )
    client.reuse_recorded = not fresh
    return client


def daily_limit(entry: ChainEntry) -> int:
    """The requests per day this process may use on an entry: all of them, or the share in
    LLM_DAILY_SHARE (the eval campaign sets 0.8 to leave the rest for other use)."""
    share = float(os.environ.get("LLM_DAILY_SHARE", "1"))
    return math.floor(entry.rpd * share)


def describe_budget(ledger: Ledger, config: LLMConfig) -> list[dict]:
    """Remaining daily requests per chain entry, for printing before a live batch."""
    rows, seen = [], set()
    for entry in [*config.chain, *config.judge_chain]:
        if entry.name in seen:
            continue
        seen.add(entry.name)
        rows.append(
            {
                "entry": entry.name,
                "model": entry.model,
                "used": ledger.requests(entry.name),
                "remaining": ledger.remaining(entry.name, entry.rpd),
                "rpd": entry.rpd,
            }
        )
    return rows


def dumps(data) -> str:
    return json.dumps(data, indent=2, default=str)
