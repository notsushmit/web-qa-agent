"""What nodes need besides state: shared, process-local, never checkpointed."""

import asyncio
from dataclasses import dataclass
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
