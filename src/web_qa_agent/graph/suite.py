"""Build and run the suite graph in one process, with a SQLite checkpoint per run."""

import asyncio
import contextlib
import json
import os
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from playwright.async_api import async_playwright

from web_qa_agent.graph.events import EventLog
from web_qa_agent.graph.nodes import build_nodes
from web_qa_agent.graph.report import write_reports
from web_qa_agent.graph.runtime import Runtime
from web_qa_agent.graph.state import SuiteState
from web_qa_agent.llm import LLMClient, build_client
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.settings import target_settings

RUNS = ROOT / "runs"
CASSETTES = ROOT / "tests" / "cassettes" / "suite"


def build_graph(runtime: Runtime) -> StateGraph:
    nodes = build_nodes(runtime)
    graph = StateGraph(SuiteState)
    for name in (
        "load_stories",
        "plan",
        "fast_path",
        "worker",
        "collect",
        "reproduce",
        "judge_gate",
        "judge",
        "suspect_gate",
        "reproduce_passes",
        "suspect_judge_gate",
        "judge_suspect",
    ):
        graph.add_node(name, nodes[name])

    async def report(state: SuiteState) -> dict:
        write_reports(state, runtime.run_dir)
        return {"finished": True}

    graph.add_node("report", report)
    graph.add_edge(START, "load_stories")
    graph.add_edge("load_stories", "plan")
    graph.add_edge("plan", "fast_path")
    graph.add_conditional_edges("fast_path", nodes["dispatch"], ["worker", "collect"])
    graph.add_edge("worker", "collect")
    graph.add_conditional_edges("collect", nodes["dispatch_repro"], ["reproduce", "judge_gate"])
    graph.add_edge("reproduce", "judge_gate")
    graph.add_conditional_edges("judge_gate", nodes["dispatch_judge"], ["judge", "suspect_gate"])
    graph.add_edge("judge", "suspect_gate")
    graph.add_conditional_edges(
        "suspect_gate", nodes["dispatch_passes"], ["reproduce_passes", "suspect_judge_gate"]
    )
    graph.add_edge("reproduce_passes", "suspect_judge_gate")
    graph.add_conditional_edges(
        "suspect_judge_gate", nodes["dispatch_suspect_judge"], ["judge_suspect", "report"]
    )
    graph.add_edge("judge_suspect", "report")
    graph.add_edge("report", END)
    return graph


def suite_cassettes(
    target: str, bug_flags: str, mode: str, directory: Path | None = None
) -> dict[str, Path]:
    if directory is not None:  # one folder per run (the eval campaign)
        return {role: Path(directory) / f"{role}.json" for role in ("worker", "planner", "judge")}
    label = (bug_flags or "none").upper().replace(",", "+")
    base = CASSETTES / target / f"{label}-{mode}"
    return {role: Path(f"{base}.{role}.json") for role in ("worker", "planner", "judge")}


async def run_suite(
    target_url: str,
    stories_dir: str,
    mode: str = "explore",
    workers: int = 3,
    bug_flags: str = "none",
    seed: str = "0",
    only: str = "",
    run_dir: Path | None = None,
    llm_factory=None,
    headed: bool = False,
    baseline_url: str | None = None,
    faults=None,
    cassette_dir: Path | None = None,
) -> tuple[dict, Path]:
    """Run (or resume, if run_dir holds a checkpoint) a suite. Returns suite.json and the folder.
    baseline_url: None takes the target's baseline from config/targets.toml; "" means none.
    faults: a FaultSpec (web_qa_agent.faults) to inject, or None (WEB_QA_FAULTS is read)."""
    from web_qa_agent.faults import FaultInjector, spec_from_env

    faults = faults or spec_from_env()
    resume = run_dir is not None and (run_dir / "checkpoints.sqlite").exists()
    if run_dir is None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        run_dir = RUNS / f"suite-{stamp}-{secrets.token_hex(2)}"
    run_dir.mkdir(parents=True, exist_ok=True)
    suite_id = run_dir.name
    target = Path(stories_dir).name
    if baseline_url is None:
        baseline_url = target_settings(target).get("baseline_url", "")
    events = EventLog(run_dir / "events.jsonl", suite_id)
    cassettes = suite_cassettes(target, bug_flags, mode, cassette_dir)
    # The browser process carries this switch (Chromium ignores it), so a browser_crash fault
    # can find this run's browser among the machine's processes and kill only that one.
    marker = f"--web-qa-run={suite_id}-{os.getpid()}"
    injector = FaultInjector(faults, events.emit, marker) if faults else None
    if injector:
        events.emit("faults.loaded", spec=faults.name, seed=faults.seed, faults=len(faults.faults))

    def make(role: str) -> LLMClient | None:
        client = (llm_factory or default_llm)(role, cassettes.get(role), resume)
        if client is not None:
            client.listeners.append(events.llm_listener(role))
            if injector:
                client.enable_faults(injector, role, run_dir / f"replay-ledger-{role}.json")
        return client

    started = time.monotonic()
    async with async_playwright() as playwright:

        async def launch():
            return await playwright.chromium.launch(headless=not headed, args=[marker])

        runtime = Runtime(
            run_dir,
            await launch(),
            make("worker"),
            make("planner"),
            make("judge"),
            asyncio.Semaphore(workers),
            events,
            injector,
            launch,
        )
        try:
            async with AsyncSqliteSaver.from_conn_string(
                str(run_dir / "checkpoints.sqlite")
            ) as saver:
                graph = build_graph(runtime).compile(checkpointer=saver)
                config = {"configurable": {"thread_id": suite_id}, "recursion_limit": 200}
                initial = (
                    None
                    if resume
                    else {
                        "suite_id": suite_id,
                        "run_dir": str(run_dir),
                        "target_url": target_url,
                        "baseline_url": baseline_url,
                        "target": target,
                        "stories_dir": stories_dir,
                        "mode": mode,
                        "workers": workers,
                        "bug_flags": bug_flags,
                        "seed": seed,
                        "only": only,
                        "results": {},
                        "reproductions": {},
                        "judgements": {},
                    }
                )
                events.emit(
                    "suite.start",
                    mode=mode,
                    workers=workers,
                    bug_flags=bug_flags,
                    resume=resume,
                    baseline=bool(baseline_url),
                )
                state = await graph.ainvoke(initial, config)
        finally:
            with contextlib.suppress(Exception):
                await runtime.browser.close()
    seconds = round(time.monotonic() - started, 1)
    summary = write_reports(state, run_dir, seconds)
    events.emit("suite.end", seconds=seconds, flows=summary["flows"])
    return summary, run_dir


def default_llm(role: str, cassette: Path | None, resume: bool) -> LLMClient | None:
    if cassette is None:
        return None
    from web_qa_agent.llm.config import load_config

    return build_client(
        cassette_path=cassette, fresh=not resume, config=load_config().for_role(role)
    )


def load_summary(run_dir: Path) -> dict:
    return json.loads((run_dir / "suite.json").read_text())
