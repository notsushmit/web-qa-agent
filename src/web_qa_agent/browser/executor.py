"""Runs one action with Playwright and records exactly what happened.

Records are what Phase 2 compiles into a plain Playwright test, so every step carries the
resolved locator and the equivalent Playwright code.
"""

import contextlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin, urlsplit

from playwright.async_api import BrowserContext, Error, Locator, Page, Route, expect
from playwright.async_api import TimeoutError as PlaywrightTimeout

from web_qa_agent.browser.actions import EXPECTATIONS, Action, Target, Within

# Describes the containers around ambiguous matches, so the model can pick a `within`.
CONTEXT_JS = """
(element) => {
  const implicit = {LI: 'listitem', TR: 'row', ARTICLE: 'article', NAV: 'navigation',
    FORM: 'form', DIALOG: 'dialog', FIELDSET: 'group', HEADER: 'banner', FOOTER: 'contentinfo',
    MAIN: 'main', SECTION: 'region', ASIDE: 'complementary'};
  const items = new Set(['listitem', 'row', 'article', 'group', 'option', 'gridcell']);
  const found = [];
  let item = false;
  for (let node = element.parentElement; node && found.length < 2; node = node.parentElement) {
    const role = node.getAttribute('role') || implicit[node.tagName];
    if (!role) continue;
    const label = node.getAttribute('aria-label') || '';
    const text = (node.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 50);
    if (items.has(role)) {
      if (!item) { found.push(`${role} "${label || text}"`); item = true; }
    } else {
      found.push(label ? `${role} "${label}"` : role);
      break;
    }
  }
  return found.join(', ');
}
"""


def origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def q(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def by_role(scope, target: Target) -> Locator:
    """An empty name means the element has no accessible name: match on role alone."""
    if target.name == "":
        return scope.get_by_role(target.role)
    return scope.get_by_role(target.role, name=target.name, exact=target.exact)


def by_role_code(target: Target) -> str:
    if target.name == "":
        return f".get_by_role({q(target.role)})"
    return f".get_by_role({q(target.role)}, name={q(target.name)}, exact={target.exact})"


@dataclass
class StepRecord:
    index: int
    action: dict
    status: str  # ok | failed | locator_error | blocked | error
    message: str = ""
    locator: dict | None = None
    code: str | None = None
    candidates: list[str] = field(default_factory=list)
    url_before: str = ""
    url_after: str = ""
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


class LocatorProblem(Exception):
    def __init__(self, message: str, candidates: list[str], count: int = -1):
        super().__init__(message)
        self.candidates, self.count = candidates, count


class Executor:
    def __init__(
        self,
        page: Page,
        target_url: str,
        action_timeout_ms: int = 5000,
        navigation_timeout_ms: int = 15000,
    ):
        self.page = page
        self.origin = origin(target_url)
        self.timeout = action_timeout_ms
        self.navigation_timeout = navigation_timeout_ms
        self.blocked: list[str] = []
        self.index = 0
        # Main-frame navigations in flight, so a timed-out action can tell whether its page
        # load is still coming (see Worker._recover).
        self.pending: set = set()
        page.on("request", self._track)
        page.on("requestfinished", self.pending.discard)
        page.on("requestfailed", self.pending.discard)

    def _track(self, request) -> None:
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            self.pending.add(request)

    async def settle(self) -> None:
        """Wait (up to the navigation timeout) for navigations in flight to finish."""
        deadline = time.monotonic() + self.navigation_timeout / 1000
        while self.pending and time.monotonic() < deadline:
            await self.page.wait_for_timeout(100)
        with contextlib.suppress(Error):
            await self.page.wait_for_load_state("load", timeout=self.navigation_timeout)

    async def install_guard(self, context: BrowserContext) -> None:
        """Keep the browser on the target: off-origin page loads and new tabs are refused."""

        async def guard(route: Route) -> None:
            request = route.request
            if (
                request.is_navigation_request()
                and request.frame.parent_frame is None
                and origin(request.url) != self.origin
            ):
                self.blocked.append(request.url)
                # An empty 204 reply cancels the navigation and leaves the current page in place.
                await route.fulfill(status=204, body="")
            else:
                await route.fallback()

        async def close_popup(popup: Page) -> None:
            self.blocked.append(popup.url or "new tab")
            await popup.close()

        await context.route("**/*", guard)
        context.on("page", lambda popup: popup is not self.page and _spawn(close_popup(popup)))

    # Locators -------------------------------------------------------------------------------

    async def _scope(self, within: Within | None) -> tuple[Page | Locator, dict | None, str]:
        if within is None:
            return self.page, None, "page"
        scope, code = self.page.get_by_role(within.role), f"page.get_by_role({q(within.role)}"
        if within.name:
            scope = self.page.get_by_role(within.role, name=within.name)
            code += f", name={q(within.name)}"
        code += ")"
        if within.has_text:
            scope = scope.filter(has_text=within.has_text)
            code += f".filter(has_text={q(within.has_text)})"
        count = await scope.count()
        if count != 1:
            options = await self._describe(self.page.get_by_role(within.role), 10)
            raise LocatorProblem(
                f"within {within.describe()} matched {count} elements, need exactly 1", options
            )
        return scope, within.model_dump(exclude_none=True), code

    @staticmethod
    def _info(target: Target, scope_info: dict | None) -> dict:
        info = {
            "role": target.role,
            "name": target.name,
            "exact": target.exact,
            "within": scope_info,
        }
        if target.name == "":
            # Matched on role alone: Phase 2 should treat this locator as weak.
            info["role_only"] = True
        return info

    async def _describe(self, locator: Locator, limit: int) -> list[str]:
        """Short descriptions of matching elements, with their container for disambiguation."""
        out = []
        for i in range(min(await locator.count(), limit)):
            item = locator.nth(i)
            try:
                first = (await item.aria_snapshot(timeout=1000)).splitlines()[0].lstrip("- ")
                where = await item.evaluate(CONTEXT_JS)
            except Error:
                continue
            if where:
                first += f"  (inside {where})"
            out.append(first)
        return out

    async def resolve(self, target: Target, within: Within | None, wait: bool = True):
        """Exactly one element or a LocatorProblem. Waits for it to appear, never guesses."""
        scope, scope_info, scope_code = await self._scope(within)
        locator = by_role(scope, target)
        deadline = time.monotonic() + (self.timeout / 1000 if wait else 0)
        count = await locator.count()
        while count == 0 and time.monotonic() < deadline:
            await self.page.wait_for_timeout(100)
            count = await locator.count()
        info = self._info(target, scope_info)
        code = scope_code + by_role_code(target)
        if count == 1:
            return locator, info, code
        if count == 0:
            similar = await self._describe(scope.get_by_role(target.role), 15)
            raise LocatorProblem(
                f'no {target.role} named "{target.name}" found'
                + (f" inside {within.describe()}" if within else ""),
                similar,
                count=0,
            )
        raise LocatorProblem(
            f'{count} elements match {target.role} "{target.name}"; add `within` to pick one',
            await self._describe(locator, 8),
        )

    # Actions ---------------------------------------------------------------------------------

    def _allowed(self, url: str) -> str | None:
        full = urljoin(self.page.url or self.origin, url)
        return full if origin(full) == self.origin else None

    async def execute(self, action: Action, again: bool = False) -> StepRecord:
        """Run one action. again=True re-runs the current step (a recovery), same index."""
        self.index += 0 if again else 1
        record = StepRecord(
            self.index, action.model_dump(exclude_defaults=True), "ok", url_before=self.page.url
        )
        started = time.monotonic()
        blocked_before = len(self.blocked)
        try:
            await self._run(action, record)
        except LocatorProblem as problem:
            if action.kind == "expect_visible" and problem.count == 0:
                record.status, record.message = "failed", f"expected to be visible: {problem}"
            else:
                record.status, record.message = "locator_error", str(problem)
            record.candidates = problem.candidates
        except AssertionError as failure:
            record.status = "failed"
            record.message = _first_lines(str(failure))
        except PlaywrightTimeout as timeout:
            record.status, record.message = "error", _first_lines(str(timeout))
        except Error as error:
            record.status, record.message = "error", _first_lines(str(error))
        if len(self.blocked) > blocked_before and record.status == "ok":
            record.status = "blocked"
            record.message = f"navigation outside {self.origin} was blocked: {self.blocked[-1]}"
        record.url_after = self.page.url
        record.duration_ms = int((time.monotonic() - started) * 1000)
        return record

    async def _run(self, action: Action, record: StepRecord) -> None:
        kind = action.kind
        if kind == "done":
            return
        if kind == "goto":
            full = self._allowed(action.url)
            if full is None:
                self.blocked.append(action.url)
                record.status = "blocked"
                record.message = f"goto is limited to {self.origin}"
                return
            path = full[len(self.origin) :] or "/"
            record.code = f"page.goto(BASE_URL + {q(path)})"
            record.locator = None
            await self.page.goto(full, timeout=self.navigation_timeout)
            return
        if kind == "expect_url":
            assertion = expect(self.page)
            pattern = re.compile(re.escape(action.url))
            record.code = (
                f"expect(page){'.not_' if action.negate else '.'}"
                f"to_have_url(re.compile(re.escape({q(action.url)})))"
            )
            if action.negate:
                await assertion.not_to_have_url(pattern, timeout=self.timeout)
            else:
                await assertion.to_have_url(pattern, timeout=self.timeout)
            return
        if kind == "press" and action.target is None:
            record.code = f"page.keyboard.press({q(action.key)})"
            await self.page.keyboard.press(action.key)
            return
        if kind == "expect_text" and action.target is None:
            body = self.page.locator("body")
            record.code = (
                f'expect(page.locator("body")){".not_" if action.negate else "."}'
                f"to_contain_text({q(action.text)})"
            )
            if action.negate:
                await expect(body).not_to_contain_text(action.text, timeout=self.timeout)
            else:
                await expect(body).to_contain_text(action.text, timeout=self.timeout)
            return
        if kind == "expect_visible" and action.negate:
            scope, scope_info, scope_code = await self._scope(action.within)
            target = action.target
            locator = by_role(scope, target)
            record.locator = self._info(target, scope_info)
            code = scope_code + by_role_code(target)
            record.code = f"expect({code}.filter(visible=True)).to_have_count(0)"
            await expect(locator.filter(visible=True)).to_have_count(0, timeout=self.timeout)
            return

        locator, info, code = await self.resolve(action.target, action.within)
        record.locator = info
        t = self.timeout
        if kind == "click":
            record.code = f"{code}.click()"
            await locator.click(timeout=t)
        elif kind == "fill":
            record.code = f"{code}.fill({q(action.value)})"
            await locator.fill(action.value, timeout=t)
        elif kind == "select":
            record.code = f"{code}.select_option(label={q(action.value)})"
            await locator.select_option(label=action.value, timeout=t)
        elif kind == "check":
            record.code = f"{code}.set_checked({action.checked})"
            await locator.set_checked(action.checked, timeout=t)
        elif kind == "press":
            record.code = f"{code}.press({q(action.key)})"
            await locator.press(action.key, timeout=t)
        elif kind == "expect_visible":
            record.code = f"expect({code}).to_be_visible()"
            await expect(locator).to_be_visible(timeout=t)
        elif kind == "expect_text":
            negated = ".not_" if action.negate else "."
            record.code = f"expect({code}){negated}to_contain_text({q(action.text)})"
            if action.negate:
                await expect(locator).not_to_contain_text(action.text, timeout=t)
            else:
                await expect(locator).to_contain_text(action.text, timeout=t)
        elif kind == "expect_value":
            negated = ".not_" if action.negate else "."
            record.code = f"expect({code}){negated}to_have_value({q(action.value)})"
            if action.negate:
                await expect(locator).not_to_have_value(action.value, timeout=t)
            else:
                await expect(locator).to_have_value(action.value, timeout=t)
        else:  # pragma: no cover - the schema forbids other kinds
            raise ValueError(kind)
        if kind not in EXPECTATIONS:
            with contextlib.suppress(PlaywrightTimeout):
                await self.page.wait_for_load_state("load", timeout=self.navigation_timeout)


def _first_lines(text: str, count: int = 6) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[:count])[:800]


_tasks: set = set()


def _spawn(coroutine) -> None:
    import asyncio

    task = asyncio.ensure_future(coroutine)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
