"""What the model gets to see each step: trimmed accessibility tree plus signs of trouble."""

import contextlib
from dataclasses import dataclass, field

from playwright.async_api import Page, Response
from playwright.async_api import TimeoutError as PlaywrightTimeout

from web_qa_agent.browser.snapshot import trim_snapshot


@dataclass
class Observation:
    url: str
    title: str
    snapshot: str
    snapshot_tokens: int
    original_tokens: int
    trim_steps: list[str]
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    http_errors: list[dict] = field(default_factory=list)
    raw: str = field(default="", repr=False)

    def app_errors(self, ignore_navigation: set[str] | frozenset = frozenset()) -> list[str]:
        """Evidence that the app itself misbehaved, as opposed to the agent.

        A 404 on a URL the agent typed itself (goto) is the agent's mistake, so callers can
        pass those URLs in `ignore_navigation`.
        """
        found = [f"uncaught page error: {e}" for e in self.page_errors]
        for error in self.http_errors:
            if error["status"] >= 500:
                found.append(f"HTTP {error['status']} from {error['method']} {error['url']}")
            elif (
                error["status"] == 404
                and error["navigation"]
                and error["url"] not in ignore_navigation
            ):
                found.append(f"HTTP 404 on navigation to {error['url']}")
        return found


class Observer:
    """Collects console errors, page errors and failed responses between observations."""

    def __init__(self, page: Page, budget: int):
        self.page, self.budget = page, budget
        self._console: list[str] = []
        self._page_errors: list[str] = []
        self._http: list[dict] = []
        page.on("console", self._on_console)
        page.on("pageerror", lambda error: self._page_errors.append(str(error)[:300]))
        page.on("response", self._on_response)

    def _on_console(self, message) -> None:
        if message.type == "error":
            self._console.append(message.text[:300])

    def _on_response(self, response: Response) -> None:
        if response.status >= 400:
            request = response.request
            self._http.append(
                {
                    "status": response.status,
                    "method": request.method,
                    "url": response.url,
                    "navigation": request.is_navigation_request(),
                    "resource": request.resource_type,
                }
            )

    async def settle(self) -> None:
        """Let the page finish loading and its scripts quieten down, without failing."""
        for state, timeout in (("load", 10_000), ("networkidle", 3_000)):
            # A page that never goes idle is still worth observing.
            with contextlib.suppress(PlaywrightTimeout):
                await self.page.wait_for_load_state(state, timeout=timeout)
        # Fading banners keep their place in the accessibility tree until the fade ends.
        with contextlib.suppress(PlaywrightTimeout):
            await self.page.wait_for_function(
                "() => document.getAnimations().every(a => a.playState !== 'running')",
                timeout=2_000,
            )

    async def _stable_snapshot(self, interval_ms: int = 250, limit_ms: int = 3000) -> str:
        """Wait until two snapshots in a row agree, so closing dialogs and animations finish."""
        body = self.page.locator("body")
        current = await body.aria_snapshot()
        for _ in range(limit_ms // interval_ms):
            await self.page.wait_for_timeout(interval_ms)
            again = await body.aria_snapshot()
            if again == current:
                break
            current = again
        return current

    async def observe(self) -> Observation:
        await self.settle()
        raw = await self._stable_snapshot()
        trimmed = trim_snapshot(raw, self.budget)
        observation = Observation(
            url=self.page.url,
            title=await self.page.title(),
            snapshot=trimmed.text,
            snapshot_tokens=trimmed.tokens,
            original_tokens=trimmed.original_tokens,
            trim_steps=trimmed.steps,
            console_errors=self._console[-5:],
            page_errors=self._page_errors[-5:],
            http_errors=self._http[-10:],
            raw=raw,
        )
        self._console, self._page_errors, self._http = [], [], []
        return observation
