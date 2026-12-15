"""Seeing and acting on a page through the accessibility tree."""

from web_qa_agent.browser.actions import Action, Target, Within
from web_qa_agent.browser.executor import Executor, StepRecord
from web_qa_agent.browser.observe import Observation, Observer
from web_qa_agent.browser.snapshot import trim_snapshot

__all__ = [
    "Action",
    "Executor",
    "Observation",
    "Observer",
    "StepRecord",
    "Target",
    "Within",
    "trim_snapshot",
]
