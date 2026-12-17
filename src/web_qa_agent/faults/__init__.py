"""Deterministic fault injection: break things on purpose, the same way every time.

A spec (TOML, `--faults faults/<name>.toml` or WEB_QA_FAULTS) lists faults. Each has a trigger:
a flow and an agent step, or the Nth LLM call of a role (within a flow for workers and judges).
`flow = "*"` and `step = 0` are picked from the plan with the spec's seed, so the same spec and
plan give the same faults, in replay too. Every fault is logged as fault.injected and then
fault.recovered or fault.unrecovered.

Kinds, what they simulate and how they are injected:
- worker_crash: the asyncio task running a flow is cancelled at a step (a worker that dies).
  `times = 2` crashes the retry too.
- browser_crash: the Chromium browser process gets SIGKILL from the OS at a step.
- action_timeout: the next page navigation's response is held past the action timeout, so the
  action hangs and Playwright times out.
- llm_timeout: the provider wrapper makes one call wait past an (injected, short) deadline and
  fail with the provider's timeout error.
- rate_limit_minute / rate_limit_day: the provider wrapper answers one call with a per-minute
  429 (with retry-after) or a per-day 429 for one chain entry.
- stale_response: the next page load is answered with the document from before the action.
- detached_element: the action's target element is removed from the page just before it.
"""

import asyncio
import contextlib
import os
import random
import signal
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import Error as PlaywrightError

from web_qa_agent.llm.errors import ProviderError
from web_qa_agent.llm.scope import current_scope
from web_qa_agent.llm.types import RawReply

KINDS = (
    "worker_crash",
    "browser_crash",
    "action_timeout",
    "llm_timeout",
    "rate_limit_minute",
    "rate_limit_day",
    "stale_response",
    "detached_element",
)
STEP_KINDS = ("worker_crash", "browser_crash")  # fire at the start of a step
ACTION_KINDS = ("action_timeout", "stale_response", "detached_element")  # fire before an action
LLM_KINDS = ("llm_timeout", "rate_limit_minute", "rate_limit_day")


class WorkerCrash(Exception):
    """Never raised: a worker crash is a real cancellation of the flow's task."""


@dataclass
class Fault:
    id: str
    kind: str
    flow: str | None = None  # flow id; "*" = picked from the plan with the seed
    step: int = 0  # agent step; 0 = picked with the seed (2 to 4)
    role: str | None = None  # LLM faults: worker, planner or judge
    call: int = 1  # LLM faults: the Nth call of that role (in that flow, unless planner)
    times: int = 1  # worker_crash: how many attempts of the flow crash
    entry: str | None = None  # rate_limit_day: the entry that is spent (default: the first)
    seconds: float = 3.0  # llm_timeout deadline; action_timeout extra hold; 429 retry-after
    fired: int = field(default=0, compare=False)

    def where(self) -> str:
        if self.kind in LLM_KINDS:
            scope = f" in {self.flow}" if self.flow else ""
            return f"{self.role} LLM call {self.call}{scope}"
        return f"{self.flow} step {self.step}"


@dataclass
class FaultSpec:
    name: str
    seed: int
    faults: list[Fault]


def load_spec(path: Path) -> FaultSpec:
    with open(path, "rb") as handle:
        raw = tomllib.load(handle)
    faults = []
    for n, item in enumerate(raw.get("fault", []), 1):
        fault = Fault(id=item.pop("id", f"F{n}"), **item)
        if fault.kind not in KINDS:
            raise ValueError(f"{path}: unknown fault kind {fault.kind}")
        if fault.kind in LLM_KINDS and fault.role is None:
            raise ValueError(f"{path}: {fault.id} needs a role")
        faults.append(fault)
    return FaultSpec(Path(path).stem, int(raw.get("seed", 0)), faults)


def spec_from_env() -> FaultSpec | None:
    path = os.environ.get("WEB_QA_FAULTS")
    return load_spec(Path(path)) if path else None


class FaultInjector:
    """Holds the schedule and fires faults when the code reaches their trigger."""

    def __init__(self, spec: FaultSpec, emit, browser_marker: str = ""):
        self.spec, self.emit, self.marker = spec, emit, browser_marker
        self.bound = False
        self.calls: dict[tuple[str, str | None], int] = {}  # (role, flow) -> calls so far
        self.armed: dict[tuple[str, int], Fault] = {}  # (flow, step) -> fault awaiting recovery
        self.reported: set[tuple[str, int]] = set()
        self.cut_short: dict[str, list[Fault]] = {}  # flow -> page faults a crash interrupted

    # Schedule ----------------------------------------------------------------------------------

    def bind(self, flow_ids: list[str]) -> None:
        """Resolve seeded triggers against the plan (once)."""
        if self.bound:
            return
        self.bound = True
        ordered = sorted(flow_ids)
        for fault in self.spec.faults:
            rng = random.Random(f"{self.spec.seed}:{fault.id}")
            if fault.flow == "*" and ordered:
                fault.flow = rng.choice(ordered)
            if fault.step == 0 and fault.kind not in LLM_KINDS:
                fault.step = rng.randint(2, 4)

    def _due(self, kinds, flow: str | None, step: int, attempt: int = 1) -> Fault | None:
        for fault in self.spec.faults:
            if fault.kind not in kinds or fault.flow != flow or fault.step != step:
                continue
            limit = fault.times if fault.kind == "worker_crash" else 1
            if fault.fired < limit and attempt == fault.fired + 1:
                return fault
        return None

    def _fire(self, fault: Fault, **detail) -> None:
        fault.fired += 1
        self.emit(
            "fault.injected",
            fault=fault.id,
            kind=fault.kind,
            where=fault.where(),
            attempt=fault.fired,
            **detail,
        )

    def crash_outcome(self, flow: str, recovered: bool, **detail) -> None:
        """The node retried a crashed flow: report the crash faults fired in it, and the page
        faults the crash cut short (the retry ran without them)."""
        for fault in self.cut_short.pop(flow, []):
            how = "cut short by a crash; the retry ran without it"
            self.resolved(fault, recovered, how=how, **detail)
        for fault in self.spec.faults:
            if fault.kind in STEP_KINDS and fault.flow == flow and fault.fired:
                key = (fault.id, fault.fired)
                if key not in self.reported:
                    self.reported.add(key)
                    self.resolved(fault, recovered, **detail)

    def crashed(self, flow: str) -> None:
        """A flow attempt crashed: its armed page faults wait for the retry's outcome."""
        self.cut_short.setdefault(flow, []).extend(self.unresolved_page_faults(flow))

    def resolved(self, fault: Fault, recovered: bool, **detail) -> None:
        self.emit(
            "fault.recovered" if recovered else "fault.unrecovered",
            fault=fault.id,
            kind=fault.kind,
            where=fault.where(),
            **detail,
        )

    # Worker hooks ------------------------------------------------------------------------------

    async def at_step(self, flow: str, step: int, attempt: int) -> None:
        """Start of an agent step: worker and browser crashes."""
        fault = self._due(STEP_KINDS, flow, step, attempt)
        if fault is None:
            return
        if fault.kind == "worker_crash":
            self._fire(fault, how="asyncio task cancelled")
            asyncio.current_task().cancel()
            await asyncio.sleep(0)  # the cancellation lands here
        else:
            pids = kill_browser(self.marker)
            self._fire(fault, how="SIGKILL to the Chromium browser process", pids=pids)
            await asyncio.sleep(0.5)  # let the browser connection notice

    async def before_action(self, flow: str, step: int, page, action, timeout_s: float) -> None:
        """Just before the agent's action runs: page faults."""
        fault = self._due(ACTION_KINDS, flow, step)
        if fault is None:
            return
        if fault.kind == "action_timeout":
            await hold_next_navigation(page, timeout_s + fault.seconds)
            self._fire(fault, how="next navigation response held past the action timeout")
        elif fault.kind == "stale_response":
            await serve_stale_document(page)
            self._fire(fault, how="next page load answered with the document from before")
        elif fault.kind == "detached_element":
            removed = await detach_target(page, action)
            self._fire(fault, how="target element removed from the page", removed=removed)
        self.armed[(flow, step)] = fault

    def recovery(self, flow: str, step: int, recovered: bool, **detail) -> None:
        """The worker reports how it handled a page problem at this step (the latest fault
        armed in this flow at or before it: a held navigation may land a step later)."""
        keys = sorted(k for k in self.armed if k[0] == flow and k[1] <= step)
        if keys:
            self.resolved(self.armed.pop(keys[-1]), recovered, step=step, **detail)

    def unresolved_page_faults(self, flow: str) -> list[Fault]:
        """Page faults armed in this flow that no recovery reported (the fault had no effect,
        or the flow ended first)."""
        keys = [key for key in self.armed if key[0] == flow]
        return [self.armed.pop(key) for key in keys]

    # LLM hooks ---------------------------------------------------------------------------------

    def next_call(self, role: str) -> tuple[Fault | None, int]:
        """Count one logical LLM call; the fault due on it, if any."""
        flow = None if role == "planner" else current_scope.get()
        number = self.calls.get((role, flow), 0) + 1
        self.calls[(role, flow)] = number
        for fault in self.spec.faults:
            if (
                fault.kind in LLM_KINDS
                and fault.role == role
                and fault.call == number
                and (role == "planner" or fault.flow == flow)
                and fault.fired == 0
            ):
                return fault, number
        return None, number


def injected(kind: str, message: str, retry_after: float | None = None) -> ProviderError:
    error = ProviderError(kind, message, retry_after)
    error.injected = True  # never reached a provider: the ledger does not count it
    return error


class FaultyProvider:
    """Wraps a provider; raises the injected error on the first request of a faulted call."""

    def __init__(self, inner, injector: FaultInjector):
        self.inner, self.injector = inner, injector
        self.pending: Fault | None = None  # set by the client for the current call

    def available(self) -> bool:
        return self.inner.available()

    async def generate(self, entry, messages, schema) -> RawReply:
        fault = self.pending
        if fault is not None and fault.fired == 0:
            if fault.kind == "rate_limit_day" and entry.name != (fault.entry or entry.name):
                return await self.inner.generate(entry, messages, schema)
            self.pending = None
            if fault.kind == "llm_timeout":
                self.injector._fire(fault, entry=entry.name, how="call held past its deadline")
                await asyncio.sleep(fault.seconds)
                raise injected("timeout", f"no reply in {fault.seconds}s (injected)")
            if fault.kind == "rate_limit_minute":
                self.injector._fire(fault, entry=entry.name, how="429 per-minute quota")
                raise injected(
                    "rate_limit",
                    "429 RESOURCE_EXHAUSTED per-minute quota (injected)",
                    fault.seconds,
                )
            self.injector._fire(fault, entry=entry.name, how="429 per-day quota")
            raise injected("quota_exhausted", "429 RESOURCE_EXHAUSTED PerDay (injected)")
        return await self.inner.generate(entry, messages, schema)


class ReplayProvider:
    """Serves the cassette as if it were a provider, so replays go through the fallback chain
    (and its recovery) when LLM faults are injected. Never touches the network."""

    def __init__(self, cassette):
        self.cassette = cassette

    def available(self) -> bool:
        return True

    async def generate(self, entry, messages, schema) -> RawReply:
        recorded = self.cassette.lookup(messages, schema.__name__)
        usage = recorded.get("usage", {})
        return RawReply(
            recorded["text"], usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        )


# Page faults -----------------------------------------------------------------------------------


async def hold_next_navigation(page, seconds: float) -> None:
    """Hold the next main-frame navigation request for `seconds`, then let it go."""
    hold = {"armed": True}

    async def handler(route) -> None:
        request = route.request
        if hold["armed"] and request.is_navigation_request() and request.frame.parent_frame is None:
            hold["armed"] = False
            with contextlib.suppress(PlaywrightError):  # wakes early if the page closes
                await page.wait_for_event("close", timeout=seconds * 1000)
            with contextlib.suppress(PlaywrightError):  # the page may have moved on meanwhile
                await page.unroute("**/*", handler)
                await route.fallback()
            return
        await route.fallback()

    await page.route("**/*", handler)


async def serve_stale_document(page) -> None:
    """Answer the next GET page load with the current document's HTML (a stale copy)."""
    stale = await page.content()
    state = {"armed": True}

    async def handler(route) -> None:
        request = route.request
        if (
            state["armed"]
            and request.method == "GET"
            and request.is_navigation_request()
            and request.frame.parent_frame is None
        ):
            state["armed"] = False
            await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=stale)
            await page.unroute("**/*", handler)
            return
        await route.fallback()

    await page.route("**/*", handler)


async def detach_target(page, action) -> int:
    """Remove the element the action aims at (by role and name, as the executor finds it)."""
    target = getattr(action, "target", None)
    if target is None:
        return 0
    scope = page
    within = getattr(action, "within", None)
    if within is not None:
        scope = (
            page.get_by_role(within.role, name=within.name)
            if within.name
            else page.get_by_role(within.role)
        )
        if within.has_text:
            scope = scope.filter(has_text=within.has_text)
    if target.name:
        locator = scope.get_by_role(target.role, name=target.name, exact=target.exact)
    else:
        locator = scope.get_by_role(target.role)
    count = await locator.count()
    if count:
        await locator.first.evaluate("element => element.remove()")
    return min(count, 1)


def kill_browser(marker: str) -> list[int]:
    """SIGKILL the Chromium browser process started with `marker` among its arguments."""
    listing = subprocess.run(
        ["ps", "-axo", "pid=,command="], capture_output=True, text=True, check=True
    ).stdout
    pids = []
    for line in listing.splitlines():
        pid, _, command = line.strip().partition(" ")
        if marker and marker in command and "--type=" not in command:
            os.kill(int(pid), signal.SIGKILL)
            pids.append(int(pid))
    return pids
