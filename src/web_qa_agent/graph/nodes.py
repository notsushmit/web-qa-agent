"""Graph nodes. Each one is safe to run twice: finished work is read back from the run folder
instead of being redone, and per-flow state is merged by flow id."""

import asyncio
import json
import shutil
import time
from pathlib import Path

from langgraph.types import Send
from playwright.async_api import Error as PlaywrightError

from web_qa_agent import recipes
from web_qa_agent.files import read_finished, write_json
from web_qa_agent.graph.events import current_flow
from web_qa_agent.graph.fast import compiled_test, run_compiled_test
from web_qa_agent.graph.planner import plan_story
from web_qa_agent.graph.runtime import Runtime
from web_qa_agent.graph.state import FlowOutcome, StoryRef, SuiteState, WorkerInput
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.runner import VIEWPORT, run_in_browser, write_verdict
from web_qa_agent.worker.story import Flow, Story, load_story
from web_qa_agent.worker.testdata import make_test_data

PASSING = ("pass", "healed-pass")
# Outcomes where the agent never tested the app: never judged, never counted as bugs.
NOT_JUDGED = ("setup_failed", "infra_error")


def suspect_reasons(outcome: dict, judgement: dict | None) -> list[str]:
    """Why an agent pass is not trusted as a pass: the tester noted a bug, or the judge found a
    criterion its checks do not test. Such a flow's verdict becomes `suspect`."""
    if outcome["source"] != "agent" or outcome["verdict"] not in ("pass", "suspect"):
        return []
    reasons = []
    if outcome.get("claimed_bug"):
        reasons.append(f"the tester noted a bug: {outcome['claimed_bug']}")
    if (judgement or {}).get("label") == "unsupported_pass":
        unsupported = judgement.get("unsupported_criteria") or []
        reasons.append(
            "the judge found criteria its checks do not test: "
            + (", ".join(map(str, unsupported)) or "-")
        )
    return reasons


def flow_of(state: SuiteState, outcome: dict) -> dict:
    flows = state["plans"][outcome["story_id"]]["flows"]
    return next(f for f in flows if f["id"] == outcome["flow_id"])


ATTEMPTS = 2  # a crashed flow is retried once; a second crash is an infra_error


def move_to_attempts(out: Path) -> str | None:
    """Move what an unfinished attempt left in a flow folder to attempts/<n>/."""
    if not out.exists():
        return None
    items = [item for item in out.iterdir() if item.name != "attempts"]
    if not items:
        return None
    root = out / "attempts"
    number = 1 + (sum(1 for _ in root.iterdir()) if root.exists() else 0)
    target = root / str(number)
    target.mkdir(parents=True)
    for item in items:
        shutil.move(item, target / item.name)
    return target.relative_to(out).as_posix()


async def run_attempts(
    runtime: Runtime, story, suite: dict, out: Path, data, flow: Flow, earlier: bool = False
):
    """Run a flow; a crash (its task cancelled, or the browser process gone) moves the partial
    artifacts aside, undoes the attempt's cassette lookups and retries once in a fresh context.
    Returns (result or None after two crashes, crashes)."""
    events, crashes = runtime.events, []
    for attempt in range(1, ATTEMPTS + 1):
        browser = runtime.browser
        task = asyncio.create_task(
            run_in_browser(
                browser,
                story,
                suite["target_url"],
                runtime.worker_llm,
                out,
                data,
                flow,
                runtime.faults,
                events.emit,
                attempt,
                earlier or attempt > 1,
            )
        )
        try:
            result = await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise  # the suite itself is being stopped
            cause = "worker crash: the flow's task was cancelled"
        except Exception as error:  # noqa: BLE001 - anything, if the browser is gone
            if browser.is_connected():
                raise
            cause = f"browser crash: {type(error).__name__}"
            await runtime.replace_browser(browser)
        else:
            if await browser_alive(browser):
                if crashes and runtime.faults:  # also resolves faults the crash cut short
                    runtime.faults.crash_outcome(flow.id, True, attempts=attempt)
                return result, crashes
            # The flow ended while the browser was dying (a page can still answer some calls
            # after the browser process is gone): its result cannot be trusted.
            cause = "browser crash: the browser died before the flow's result was accepted"
            await runtime.replace_browser(browser)
        if runtime.faults:
            runtime.faults.crashed(flow.id)
        cassette = runtime.worker_llm.cassette
        undone = cassette.rewind(flow.id) if cassette is not None else 0
        moved = move_to_attempts(out)
        crashes.append({"attempt": attempt, "cause": cause, "moved_to": moved})
        events.emit(
            "flow.crashed", attempt=attempt, cause=cause, moved_to=moved, undone_lookups=undone
        )
    if runtime.faults:
        runtime.faults.crash_outcome(flow.id, False, attempts=ATTEMPTS, outcome="infra_error")
    return None, crashes


async def browser_alive(browser) -> bool:
    """A cheap liveness probe: the browser can still open and close a context."""
    if not browser.is_connected():
        return False
    try:
        context = await asyncio.wait_for(browser.new_context(), 10)
        await context.close()
    except (PlaywrightError, TimeoutError):
        return False
    return True


def recipe_setup(runtime: Runtime, target: str, calls: list):
    """The reproduction's set-up hook: run the flow's recipes in a fresh context of the shared
    browser and hand the state they leave (cookies, local and session storage) to the script."""

    async def setup(url: str, data, out: Path) -> dict:
        context = await runtime.browser.new_context(viewport=VIEWPORT, locale="en-GB")
        try:
            page = await context.new_page()
            result = await recipes.run_recipes(page, target, url, data, calls, out)
            if not result.ok:
                failure = result.failure
                return {
                    "ok": False,
                    "error": f"{failure['recipe']} failed at '{failure['step']}': "
                    f"{failure['message']}"[:300],
                }
            state = out / "storage.json"
            await context.storage_state(path=state)
            entries = await page.evaluate("JSON.stringify(Object.entries(sessionStorage))")
            origin = await page.evaluate("location.origin")
            script = ""
            if entries != "[]":
                script = (
                    f"if (location.origin === {json.dumps(origin)}) "
                    f"for (const [k, v] of {entries}) sessionStorage.setItem(k, v);"
                )
            return {
                "ok": True,
                "state": state,
                "session_script": script,
                "start_path": result.start_path,
            }
        finally:
            await context.close()

    return setup


def timed(runtime: Runtime, name: str):
    """Decorator: node.start / node.end events around a node."""

    def wrap(function):
        async def node(state, *args):
            runtime.events.emit("node.start", node=name)
            started = time.monotonic()
            try:
                return await function(state, *args)
            finally:
                runtime.events.emit(
                    "node.end", node=name, seconds=round(time.monotonic() - started, 3)
                )

        return node

    return wrap


def story_of(ref: dict) -> Story:
    return load_story(ROOT / ref["path"])


def fast_outcomes(story_id: str, flows: list[dict], result: dict) -> dict[str, dict]:
    """What a passing compiled test proves, flow by flow. A flow counts as `pass (compiled)` only
    if the test asserts every one of its criteria; any other flow of the story is
    `not checked (fast mode)`. A failing test proves nothing here: its flows go to agents."""
    if result["status"] not in PASSING:
        return {}
    asserted = set(result["asserted"])
    outcomes = {}
    for flow in flows:
        covered = set(flow["criteria"]) <= asserted
        missing = sorted(set(flow["criteria"]) - asserted)
        outcomes[flow["id"]] = FlowOutcome(
            flow_id=flow["id"],
            story_id=story_id,
            criteria=flow["criteria"],
            verdict="pass" if covered else "not_checked",
            source="compiled" if covered else "fast",
            reason=f"compiled test {result['status']}"
            if covered
            else f"compiled test passed but does not assert criteria {missing}",
            seconds=result["seconds"],
            detail={
                "test": result["test"],
                "heals": len(result["heals"]),
                "asserted": result["asserted"],
            },
        ).model_dump()
    return outcomes


def build_nodes(runtime: Runtime) -> dict:
    events = runtime.events

    @timed(runtime, "load_stories")
    async def load_stories(state: SuiteState) -> dict:
        folder = ROOT / state["stories_dir"]
        only = set(filter(None, state.get("only", "").split(",")))
        stories = {}
        for path in sorted(folder.glob("*.yaml")):
            story = load_story(path)
            if only and story.id not in only:
                continue
            stories[story.id] = StoryRef(
                id=story.id,
                path=path.relative_to(ROOT).as_posix(),
                title=story.title,
                criteria=story.acceptance_criteria,
                target=story.target,
            ).model_dump()
        return {"stories": stories}

    @timed(runtime, "plan")
    async def plan(state: SuiteState) -> dict:
        plans = {}
        for story_id, ref in state["stories"].items():
            plans[story_id] = await plan_story(story_of(ref), runtime.planner_llm, events.emit)
        return {"plans": plans}

    @timed(runtime, "fast_path")
    async def fast_path(state: SuiteState) -> dict:
        if state["mode"] == "explore":
            return {"compiled": {}}

        async def one(story_id: str, ref: dict):
            test = compiled_test(ref["target"], story_id)
            if test is None:
                return story_id, None
            out = runtime.run_dir / "compiled" / story_id
            previous = read_finished(out / "result.json", ("status", "asserted"))
            if previous is not None:  # already ran before a resume
                return story_id, previous
            async with runtime.workers:
                result = await run_compiled_test(test, state["target_url"], out)
            events.emit(
                "compiled.result",
                story=story_id,
                status=result["status"],
                seconds=result["seconds"],
                heals=len(result["heals"]),
            )
            for heal in result["heals"]:
                events.emit(
                    "heal",
                    story=story_id,
                    step=heal["step"],
                    outcome=heal["outcome"],
                    tier=heal.get("tier"),
                )
            return story_id, result

        done = await asyncio.gather(*(one(s, r) for s, r in state["stories"].items()))
        compiled = {story_id: result for story_id, result in done if result is not None}
        results = {}
        for story_id, result in compiled.items():
            results |= fast_outcomes(story_id, state["plans"][story_id]["flows"], result)
        return {"compiled": compiled, "results": results}

    def dispatch(state: SuiteState):
        if runtime.faults is not None:  # seeded triggers are picked from the plan
            runtime.faults.bind([f["id"] for p in state["plans"].values() for f in p["flows"]])
        sends = []
        for story_id, plan_file in state["plans"].items():
            compiled = state.get("compiled", {}).get(story_id)
            passed = compiled is not None and compiled["status"] in PASSING
            asserted = set(compiled["asserted"]) if compiled else set()
            for flow in plan_file["flows"]:
                existing = state.get("results", {}).get(flow["id"])
                if existing and existing["source"] == "agent":
                    continue  # already ran (resume)
                mode = state["mode"]
                if mode == "fast" and passed:
                    continue
                if mode == "both" and passed and set(flow["criteria"]) <= asserted:
                    continue
                sends.append(
                    Send(
                        "worker",
                        {
                            "flow": flow,
                            "story": state["stories"][story_id],
                            "suite": {k: state[k] for k in ("target_url", "bug_flags", "seed")},
                        },
                    )
                )
                events.emit("flow.dispatch", flow=flow["id"], story=story_id)
        return sends or "collect"

    async def worker(payload: WorkerInput) -> dict:
        flow, ref, suite = Flow(**payload["flow"]), payload["story"], payload["suite"]
        token = current_flow.set(flow.id)
        try:
            out = runtime.run_dir / "flows" / flow.id
            saved = out / "outcome.json"
            previous = read_finished(saved, ("flow_id", "verdict", "source"))
            if previous is not None:  # finished before a resume: do not run (or pay) again
                return {"results": {flow.id: previous}}
            async with runtime.workers:
                events.emit("node.start", node="worker")
                started = time.monotonic()
                story = story_of(ref)
                data = make_test_data(flow.id, suite["seed"])
                moved = move_to_attempts(out)  # left by a run that was killed
                if moved:
                    events.emit("flow.moved", to=moved, why="unfinished attempt from before")
                result, crashes = await run_attempts(
                    runtime, story, suite, out, data, flow, earlier=bool(moved)
                )
                if result is not None:
                    write_verdict(
                        out,
                        story,
                        result,
                        suite["target_url"],
                        suite["bug_flags"],
                        suite["seed"],
                        runtime.worker_llm.mode,
                        data,
                        flow,
                    )
                seconds = round(time.monotonic() - started, 2)
                events.emit("node.end", node="worker", seconds=seconds)
            if result is None:
                outcome = FlowOutcome(
                    flow_id=flow.id,
                    story_id=flow.story_id,
                    criteria=flow.criteria,
                    verdict="infra_error",
                    source="agent",
                    reason=f"crashed twice: {'; '.join(c['cause'] for c in crashes)}",
                    run_dir=out.relative_to(runtime.run_dir).as_posix(),
                    seconds=seconds,
                    detail={"crashes": crashes},
                ).model_dump()
                write_json(saved, outcome)
                events.emit("flow.end", verdict="infra_error", steps=0, seconds=seconds)
                return {"results": {flow.id: outcome}}
            outcome = FlowOutcome(
                flow_id=flow.id,
                story_id=flow.story_id,
                criteria=flow.criteria,
                verdict=result.verdict,
                source="agent",
                reason=result.reason,
                evidence=result.evidence,
                criteria_checks={str(k): v for k, v in result.criteria.items()},
                steps=len(result.steps),
                claimed_bug=result.claimed_bug,
                llm=result.llm,
                run_dir=out.relative_to(runtime.run_dir).as_posix(),
                cassette_miss=result.cassette_miss,
                seconds=seconds,
                detail={"crashes": crashes} if crashes else {},
            ).model_dump()
            write_json(saved, outcome)
            events.emit(
                "flow.end", verdict=result.verdict, steps=len(result.steps), seconds=seconds
            )
            return {"results": {flow.id: outcome}}
        finally:
            current_flow.reset(token)

    @timed(runtime, "collect")
    async def collect(state: SuiteState) -> dict:
        return {}

    def dispatch_repro(state: SuiteState):
        """Every failed agent flow gets a deterministic reproduction before judging."""
        sends = []
        for flow_id, outcome in sorted(state.get("results", {}).items()):
            if outcome["source"] != "agent" or outcome["verdict"] != "fail":
                continue
            if flow_id in state.get("reproductions", {}):
                continue
            sends.append(Send("reproduce", repro_payload(state, flow_id, outcome)))
        return sends or "judge_gate"

    def repro_payload(state: SuiteState, flow_id: str, outcome: dict) -> dict:
        return {
            "flow_id": flow_id,
            # A pass is replayed once (locator fingerprints, then the baseline run); failures
            # and suspects three times.
            "runs": 1 if outcome["verdict"] == "pass" else 3,
            "run_dir": outcome["run_dir"],
            "target_url": state["target_url"],
            "baseline_url": state.get("baseline_url") or None,
            "target": state["target"],
            "preconditions": flow_of(state, outcome)["preconditions"],
        }

    async def reproduce_node(payload: dict) -> dict:
        from web_qa_agent.graph.reproduce import reproduce

        token = current_flow.set(payload["flow_id"])
        try:
            async with runtime.workers:
                started = time.monotonic()
                calls, _free = recipes.split(payload["target"], payload["preconditions"])
                saved = runtime.run_dir / payload["run_dir"] / "repro" / "reproduction.json"
                read_back = "baseline" in (read_finished(saved, ("result",)) or {})
                result = await reproduce(
                    runtime.run_dir / payload["run_dir"],
                    payload["target_url"],
                    runs=payload.get("runs", 3),
                    baseline_url=payload.get("baseline_url"),
                    setup=recipe_setup(runtime, payload["target"], calls) if calls else None,
                )
            events.emit(
                "reproduce.result",
                result=result["result"],
                matches=result.get("matches"),
                baseline=result["baseline"]["result"],
                seconds=round(time.monotonic() - started, 2),
                read_back=read_back,
            )
            return {"reproductions": {payload["flow_id"]: result}}
        finally:
            current_flow.reset(token)

    @timed(runtime, "judge_gate")
    async def judge_gate(state: SuiteState) -> dict:
        return {}

    def dispatch_judge(state: SuiteState):
        """Every agent outcome is judged: failures are labelled, passes audited."""
        if runtime.judge_llm is None:
            return "suspect_gate"
        sends = []
        for flow_id, outcome in sorted(state.get("results", {}).items()):
            if outcome["source"] != "agent" or flow_id in state.get("judgements", {}):
                continue
            if outcome["verdict"] in NOT_JUDGED:
                continue
            flow = flow_of(state, outcome)
            sends.append(
                Send(
                    "judge",
                    {
                        "flow": flow,
                        "story": state["stories"][outcome["story_id"]],
                        "outcome": outcome,
                        "reproduction": state.get("reproductions", {}).get(flow_id),
                    },
                )
            )
        return sends or "suspect_gate"

    async def judge_node(payload: dict) -> dict:
        from web_qa_agent.graph.judge import judge
        from web_qa_agent.llm import CassetteMiss, LLMAgentError

        flow, outcome = Flow(**payload["flow"]), payload["outcome"]
        stage = payload.get("stage", "first")
        token = current_flow.set(flow.id)
        try:
            flow_dir = runtime.run_dir / outcome["run_dir"]
            saved = flow_dir / (
                "judgement-suspect.json" if stage == "suspect" else "judgement.json"
            )
            previous = read_finished(saved, ("label", "judge_label"))
            if previous is None:
                try:
                    previous = await judge(
                        runtime.judge_llm,
                        story_of(payload["story"]),
                        flow,
                        flow_dir,
                        outcome,
                        payload["reproduction"],
                        stage,
                    )
                except (LLMAgentError, CassetteMiss) as error:
                    previous = {
                        "stage": stage,
                        "label": "not_judged",
                        "judge_label": None,
                        "reason": str(error)[:300],
                        "overrides": [],
                    }
                if stage == "suspect":  # keep the pass audit that made the flow a suspect
                    previous["audit"] = payload.get("audit")
                write_json(saved, previous)
                events.emit(
                    "judge.decision",
                    label=previous["label"],
                    judge_label=previous["judge_label"],
                    model=previous.get("model"),
                    stage=stage,
                )
                for problem in previous.get("overrides", []):
                    events.emit(
                        "judge.override", judge_label=previous["judge_label"], problem=problem
                    )
            return {"judgements": {flow.id: previous}}
        finally:
            current_flow.reset(token)

    @timed(runtime, "suspect_gate")
    async def suspect_gate(state: SuiteState) -> dict:
        """After judging: a pass with a tester's bug note or an unsupported_pass label becomes
        `suspect`; it is replayed, run on the baseline and judged again with failure labels."""
        changed = {}
        for flow_id, outcome in sorted(state.get("results", {}).items()):
            reasons = suspect_reasons(outcome, state.get("judgements", {}).get(flow_id))
            if reasons and outcome["verdict"] != "suspect":
                changed[flow_id] = {**outcome, "verdict": "suspect", "suspect": reasons}
                token = current_flow.set(flow_id)
                events.emit("flow.suspect", reasons=reasons)
                current_flow.reset(token)
        return {"results": changed} if changed else {}

    def dispatch_passes(state: SuiteState):
        """Every agent pass and suspect is replayed with a baseline run too, so behaviour_changed
        covers every flow; suspects get the same three replays as a failure."""
        sends = [
            Send("reproduce_passes", repro_payload(state, flow_id, outcome))
            for flow_id, outcome in sorted(state.get("results", {}).items())
            if outcome["source"] == "agent"
            and outcome["verdict"] in ("pass", "suspect")
            and flow_id not in state.get("reproductions", {})
        ]
        return sends or "suspect_judge_gate"

    @timed(runtime, "suspect_judge_gate")
    async def suspect_judge_gate(state: SuiteState) -> dict:
        return {}

    def dispatch_suspect_judge(state: SuiteState):
        """Each suspect is judged again with the failure labels, now with its replay and
        baseline result as evidence."""
        if runtime.judge_llm is None:
            return "report"
        sends = []
        for flow_id, outcome in sorted(state.get("results", {}).items()):
            first = state.get("judgements", {}).get(flow_id) or {}
            if outcome["verdict"] != "suspect" or first.get("stage") == "suspect":
                continue
            sends.append(
                Send(
                    "judge_suspect",
                    {
                        "flow": flow_of(state, outcome),
                        "story": state["stories"][outcome["story_id"]],
                        "outcome": outcome,
                        "reproduction": state.get("reproductions", {}).get(flow_id),
                        "stage": "suspect",
                        "audit": first or None,
                    },
                )
            )
        return sends or "report"

    return {
        "suspect_gate": suspect_gate,
        "dispatch_passes": dispatch_passes,
        "reproduce_passes": reproduce_node,
        "suspect_judge_gate": suspect_judge_gate,
        "dispatch_suspect_judge": dispatch_suspect_judge,
        "judge_suspect": judge_node,
        "load_stories": load_stories,
        "plan": plan,
        "fast_path": fast_path,
        "dispatch": dispatch,
        "worker": worker,
        "collect": collect,
        "dispatch_repro": dispatch_repro,
        "reproduce": reproduce_node,
        "judge_gate": judge_gate,
        "dispatch_judge": dispatch_judge,
        "judge": judge_node,
    }


def flow_rows(state: SuiteState) -> list[dict]:
    rows = []
    for story_id, plan_file in state["plans"].items():
        for flow in plan_file["flows"]:
            outcome = state.get("results", {}).get(flow["id"])
            rows.append({"flow": flow, "story": story_id, "outcome": outcome})
    return rows


def read_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default
