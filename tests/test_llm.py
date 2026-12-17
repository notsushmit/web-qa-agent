"""LLM layer with fake providers and a fake clock. No network."""

import asyncio
import json
import random
from datetime import UTC, datetime

import pytest
from fakes import GOOD, FakeClock, FakeProvider
from pydantic import BaseModel

from web_qa_agent.llm.cassette import Cassette, request_key
from web_qa_agent.llm.client import LLMClient, parse_reply
from web_qa_agent.llm.config import ChainEntry, Limits, LLMConfig, Retry, load_config
from web_qa_agent.llm.errors import CassetteMiss, ChainExhausted, InvalidOutput, ProviderError
from web_qa_agent.llm.ledger import Ledger, quota_day
from web_qa_agent.llm.ratelimit import RateLimiter
from web_qa_agent.llm.types import Message


class Answer(BaseModel):
    answer: str


def entry(name, rpm=100, tpm=1_000_000, rpd=1000, **extra):
    return ChainEntry(
        name=name,
        provider="gemini",
        model=name,
        rpm=rpm,
        tpm=tpm,
        rpd=rpd,
        max_output_tokens=50,
        **extra,
    )


def make(chain, provider=None, tmp_path=None, mode="live", cassette=None, clock=None, ledger=None):
    clock = clock or FakeClock()
    config = LLMConfig(
        limits=Limits(max_prompt_tokens=9000, snapshot_token_budget=3500),
        retry=Retry(max_wait_seconds=120, max_passes=2),
        chain=chain,
    )
    ledger = ledger or Ledger(tmp_path / "ledger.json", clock)
    client = LLMClient(
        config,
        {"gemini": provider or FakeProvider()},
        RateLimiter(clock),
        ledger,
        mode,
        cassette,
        clock,
        random.Random(0),
    )
    return client, clock, ledger


def ask(client, text="hello"):
    messages = [Message(role="system", content="sys"), Message(role="user", content=text)]
    return asyncio.run(client.complete(messages, Answer))


def test_config_file_loads_with_the_expected_chain():
    config = load_config()
    assert [e.model for e in config.chain] == [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemma-4-31b-it",
    ]
    gemma = config.chain[2]
    usable = gemma.tpm * config.limits.rate_headroom
    assert config.limits.max_prompt_tokens + gemma.max_output_tokens < usable
    assert config.limits.rate_headroom == 0.8


def test_requests_per_minute_are_enforced(tmp_path):
    client, clock, _ = make([entry("a", rpm=2)], tmp_path=tmp_path)
    for _ in range(3):
        ask(client)
    assert clock.t >= 60


def test_tokens_per_minute_use_real_usage_after_the_call(tmp_path):
    provider = FakeProvider(tokens=(10, 5))
    client, clock, _ = make([entry("a", tpm=300)], provider, tmp_path)
    for _ in range(5):  # each estimate is ~52 tokens, but real usage is 15, so no waiting
        ask(client)
    assert clock.t == 0
    heavy = FakeProvider(tokens=(200, 50))
    client, clock, _ = make([entry("a", tpm=300)], heavy, tmp_path / "2")
    ask(client)
    ask(client)
    assert clock.t >= 60


def test_retry_after_is_respected_before_the_same_entry_is_used_again(tmp_path):
    provider = FakeProvider({"a": [ProviderError("rate_limit", "429", retry_after=30), GOOD]})
    client, clock, _ = make([entry("a")], provider, tmp_path)
    assert ask(client).value.answer == "yes"
    assert clock.t >= 30
    assert len(provider.calls) == 2


def test_failure_falls_back_down_the_chain(tmp_path):
    provider = FakeProvider({"a": [ProviderError("server", "503")]})
    client, clock, _ = make([entry("a"), entry("b")], provider, tmp_path)
    result = ask(client)
    assert result.metrics.model == "b" and result.metrics.fallback_used
    assert [e["event"] for e in result.metrics.events] == ["fallback"]
    assert clock.slept and clock.slept[0] >= 1  # backed off with jitter


def test_timeouts_fall_back_too(tmp_path):
    provider = FakeProvider({"a": [ProviderError("timeout", "slow")]})
    client, _, _ = make([entry("a"), entry("b")], provider, tmp_path)
    assert ask(client).metrics.entry == "b"


def test_exhausted_and_keyless_entries_are_skipped(tmp_path):
    clock = FakeClock()
    ledger = Ledger(tmp_path / "ledger.json", clock)
    for _ in range(3):
        ledger.record_request("a")
    provider = FakeProvider()
    client, _, _ = make(
        [entry("a", rpd=3), entry("b")], provider, tmp_path, clock=clock, ledger=ledger
    )
    assert ask(client).metrics.model == "b"
    assert [m for m, _ in provider.calls] == ["b"]
    keyless, _, _ = make([entry("a")], FakeProvider(available=False), tmp_path / "k")
    with pytest.raises(ChainExhausted, match="no API key"):
        ask(keyless)


def test_daily_quota_error_marks_the_entry_used_up(tmp_path):
    provider = FakeProvider({"a": [ProviderError("quota_exhausted", "429 per day")]})
    client, _, ledger = make([entry("a"), entry("b")], provider, tmp_path)
    ask(client)
    ask(client)
    assert ledger.remaining("a", 1000) == 0
    assert [m for m, _ in provider.calls] == ["a", "b", "b"]


def test_request_too_large_for_an_entry_skips_it(tmp_path):
    client, _, _ = make([entry("small", tpm=100), entry("big")], tmp_path=tmp_path)
    result = ask(client, "x" * 2000)
    assert result.metrics.model == "big"
    assert "exceeds" in result.metrics.events[0]["detail"]


def test_whole_chain_failing_is_an_agent_error(tmp_path):
    provider = FakeProvider(
        {"a": [ProviderError("server", "500")], "b": [ProviderError("auth", "403")]}
    )
    client, _, _ = make([entry("a"), entry("b")], provider, tmp_path)
    with pytest.raises(ChainExhausted, match="no model in the chain"):
        ask(client)


def test_ledger_resets_at_midnight_pacific_and_persists(tmp_path):
    # 07:59 UTC on 15 Dec is 23:59 on 14 Dec in Los Angeles.
    clock = FakeClock(datetime(2026, 12, 15, 7, 59, tzinfo=UTC))
    path = tmp_path / "ledger.json"
    Ledger(path, clock).record_request("a")
    assert Ledger(path, clock).requests("a") == 1
    clock.t += 120
    assert quota_day(clock.now()) == "2026-12-15"
    assert Ledger(path, clock).requests("a") == 0


def test_invalid_output_is_retried_once_with_the_error(tmp_path):
    provider = FakeProvider({"a": ["not json at all", GOOD]})
    client, _, _ = make([entry("a")], provider, tmp_path)
    result = ask(client)
    assert result.metrics.repaired and result.metrics.attempts == 2
    assert "not valid" in provider.calls[1][1][-1].content


def test_invalid_output_twice_is_an_agent_error(tmp_path):
    provider = FakeProvider({"a": ["nope", '{"wrong": 1}']})
    client, _, _ = make([entry("a"), entry("b")], provider, tmp_path)
    with pytest.raises(InvalidOutput):
        ask(client)


def test_replies_wrapped_in_fences_or_prose_are_parsed():
    assert parse_reply('Here you go:\n```json\n{"answer": "x"}\n```', Answer).answer == "x"


def test_record_then_replay_hits_and_ignores_which_model_answered(tmp_path):
    path = tmp_path / "cassette.json"
    provider = FakeProvider({"a": [ProviderError("server", "500")]})
    recorder, _, _ = make([entry("a"), entry("b")], provider, tmp_path, "record", Cassette(path))
    ask(recorder, "first")
    saved = json.loads(path.read_text())["interactions"][0]
    assert saved["model"] == "b" and "key" in saved and "api" not in json.dumps(saved).lower()

    player, _, _ = make(
        [entry("z")], FakeProvider(available=False), tmp_path, "replay", Cassette(path)
    )
    result = ask(player, "first")
    assert result.value.answer == "yes" and result.metrics.cache_hit and result.metrics.model == "b"


def test_replay_miss_is_loud_and_shows_the_difference(tmp_path):
    path = tmp_path / "cassette.json"
    recorder, _, _ = make([entry("a")], None, tmp_path, "record", Cassette(path))
    ask(recorder, "line one\nprice £12.00\nline three")
    player, _, _ = make([entry("a")], None, tmp_path, "replay", Cassette(path))
    with pytest.raises(CassetteMiss) as miss:
        ask(player, "line one\nprice £13.00\nline three")
    assert "message 1 (user)" in str(miss.value)
    assert "-price £12.00" in str(miss.value) and "+price £13.00" in str(miss.value)


def test_cassette_key_ignores_trailing_whitespace_only():
    a = [Message(role="user", content="hi  \nthere")]
    b = [Message(role="user", content="hi\nthere")]
    c = [Message(role="user", content="hi\nthere!")]
    assert request_key(a, "Answer") == request_key(b, "Answer") != request_key(c, "Answer")
    assert request_key(a, "Answer") != request_key(a, "Other")


def test_gemini_errors_are_classified_from_their_details():
    from web_qa_agent.llm.providers import classify_gemini

    def body(*details):
        return {"error": {"code": 429, "message": "quota", "details": list(details)}}

    retry = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"}
    per_minute = {
        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
        "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}],
    }
    per_day = {
        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
        "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}],
    }
    error = classify_gemini(429, body(per_minute, retry))
    assert (error.kind, error.retry_after) == ("rate_limit", 17.0)
    assert classify_gemini(429, body(per_day)).kind == "quota_exhausted"
    assert classify_gemini(503, {"error": {"message": "overloaded"}}).kind == "server"
    assert classify_gemini(400, {"error": {"message": "bad"}}).kind == "bad_request"


def test_live_providers_always_send_temperature_zero():
    from types import SimpleNamespace

    from web_qa_agent.llm.providers import GeminiProvider, GroqProvider

    sent = {}

    async def generate_content(model, contents, config):
        sent["gemini"] = config
        return SimpleNamespace(text=GOOD, usage_metadata=None)

    gemini = GeminiProvider(api_key="test")
    gemini._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    )

    async def create(**kwargs):
        sent["groq"] = kwargs
        message = SimpleNamespace(content=GOOD)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)

    groq = GroqProvider(api_key="test")
    groq._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    messages = [Message(role="system", content="s"), Message(role="user", content="u")]
    for name, provider in (("gemini", gemini), ("groq", groq)):
        for config_entry in load_config().chain:
            asyncio.run(provider.generate(config_entry, messages, Answer))
            temperature = sent[name].temperature if name == "gemini" else sent[name]["temperature"]
            assert temperature == 0


def test_only_daily_quota_spends_an_entry_for_the_day(tmp_path):
    """Per-minute 429s, 429s without details and 503s back off and fall back, then the entry is
    used again; only a per-day 429 marks it spent until the quota day changes."""
    from web_qa_agent.llm.providers import classify_gemini

    def quota(quota_id):
        violation = {
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": quota_id}],
        }
        retry = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "5s"}
        return {
            "error": {
                "code": 429,
                "message": "You exceeded your current quota",
                "details": [violation, retry],
            }
        }

    per_minute = classify_gemini(429, quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier"))
    bare = classify_gemini(429, {"error": {"message": "You exceeded your current quota"}})
    busy = classify_gemini(503, {"error": {"message": "high demand"}})
    per_day = classify_gemini(429, quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    assert [e.kind for e in (per_minute, bare, busy, per_day)] == [
        "rate_limit",
        "rate_limit",
        "server",
        "quota_exhausted",
    ]
    assert "PerMinute" in str(per_minute) and "retry after 5s" in str(per_minute)

    provider = FakeProvider({"a": [per_minute, bare, busy, GOOD]})
    client, clock, ledger = make([entry("a"), entry("b")], provider, tmp_path)
    for _ in range(4):
        ask(client)
        clock.t += 61  # later steps, after any retry-after has passed
    assert ledger.snapshot()["entries"]["a"]["exhausted"] is False
    assert ledger.remaining("a", 1000) == 1000 - 4
    assert [m for m, _ in provider.calls] == ["a", "b", "a", "b", "a", "b", "a"]

    spent = FakeProvider({"a": [per_day, GOOD]})
    client, clock, ledger = make([entry("a"), entry("b")], spent, tmp_path / "day")
    ask(client)
    clock.t += 61
    ask(client)
    assert ledger.snapshot()["entries"]["a"]["exhausted"] is True
    assert [m for m, _ in spent.calls] == ["a", "b", "b"]


def test_headroom_scales_per_minute_limits_only(tmp_path):
    clock = FakeClock()
    limiter = RateLimiter(clock, headroom=0.8)
    config = LLMConfig(
        limits=Limits(max_prompt_tokens=9000, snapshot_token_budget=3500, rate_headroom=0.8),
        retry=Retry(max_wait_seconds=120, max_passes=1),
        chain=[entry("a", rpm=10, tpm=1_000, rpd=3)],
    )
    client = LLMClient(
        config,
        {"gemini": FakeProvider(tokens=(1, 1))},
        limiter,
        Ledger(tmp_path / "l.json", clock),
        "live",
        None,
        clock,
        random.Random(0),
    )
    for _ in range(3):
        ask(client)
    assert clock.t == 0  # 3 of 8 usable per minute
    with pytest.raises(ChainExhausted, match="daily quota"):
        ask(client)  # RPD is not scaled: 3 of 3 used
    big = entry("b", rpm=100, tpm=1_000)
    assert limiter.wait_time(big, 850) == float("inf")  # over 80% of TPM never fits
    assert limiter.wait_time(big, 750) == 0
    eight = entry("c", rpm=10)
    for _ in range(8):
        asyncio.run(limiter.acquire(eight, 1, 0))
    assert asyncio.run(limiter.acquire(eight, 1, 0)) is None  # the ninth waits


def test_invalid_reply_without_capacity_to_repair_moves_down_the_chain(tmp_path):
    provider = FakeProvider({"a": ["not json"]})
    client, _, _ = make([entry("a", rpm=1), entry("b")], provider, tmp_path)
    client.config.retry.max_wait_seconds = 5  # the repair would need a 60 s wait on "a"
    result = ask(client)
    assert result.metrics.model == "b" and not result.metrics.repaired
    assert [e["detail"] for e in result.metrics.events if e["event"] == "skip"] == [
        "no capacity to repair an invalid reply"
    ]
    assert [m for m, _ in provider.calls] == ["a", "b"]


def test_spill_uses_a_free_entry_instead_of_waiting_and_is_not_a_fallback(tmp_path):
    provider = FakeProvider()
    client, clock, _ = make([entry("a", rpm=1), entry("b", rpm=1)], provider, tmp_path)
    first, second = ask(client), ask(client)
    assert (first.metrics.model, second.metrics.model) == ("a", "b")
    assert clock.t == 0  # nobody waited
    assert [e["event"] for e in second.metrics.events] == ["spill"]
    assert "a busy" in second.metrics.events[0]["detail"]
    assert not second.metrics.fallback_used
    third = ask(client)  # both busy now: wait for the one that frees first, in chain order
    assert third.metrics.model == "a" and 59 <= clock.t <= 61
    assert client.summary()["spills"] == 1 and client.summary()["fallbacks"] == 0


def test_each_call_reports_its_own_limiter_waiting(tmp_path):
    client, clock, _ = make([entry("a", rpm=1)], None, tmp_path)
    first, second = ask(client), ask(client)
    assert first.metrics.wait_ms == 0 and 59_000 <= second.metrics.wait_ms <= 61_000
    assert client.summary()["wait_ms_total"] == second.metrics.wait_ms
    spill_client, _, _ = make([entry("a", rpm=1), entry("b")], None, tmp_path / "s")
    ask(spill_client)
    spilled = ask(spill_client)
    assert spilled.metrics.wait_ms == 0 and spilled.metrics.events[0]["avoided_wait_s"] >= 59


def test_network_failures_fall_back_and_do_not_count_against_quota(tmp_path):
    provider = FakeProvider({"a": [ProviderError("network", "connection failed: ConnectError")]})
    client, _, ledger = make([entry("a"), entry("b")], provider, tmp_path)
    result = ask(client)
    assert result.metrics.model == "b"
    assert ledger.requests("a") == 0 and ledger.requests("b") == 1
    assert result.metrics.events[0]["detail"].startswith("network")


def test_gemini_maps_connection_errors_to_network(monkeypatch):
    from types import SimpleNamespace

    import httpx

    from web_qa_agent.llm.providers import GeminiProvider

    async def broken(**kwargs):
        raise httpx.ConnectError("offline")

    provider = GeminiProvider(api_key="test")
    provider._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=broken))
    )
    messages = [Message(role="user", content="hi")]
    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.generate(load_config().chain[0], messages, Answer))
    assert error.value.kind == "network"


def test_when_every_entry_is_only_busy_the_client_waits_instead_of_failing(tmp_path):
    client, clock, _ = make([entry("a", rpm=1)], None, tmp_path)
    client.config.retry.max_wait_seconds = 5  # the slot frees after ~60 s, beyond the cap
    ask(client)
    second = ask(client)
    assert second.metrics.model == "a" and 59 <= clock.t <= 66
    assert [e["event"] for e in second.metrics.events] == ["skip", "wait"]


def test_clients_built_in_one_process_share_one_ledger(tmp_path, monkeypatch):
    from web_qa_agent.llm import client as client_module
    from web_qa_agent.llm.client import build_client

    monkeypatch.setenv("LLM_LEDGER", str(tmp_path / "ledger.json"))
    monkeypatch.setattr(client_module, "_SHARED", {})
    worker = build_client("live")
    judge = build_client("live", config=load_config().for_role("judge"))
    assert worker.ledger is judge.ledger
    worker.ledger.record_request("flash-lite-3.5")
    judge.ledger.record_request("flash-lite-3.5")
    saved = json.loads((tmp_path / "ledger.json").read_text())
    assert saved["entries"]["flash-lite-3.5"]["requests"] == 2


def test_cassette_hit_log_and_garbage_collection(tmp_path, monkeypatch):
    from web_qa_agent.llm.cassette import Cassette, collect_garbage, read_log
    from web_qa_agent.llm.types import Message

    log = tmp_path / "hits.jsonl"
    monkeypatch.setenv("WEB_QA_CASSETTE_LOG", str(log))
    path = tmp_path / "c.json"
    cassette = Cassette(path)
    ask = {n: [Message(role="user", content=f"question {n}")] for n in (1, 2, 3)}
    for n in (1, 2, 2, 3):
        cassette.add(ask[n], "S", {"text": f"answer {n}"})
    cassette.save()
    log.unlink()  # forget the recording; now replay only some of it
    replay = Cassette(path)
    replay.lookup(ask[2], "S")
    replay.lookup(ask[3], "S")
    lines = read_log(log)
    assert [(line["n"], line["how"]) for line in lines] == [(0, "replayed"), (0, "replayed")]
    assert collect_garbage(path, lines, write=False) == (2, 2)
    assert collect_garbage(path, lines) == (2, 2)
    kept = Cassette(path).interactions
    assert [i["text"] for i in kept] == ["answer 2", "answer 3"]  # the second "2" was not used


LEDGER_WRITER = """
import sys
from pathlib import Path
from web_qa_agent.llm.ledger import Ledger

ledger = Ledger(Path(sys.argv[1]))
for _ in range(int(sys.argv[2])):
    ledger.record_request(sys.argv[3])
    ledger.record_tokens(sys.argv[3], 10, 1)
"""


def test_two_processes_writing_one_ledger_lose_no_counts(tmp_path):
    import subprocess
    import sys

    from web_qa_agent.llm.ledger import Ledger

    path = tmp_path / "ledger.json"
    script = tmp_path / "writer.py"
    script.write_text(LEDGER_WRITER)
    writers = [
        subprocess.Popen([sys.executable, str(script), str(path), "150", name])
        for name in ("flash-lite-3.5", "flash-lite-3.5", "gemma-4-31b")
    ]
    assert [w.wait(timeout=120) for w in writers] == [0, 0, 0]
    ledger = Ledger(path)
    assert ledger.requests("flash-lite-3.5") == 300  # two processes, one entry: nothing lost
    assert ledger.requests("gemma-4-31b") == 150
    assert ledger.snapshot()["entries"]["flash-lite-3.5"]["input_tokens"] == 3000
