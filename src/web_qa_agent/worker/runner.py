"""Sets up a browser for one story, runs the worker and writes the run folder."""

import contextlib
import json
import re
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import Browser, async_playwright
from playwright.async_api import Error as PlaywrightError

from web_qa_agent import recipes
from web_qa_agent.browser import Executor, Observer
from web_qa_agent.llm import LLMClient, build_client, load_config
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.loop import RunResult, Worker
from web_qa_agent.worker.prompt import prompt_version
from web_qa_agent.worker.report import write_report
from web_qa_agent.worker.settings import load_settings, target_settings
from web_qa_agent.worker.story import Flow, Story, load_story
from web_qa_agent.worker.testdata import TestData, make_test_data

RUNS = ROOT / "runs"
CASSETTES = ROOT / "tests" / "cassettes"


def flags_label(bug_flags: str | None) -> str:
    label = (bug_flags or "none").upper().replace(" ", "")
    return "none" if label in ("", "NONE") else label.replace(",", "+")


def default_cassette(story: Story, bug_flags: str | None, seed: str) -> Path:
    suffix = "" if seed == "0" else f"-seed{seed}"
    return CASSETTES / story.target / f"{story.id}-{flags_label(bug_flags)}{suffix}.json"


def recorded_path(cassette: Path) -> Path:
    """The run a cassette was recorded with, stored next to it."""
    return cassette.with_name(cassette.stem + ".recorded.json")


def replay_view(result: RunResult) -> dict:
    """What must be identical between a recorded run and its replay: verdict and steps."""
    return {
        "verdict": result.verdict,
        "reason": result.reason,
        "steps": [
            {
                "index": step["index"],
                "action": step["action"],
                "status": step["result"]["status"],
                "code": step["result"]["code"],
                "locator": step["result"]["locator"],
                "path_after": step["path_after"],
            }
            for step in result.steps
        ],
    }


def reset_target(target_url: str) -> bool:
    """Ask buggy-shop to restore its start-up state. False if the hook is not enabled."""
    request = urllib.request.Request(target_url.rstrip("/") + "/_test/reset", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except urllib.error.URLError:
        return False


def new_run_dir(story: Story, bug_flags: str | None, root: Path = RUNS) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = root / f"{stamp}-{story.id}-{flags_label(bug_flags)}"
    path, n = base, 1
    while path.exists():
        n += 1
        path = Path(f"{base}-{n}")
    path.mkdir(parents=True)
    return path


VIEWPORT = {"width": 1280, "height": 900}


async def run_in_browser(
    browser: Browser,
    story: Story,
    target_url: str,
    llm: LLMClient,
    run_dir: Path,
    data: TestData,
    flow: Flow | None = None,
    faults=None,
    emit=None,
    attempt: int = 1,
    retry: bool = False,
) -> RunResult:
    """Run one story, or one flow of it, in a fresh context of a shared browser.

    Writes steps.jsonl, trace.zip, video.webm and any failure screenshot into run_dir.
    """
    settings, config = load_settings(), load_config()
    observe = target_settings(story.target)
    run_dir.mkdir(parents=True, exist_ok=True)
    steps_file = (run_dir / "steps.jsonl").open("w")

    def write_step(step: dict) -> None:
        steps_file.write(json.dumps(step, ensure_ascii=False) + "\n")
        steps_file.flush()

    context = await browser.new_context(
        viewport=VIEWPORT,
        locale="en-GB",
        record_video_dir=run_dir / "video",
        record_video_size=VIEWPORT,
    )
    title = f"{flow.id if flow else story.id} {story.title}"
    await context.tracing.start(screenshots=True, snapshots=True, sources=True, title=title)
    page = await context.new_page()
    executor = Executor(
        page, target_url, settings.action_timeout_ms, settings.navigation_timeout_ms
    )
    await executor.install_guard(context)
    calls, _free = recipes.split(story.target, flow.preconditions if flow else [])
    setup = recipes.SetupResult(True, [])
    if calls:
        setup = await recipes.run_recipes(
            page, story.target, target_url, data, calls, run_dir, context.tracing, retry
        )
    observer = Observer(
        page,
        config.limits.snapshot_token_budget,
        observe.get("ignore_snapshot_lines", ()),
    )
    worker = Worker(
        story,
        target_url,
        page,
        executor,
        observer,
        llm,
        settings,
        data,
        config.limits.max_prompt_tokens,
        run_dir,
        write_step,
        context.tracing,
        flow,
        setup.state,
        setup.start_path,
        faults,
        emit,
        attempt,
    )
    try:
        if not setup.ok:
            if not browser.is_connected():  # the browser died during set-up: a crash
                raise PlaywrightError(f"browser closed during set-up: {setup.failure}")
            return worker.setup_failed(setup.failure)
        return await worker.run()
    finally:
        steps_file.close()
        # After a browser crash these fail; what was lost is noted, the crash itself is handled
        # by the caller (graph.nodes), which retries the flow.
        lost = []
        try:
            await context.tracing.stop(path=run_dir / "trace.zip")
        except PlaywrightError:
            lost.append("trace")
        video = page.video
        with contextlib.suppress(PlaywrightError):
            await context.close()
        if video:
            try:
                await video.save_as(run_dir / "video.webm")
                await video.delete()
            except PlaywrightError:
                lost.append("video")
        with contextlib.suppress(OSError):
            (run_dir / "video").rmdir()
        if lost:
            (run_dir / "lost.txt").write_text(", ".join(lost) + " lost: the browser was gone\n")


def write_verdict(
    run_dir: Path,
    story: Story,
    result: RunResult,
    target_url: str,
    bug_flags: str | None,
    seed: str,
    llm_mode: str,
    data: TestData,
    flow: Flow | None = None,
) -> dict:
    verdict = result.to_dict()
    verdict.pop("steps")
    verdict.update(
        target=re.sub(r"//[^/]+", "//<target>", target_url, count=1),
        bug_flags=flags_label(bug_flags),
        seed=seed,
        llm_mode=llm_mode,
        test_data=data.as_dict(),
        flow=flow.model_dump() if flow else None,
    )
    (run_dir / "verdict.json").write_text(json.dumps(verdict, indent=2, ensure_ascii=False))
    write_report(run_dir, story, result, verdict)
    return verdict


async def run_story(
    story_path: Path,
    target_url: str,
    bug_flags: str | None = None,
    seed: str = "0",
    llm: LLMClient | None = None,
    cassette: Path | None = None,
    run_root: Path = RUNS,
    headed: bool = False,
) -> tuple[RunResult, Path]:
    """One story in its own browser (the `run` command)."""
    story = load_story(story_path)
    cassette = cassette or default_cassette(story, bug_flags, seed)
    llm = llm or build_client(cassette_path=cassette)
    run_dir = new_run_dir(story, bug_flags, run_root)
    data = make_test_data(story.id, seed)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=not headed)
        try:
            result = await run_in_browser(browser, story, target_url, llm, run_dir, data)
        finally:
            await browser.close()
    write_verdict(run_dir, story, result, target_url, bug_flags, seed, llm.mode, data)
    if llm.mode == "record":
        recorded = {
            "story": story_path.as_posix(),
            "bug_flags": (bug_flags or "none"),
            "seed": seed,
            "prompt_version": prompt_version.get(),
            **replay_view(result),
        }
        recorded_path(llm.cassette.path).write_text(
            json.dumps(recorded, indent=1, ensure_ascii=False) + "\n"
        )
    return result, run_dir
