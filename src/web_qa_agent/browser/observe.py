"""What the model gets to see each step: trimmed accessibility tree plus signs of trouble."""

import contextlib
import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, Response
from playwright.async_api import TimeoutError as PlaywrightTimeout

from web_qa_agent.browser.snapshot import trim_snapshot

log = logging.getLogger(__name__)
STABILITY_LIMIT_S = 3.0


def page_key(url: str) -> str:
    """Identifies "the same page" for error baselines: path plus hash route, no query."""
    parts = urlsplit(url)
    return parts.path + ("#" + parts.fragment.split("?")[0] if parts.fragment else "")


def error_signature(message: str) -> str:
    """Ignore ids, counters and timings when comparing error messages."""
    return re.sub(r"\d+", "#", message.strip())[:200]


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
    unstable: bool = False

    def http_app_errors(self, ignore_navigation: set[str] | frozenset = frozenset()) -> list[str]:
        """HTTP evidence that the app misbehaved: any 5xx, or a 404 on a page navigation.

        A 404 on a URL the agent typed itself (goto) is the agent's mistake, so callers can
        pass those URLs in `ignore_navigation`. Uncaught page errors are judged separately
        against a clean load of the same page (see the worker).
        """
        found = []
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

    def __init__(
        self,
        page: Page,
        budget: int,
        ignore_lines: list[str] | tuple = (),
    ):
        self.page, self.budget = page, budget
        self.ignore = [re.compile(pattern) for pattern in ignore_lines]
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

    async def raw_snapshot(self) -> str:
        """The page as it is right now, with no waiting (used to check a target vanished)."""
        try:
            return await self.page.locator("body").aria_snapshot(timeout=2000)
        except PlaywrightError:
            return ""

    async def _stable_snapshot(self, interval_ms: int = 250) -> tuple[str, bool]:
        """Wait, at most about three seconds in all, for animations to end and two snapshots
        in a row to agree. Returns the snapshot and whether it settled."""
        deadline = time.monotonic() + STABILITY_LIMIT_S
        # Fading banners keep their place in the accessibility tree until the fade ends.
        with contextlib.suppress(PlaywrightTimeout):
            await self.page.wait_for_function(
                "() => document.getAnimations().every(a => a.playState !== 'running')",
                timeout=int(STABILITY_LIMIT_S * 1000 * 2 / 3),
            )
        body = self.page.locator("body")
        current = await body.aria_snapshot()
        while time.monotonic() + interval_ms / 1000 < deadline:
            await self.page.wait_for_timeout(interval_ms)
            again = await body.aria_snapshot()
            if again == current:
                return current, True
            current = again
        log.warning(
            "unstable_snapshot: %s still changing after %.0fs", self.page.url, STABILITY_LIMIT_S
        )
        return current, False

    async def observe(self) -> Observation:
        await self.settle()
        raw, stable = await self._stable_snapshot()
        if self.ignore:  # known transient lines for this target (config/targets.toml)
            raw = "\n".join(
                line
                for line in raw.splitlines()
                if not any(pattern.search(line.lstrip()) for pattern in self.ignore)
            )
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
            unstable=not stable,
        )
        self._console, self._page_errors, self._http = [], [], []
        return observation
