"""What nodes need besides state: shared, process-local, never checkpointed."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import Browser

from web_qa_agent.graph.events import EventLog
from web_qa_agent.llm import LLMClient


@dataclass
class Runtime:
    run_dir: Path
    browser: Browser | None
    worker_llm: LLMClient | None
    planner_llm: LLMClient | None
    judge_llm: LLMClient | None
    workers: asyncio.Semaphore  # caps active browser contexts (and compiled test processes)
    events: EventLog
    faults: object | None = None  # a FaultInjector (web_qa_agent.faults) or None
    launch: Callable[[], Awaitable[Browser]] | None = None  # starts a new browser
    browser_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def replace_browser(self, dead: Browser) -> None:
        """The browser process died: start a new one, once, however many flows notice."""
        async with self.browser_lock:
            if self.browser is not dead:
                return  # another flow already relaunched it
            if self.launch is None:
                raise RuntimeError("the browser died and this run cannot start a new one")
            self.browser = await self.launch()
            self.events.emit("browser.relaunched")
