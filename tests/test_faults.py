"""Fault specs, deterministic scheduling and LLM faults in replay. No browser, no live calls."""

import asyncio
import random

import pytest
from fakes import FakeClock
from pydantic import BaseModel

from web_qa_agent.faults import FaultInjector, load_spec
from web_qa_agent.llm.cassette import Cassette
from web_qa_agent.llm.client import LLMClient
from web_qa_agent.llm.config import load_config
from web_qa_agent.llm.ratelimit import RateLimiter
from web_qa_agent.llm.scope import current_scope
from web_qa_agent.llm.types import Message


class Answer(BaseModel):
    answer: str


def spec(tmp_path, body: str):
    path = tmp_path / "spec.toml"
    path.write_text(body)
    return load_spec(path)


def test_seeded_triggers_are_the_same_every_time(tmp_path):
    body = 'seed = 7\n[[fault]]\nkind = "worker_crash"\nflow = "*"\n'
    flows = ["S02-F1", "S05-F2", "S07-F3", "S02-F4"]
    picks = set()
    for _ in range(3):
        injector = FaultInjector(spec(tmp_path, body), lambda *a, **k: None)
        injector.bind(list(reversed(flows)))  # order of the plan does not matter
        fault = injector.spec.faults[0]
        picks.add((fault.flow, fault.step))
    assert len(picks) == 1
    flow, step = picks.pop()
    assert flow in flows and 2 <= step <= 4


def test_specs_are_checked(tmp_path):
    with pytest.raises(ValueError, match="unknown fault kind"):
        spec(tmp_path, '[[fault]]\nkind = "meteor"\n')
    with pytest.raises(ValueError, match="needs a role"):
        spec(tmp_path, '[[fault]]\nkind = "llm_timeout"\n')


def replay_client(tmp_path, cassette: Cassette, config):
    clock = FakeClock()
    return LLMClient(
        config,
        {"gemini": None},
        RateLimiter(clock),
        None,
        "replay",
        cassette,
        clock,
        random.Random(0),
    )


def recorded(tmp_path, n=3):
    cassette = Cassette(tmp_path / "c.json")
    asks = [[Message(role="user", content=f"q{i}")] for i in range(n)]
    for i, ask in enumerate(asks):
        cassette.add(ask, "Answer", {"text": f'{{"answer": "a{i}"}}', "entry": "x", "model": "m"})
    cassette.save()
    return Cassette(tmp_path / "c.json"), asks


@pytest.mark.parametrize(
    "kind, fallback",
    [
        ("llm_timeout", "timeout"),
        ("rate_limit_minute", "rate_limit"),
        ("rate_limit_day", "quota_exhausted"),
    ],
)
def test_llm_faults_in_replay_fall_back_and_answer_from_the_cassette(tmp_path, kind, fallback):
    events = []
    body = (
        f'[[fault]]\nkind = "{kind}"\nrole = "worker"\nflow = "S02-F1"\ncall = 2\nseconds = 0.01\n'
    )
    injector = FaultInjector(spec(tmp_path, body), lambda name, **k: events.append((name, k)))
    cassette, asks = recorded(tmp_path)
    client = replay_client(tmp_path, cassette, load_config())
    client.enable_faults(injector, "worker", tmp_path / "replay-ledger.json")

    async def run():
        token = current_scope.set("S02-F1")
        try:
            return [await client.complete(ask, Answer) for ask in asks]
        finally:
            current_scope.reset(token)

    answers = asyncio.run(run())
    assert [a.value.answer for a in answers] == ["a0", "a1", "a2"]  # results unchanged
    assert all(a.metrics.cache_hit for a in answers)  # nothing was sent anywhere
    second = answers[1].metrics
    assert second.entry == "flash-lite-3.1" and second.fallback_used  # the next entry answered
    assert any(e["event"] == "fallback" and fallback in e["detail"] for e in second.events)
    names = [name for name, _ in events]
    assert names == ["fault.injected", "fault.recovered"]
    if kind == "rate_limit_day":  # that entry is spent: the rest of the run skips it
        assert answers[2].metrics.entry == "flash-lite-3.1"
        assert client.ledger.remaining("flash-lite-3.5", 500) == 0
    # calls 1 and 3 (unless the entry is spent); the injected error itself is not counted
    assert client.ledger.requests("flash-lite-3.5") == (1 if kind == "rate_limit_day" else 2)


def test_a_crashed_attempts_cassette_lookups_are_undone(tmp_path):
    cassette, asks = recorded(tmp_path, 2)
    cassette.add(asks[0], "Answer", {"text": '{"answer": "again"}'})  # asked twice in a run

    def ask_all():
        return [cassette.lookup(ask, "Answer")["text"] for ask in (asks[0], asks[1], asks[0])]

    token = current_scope.set("S05-F1")
    try:
        first = ask_all()
        assert cassette.rewind("S05-F1") == 3
        assert ask_all() == first  # the retry gets the same entries, in the same order
    finally:
        current_scope.reset(token)


def test_chaos_flags_a_changed_result_and_accepts_a_declared_one(tmp_path):
    import json

    from web_qa_agent.faults.chaos import analyse, problems_of

    recorded = {"verdict": "pass", "source": "agent", "steps": 4, "reproduction": None}
    expected = {"flows": {"S02-F1": recorded, "S02-F2": recorded}}
    run = tmp_path / "run"
    run.mkdir()
    crash = {"flow": "S02-F1", "fault": "c", "kind": "worker_crash", "where": "S02-F1 step 2"}
    events = [
        {"event": "fault.injected", "t": 1.0, **crash},
        {
            "event": "flow.crashed",
            "t": 1.1,
            "flow": "S02-F1",
            "cause": "worker crash",
            "undone_lookups": 1,
        },
        {"event": "fault.injected", "t": 2.0, **crash},
        {
            "event": "flow.crashed",
            "t": 2.1,
            "flow": "S02-F1",
            "cause": "worker crash",
            "undone_lookups": 1,
        },
        {"event": "fault.unrecovered", "t": 2.1, **crash},
        {"event": "llm.call", "t": 3.0, "flow": "S02-F2", "role": "worker", "cache_hit": True},
    ]
    (run / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    infra = {**recorded, "verdict": "infra_error", "steps": 0}
    summary = {
        "mode": "explore",
        "bug_flags": "x",
        "seconds": 1.0,
        "results": {"S02-F1": infra, "S02-F2": recorded},
        "reproductions": {},
        "judgements": {},
    }
    (run / "suite.json").write_text(json.dumps(summary))
    expected["flows"] = {
        f: {**v, "baseline": None, "judge": None, "behaviour_changed": None}
        for f, v in expected["flows"].items()
    }
    clean = {"seconds": 1.0, "llm_calls": 1}
    body = '[[fault]]\nid = "c"\nkind = "worker_crash"\nflow = "S02-F1"\nstep = 2\ntimes = 2\n'
    undeclared = tmp_path / "undeclared.toml"
    undeclared.write_text(body)
    result = analyse(run, undeclared, expected, clean)
    row = result["rows"][0]
    assert (row["injected"], row["unrecovered"], row["retries"], row["replayed_again"]) == (
        2,
        1,
        1,
        2,
    )
    assert row["result"] == "CHANGED" and problems_of(result)
    declared = tmp_path / "declared.toml"
    declared.write_text(body + '[expect]\n"S02-F1" = "infra_error"\n')
    result = analyse(run, declared, expected, clean)
    assert result["rows"][0]["result"] == "changed as declared" and problems_of(result) == []


def test_a_page_fault_cut_short_by_a_crash_is_settled_by_the_retry(tmp_path):
    body = '[[fault]]\nid = "t"\nkind = "action_timeout"\nflow = "S02-F4"\nstep = 5\n'
    events = []
    injector = FaultInjector(spec(tmp_path, body), lambda name, **f: events.append((name, f)))
    injector.armed[("S02-F4", 5)] = injector.spec.faults[0]  # fired, then the browser died
    injector.crashed("S02-F4")
    assert injector.unresolved_page_faults("S02-F4") == []  # the retry does not report it
    injector.crash_outcome("S02-F4", True, attempts=2)
    assert events == [
        (
            "fault.recovered",
            {
                "fault": "t",
                "kind": "action_timeout",
                "where": "S02-F4 step 5",
                "how": "cut short by a crash; the retry ran without it",
                "attempts": 2,
            },
        )
    ]
