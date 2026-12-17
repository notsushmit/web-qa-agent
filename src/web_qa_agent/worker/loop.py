"""The worker loop: observe, ask the model for one action, run it, repeat.

The verdict is decided here from evidence, never by the model:
- pass: the model called done and every criterion has a passing check tagged with it
- fail: a check failed, or the app showed an error after an agent action: any 5xx, a 404 on a
  navigation the agent did not type itself, or an uncaught page error that a clean first load
  of the same page does not also produce
- agent_error: out of steps, stuck on locators, invalid model output, or no model available
- setup_failed: a precondition recipe failed before the agent started (never judged)
"""

import contextlib
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from playwright.async_api import Error, Page

from web_qa_agent.browser.actions import EXPECTATIONS, Action
from web_qa_agent.browser.executor import Executor, origin
from web_qa_agent.browser.observe import Observation, Observer, error_signature, page_key
from web_qa_agent.browser.snapshot import trim_snapshot
from web_qa_agent.llm import CassetteMiss, LLMAgentError, LLMClient
from web_qa_agent.llm.client import summarize
from web_qa_agent.llm.tokens import estimate_tokens
from web_qa_agent.worker.prompt import build_messages, prompt_tokens
from web_qa_agent.worker.settings import WorkerSettings
from web_qa_agent.worker.story import Story
from web_qa_agent.worker.testdata import TestData, value_template

FIELD = re.compile(r"^(\s*- (?:textbox|searchbox|spinbutton|combobox)\b[^:\n]*):.*$", re.M)


def same_page(a: str, b: str) -> bool:
    """Two snapshots of the same page, ignoring what is typed in fields."""
    return FIELD.sub(r"\1", a) == FIELD.sub(r"\1", b)


@dataclass
class RunResult:
    verdict: str
    reason: str
    story: str
    start_path: str
    steps: list[dict]
    criteria: dict[int, list[int]]
    evidence: dict = field(default_factory=dict)
    claimed_bug: str | None = None
    llm: dict = field(default_factory=dict)
    cassette_miss: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class Worker:
    def __init__(
        self,
        story: Story,
        target_url: str,
        page: Page,
        executor: Executor,
        observer: Observer,
        llm: LLMClient,
        settings: WorkerSettings,
        data: TestData,
        max_prompt_tokens: int,
        evidence_dir: Path | None = None,
        on_step=None,
        tracing=None,
        flow=None,
        start_state: list[str] | None = None,
        start_path: str = "/",
        faults=None,
        emit=None,
        attempt: int = 1,
    ):
        self.story, self.page, self.executor, self.observer = story, page, executor, observer
        self.target_url, self.origin = target_url, origin(target_url)
        self.llm, self.settings, self.data = llm, settings, data
        self.flow = flow
        # Set up by precondition recipes before the agent starts; told to the agent.
        self.start_state, self.start_path = start_state or [], start_path
        self.faults, self.attempt = faults, attempt  # fault injection (web_qa_agent.faults)
        self.emit = emit or (lambda *args, **kwargs: None)
        self.last_observation: Observation | None = None
        # The criteria this run must check: a flow's subset, or the whole story.
        self.wanted = (
            list(flow.criteria) if flow else list(range(1, len(story.acceptance_criteria) + 1))
        )
        self.calls = []  # this worker's own LLM calls; the client may be shared
        self.max_prompt_tokens = max_prompt_tokens
        self.evidence_dir, self.on_step, self.tracing = evidence_dir, on_step, tracing
        self.steps: list[dict] = []
        self.criteria: dict[int, list[int]] = {}
        self.typed_urls: set[str] = set()
        self.notices: list[str] = []
        self.baselines: dict[str, set[str]] = {}

    def path(self, url: str) -> str:
        """URLs in prompts and records are relative, so recordings work on any host."""
        return url[len(self.origin) :] or "/" if url.startswith(self.origin) else url

    def _scrub(self, text: str) -> str:
        return text.replace(self.origin, "")

    # Prompt -----------------------------------------------------------------------------------

    def _messages(self, observation: Observation, number: int):
        full, snapshot = self.settings.history_full_steps, observation.snapshot
        for _ in range(4):
            messages = build_messages(
                self.story,
                self.data,
                self.steps,
                observation,
                self._scrub(snapshot),
                self.path(observation.url),
                number,
                self.settings.max_steps,
                set(self.criteria),
                self.notices,
                full,
                [],
                self.flow,
                self.start_state,
            )
            tokens = prompt_tokens(messages)
            if tokens <= self.max_prompt_tokens:
                break
            if full > 1:
                full = 1
                continue
            budget = max(200, estimate_tokens(snapshot) - (tokens - self.max_prompt_tokens) - 50)
            snapshot = trim_snapshot(observation.raw, budget).text
        return messages, tokens

    # Run --------------------------------------------------------------------------------------

    def _result(self, verdict: str, reason: str, **extra) -> RunResult:
        if self.faults:  # a page fault the flow never noticed is not a recovery
            flow_id = self.flow.id if self.flow else self.story.id
            for fault in self.faults.unresolved_page_faults(flow_id):
                self.faults.resolved(fault, False, how="the flow ended without detecting it")
        return RunResult(
            verdict=verdict,
            reason=reason,
            story=self.story.id,
            start_path=self.start_path,
            steps=self.steps,
            criteria=self.criteria,
            llm=summarize(self.calls),
            **extra,
        )

    async def _evidence(self, message: str, step: int | None) -> dict:
        evidence = {"message": self._scrub(message), "url": self.path(self.page.url), "step": step}
        if self.evidence_dir:
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            shot = self.evidence_dir / f"failure-step-{step or 0}.png"
            try:
                await self.page.screenshot(path=shot, full_page=True)
                evidence["screenshot"] = shot.name
            except Exception as error:  # noqa: BLE001 - evidence is best effort
                evidence["screenshot_error"] = str(error)[:200]
        return evidence

    async def _baseline(self, url: str) -> set[str]:
        """Uncaught errors a clean first load of this page produces, in a fresh context."""
        key = page_key(url)
        if key not in self.baselines:
            seen: list[str] = []
            context = await self.page.context.browser.new_context()
            try:
                page = await context.new_page()
                page.on("pageerror", lambda error: seen.append(str(error)))
                with contextlib.suppress(Error):
                    await page.goto(url, timeout=self.settings.navigation_timeout_ms)
                    await page.wait_for_load_state("networkidle", timeout=3000)
                await page.wait_for_timeout(500)
            finally:
                await context.close()
            self.baselines[key] = {error_signature(message) for message in seen}
        return self.baselines[key]

    async def _page_errors(self, observation: Observation) -> tuple[list[str], list[str]]:
        """Split uncaught page errors into ones that count and ones that are ignored."""
        if not observation.page_errors:
            return [], []
        if not self.steps:  # before any agent action: part of the page's own start-up
            return [], observation.page_errors
        baseline = await self._baseline(observation.url)
        counted = [e for e in observation.page_errors if error_signature(e) not in baseline]
        ignored = [e for e in observation.page_errors if error_signature(e) in baseline]
        return counted, ignored

    # Recovery from page problems -------------------------------------------------------------

    def _report(self, flow_id: str, step: int, recovered: bool, **detail) -> None:
        if self.faults:
            self.faults.recovery(flow_id, step, recovered, **detail)

    async def _fresh(self, observation: Observation, flow_id: str) -> Observation:
        """A stale page: the last action navigated, but the page reads exactly as before it
        (field contents aside). Load the address once more and observe again."""
        previous, self.last_observation = self.last_observation, observation
        if previous is None or not self.steps:
            return observation
        result = self.steps[-1]["result"]
        if result["url_after"] == result["url_before"]:
            return observation
        if same_page(previous.raw, observation.raw):
            step = self.steps[-1]["index"]
            self.emit("stale_page.detected", step=step, how="unchanged after navigating")
            with contextlib.suppress(Error):
                await self.page.goto(self.page.url, timeout=self.settings.navigation_timeout_ms)
            fresh = await self.observer.observe()
            recovered = not same_page(previous.raw, fresh.raw)
            self._report(flow_id, step, recovered, how="loaded the page again")
            self.last_observation = fresh
            return fresh
        return observation

    async def _recover(self, action: Action, record, observation: Observation, flow_id: str):
        """A timed-out action, or a target that vanished after the page was observed."""
        if record.status == "error" and "Timeout" in record.message:
            if action.kind in EXPECTATIONS:
                return record
            self.emit("action.timeout", step=record.index, action=action.kind)
            await self.executor.settle()
            if self.page.url != record.url_before:  # the action did take effect, late
                record.status, record.message, record.url_after = "ok", "", self.page.url
                self._report(flow_id, record.index, True, how="the page load arrived late")
                return record
            again = await self.executor.execute(action, again=True)
            recovered = again.status == "ok"
            self._report(flow_id, record.index, recovered, how="retried the action once")
            return again if recovered else record
        target = action.target
        if record.status != "locator_error" or target is None or not target.name:
            return record
        line = f'{target.role} "{target.name}"'
        now = await self.observer.raw_snapshot()
        if line not in observation.raw or not now or line in now:
            return record  # not seen before, or still there: an ordinary locator problem
        self.emit("stale_page.detected", step=record.index, how="target detached")
        with contextlib.suppress(Error):
            await self.page.goto(self.page.url, timeout=self.settings.navigation_timeout_ms)
        reloaded = await self.observer.observe()
        if not same_page(observation.raw, reloaded.raw):
            self._report(flow_id, record.index, False, how="the reloaded page differs")
            return record
        again = await self.executor.execute(action, again=True)
        recovered = again.status == "ok"
        self._report(flow_id, record.index, recovered, how="reloaded and retried once")
        return again if recovered else record

    def _value_ref(self, action: Action) -> str | None:
        """Template over the test data the value came from, e.g. "{email}" or "Hi {first_name}"."""
        return value_template(action.value, self.data) if action.value is not None else None

    def setup_failed(self, failure: dict) -> RunResult:
        """A precondition recipe failed: no agent step ran, nothing is judged."""
        evidence = {"url": self.path(self.page.url), **failure}
        evidence["message"] = self._scrub(failure["message"])
        return self._result(
            "setup_failed",
            f"precondition {failure['recipe']} failed at '{failure['step']}'",
            evidence=evidence,
        )

    async def run(self) -> RunResult:
        start = self.target_url if self.start_path == "/" else self.target_url.rstrip("/")
        await self.page.goto(start + ("" if self.start_path == "/" else self.start_path))
        problems = early_done = 0
        flow_id = self.flow.id if self.flow else self.story.id
        for number in range(1, self.settings.max_steps + 1):
            if self.faults:
                await self.faults.at_step(flow_id, number, self.attempt)
            observation = await self._fresh(await self.observer.observe(), flow_id)
            counted, ignored = await self._page_errors(observation)
            app_errors = observation.http_app_errors(self.typed_urls) + [
                f"uncaught page error: {e}" for e in counted
            ]
            if app_errors:
                last = self.steps[-1]["index"] if self.steps else None
                return self._result(
                    "fail",
                    "the app showed an error",
                    evidence=await self._evidence("; ".join(app_errors), last),
                )
            messages, tokens = self._messages(observation, number)
            self.notices = []
            try:
                completion = await self.llm.complete(messages, Action)
            except CassetteMiss as miss:
                return self._result(
                    "agent_error", f"replay cassette miss: {miss}", cassette_miss=True
                )
            except LLMAgentError as error:
                return self._result("agent_error", f"LLM unavailable or invalid: {error}")
            action = completion.value
            self.calls.append(completion.metrics)
            if action.kind == "goto":
                full = self.executor._allowed(action.url)
                if full:
                    self.typed_urls.add(full)
            if self.tracing:  # one group per step makes the trace viewer easy to follow
                await self.tracing.group(f"step {number}: {action.describe()}"[:200])
            try:
                if self.faults:
                    timeout_s = self.settings.action_timeout_ms / 1000
                    await self.faults.before_action(flow_id, number, self.page, action, timeout_s)
                record = await self.executor.execute(action)
                record = await self._recover(action, record, observation, flow_id)
            finally:
                if self.tracing:
                    await self.tracing.group_end()
            step = {
                "index": number,
                "summary": action.describe(),
                "action": action.model_dump(exclude_none=True, exclude_defaults=True)
                | {"kind": action.kind},
                "result": record.to_dict()
                | {
                    "url_before": self.path(record.url_before),
                    "url_after": self.path(record.url_after),
                    "message": self._scrub(record.message),
                },
                "path_after": self.path(record.url_after),
                "value_ref": self._value_ref(action),
                "observation": {
                    "path": self.path(observation.url),
                    "title": observation.title,
                    "snapshot_tokens": observation.snapshot_tokens,
                    "original_tokens": observation.original_tokens,
                    "trim_steps": observation.trim_steps,
                    "unstable_snapshot": observation.unstable,
                    "console_errors": [self._scrub(e) for e in observation.console_errors],
                    "ignored_page_errors": [self._scrub(e) for e in ignored],
                },
                "prompt_tokens": tokens,
                "llm": asdict(completion.metrics),
            }
            del step["result"]["action"]
            self.steps.append(step)
            if self.on_step:
                self.on_step(step)

            if action.kind == "done":
                missing = [i for i in self.wanted if i not in self.criteria]
                if not missing:
                    return self._result(
                        "pass",
                        "every criterion has a passing check",
                        claimed_bug=action.claimed_bug,
                    )
                early_done += 1
                if early_done > self.settings.max_early_done:
                    return self._result(
                        "agent_error",
                        f"finished without checking criteria {missing}",
                        claimed_bug=action.claimed_bug,
                    )
                self.notices.append(
                    f"done was refused: criteria {missing} have no passing check yet"
                )
                continue

            if record.status == "failed":
                return self._result(
                    "fail",
                    f"check failed: {action.describe()}",
                    evidence=await self._evidence(record.message, number),
                )
            if record.status == "ok":
                problems = 0
                if action.kind in EXPECTATIONS and action.criterion:
                    if action.criterion in self.wanted:
                        self.criteria.setdefault(action.criterion, []).append(number)
                    elif self.flow and action.criterion <= len(self.story.acceptance_criteria):
                        self.notices.append(
                            f"criterion {action.criterion} is not part of this flow"
                        )
                    else:
                        self.notices.append(f"there is no criterion {action.criterion}")
                continue
            problems += 1
            if problems >= self.settings.max_locator_errors:
                return self._result(
                    "agent_error", f"{problems} failed actions in a row; last: {record.message}"
                )
        return self._result("agent_error", f"step budget of {self.settings.max_steps} used up")
