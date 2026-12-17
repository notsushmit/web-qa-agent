"""Split a story into flows that run on their own, each with its own fresh user.

Plans are cached in plans/<target>/<story>.json, keyed by a hash of the story, the target
description and the planner prompt version, so an unchanged story never calls the planner.
"""

import hashlib
import json
import os
import re
import tomllib
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from web_qa_agent import recipes
from web_qa_agent.files import read_finished, write_json
from web_qa_agent.llm import LLMAgentError, LLMClient, Message
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.settings import target_settings
from web_qa_agent.worker.story import Flow, Story

PLANS = Path(os.environ.get("WEB_QA_PLANS", ROOT / "plans"))
PLANNER_VERSION = "2"  # 2: precondition recipes and the examples rule

SYSTEM = """You plan manual test runs. You get one user story with numbered acceptance criteria
and a short description of the web app. Split the story into flows. A tester runs each flow on
its own, in a fresh browser, with a brand-new user account if one is needed.

Rules:
1. Every criterion number appears in at least one flow.
2. Criteria that can be checked on their own go in separate flows. Never submit two different
   invalid inputs at once, because one error message could hide the other: one bad input per
   submission.
3. Criteria that depend on each other stay in one flow: when checking one needs the state
   another one creates (for example "change the quantity, then browse away and come back").
4. When a criterion gives example inputs, such as 'an email such as "a.example.com" or
   "a@example"', every listed example must be checked: either one flow tries each example in
   turn (one submission per example), or separate flows. Copy every quoted value from the
   criteria into the instruction exactly as written, with its capitals and punctuation.
5. Preconditions are what must be true before the tester starts. Use the app's set-up recipes,
   listed with the story, whenever one fits: write the recipe call exactly, for example
   item_in_basket(Speckled Mug). Recipes are run by a script before the tester starts, so the
   tester does not repeat them. Use plain text only for set-up that no recipe does. Never use
   a recipe for an action that a criterion of the flow checks (if a criterion checks adding to
   the basket, the tester must do the adding).
6. Each flow has a one-paragraph instruction in plain English: what to do and what to check,
   using the values the criteria give.
7. Use as few flows as the rules allow, and at most {max_flows}.

Reply with JSON only: {{"flows": [{{"criteria": [1, 2], "preconditions": ["..."],
"instruction": "..."}}]}}"""


class FlowSpec(BaseModel):
    criteria: list[int] = Field(min_length=1)
    preconditions: list[str] = []
    instruction: str = Field(min_length=10, max_length=1500)


class PlanOut(BaseModel):
    flows: list[FlowSpec] = Field(min_length=1)


def max_flows() -> int:
    with open(ROOT / "config" / "worker.toml", "rb") as handle:
        return tomllib.load(handle)["planner"]["max_flows_per_story"]


def plan_key(story: Story, description: str) -> str:
    body = json.dumps(
        {
            "story": story.model_dump(exclude={"target"}),
            "target": description,
            "recipes": recipes.describe(story.target),
            "version": PLANNER_VERSION,
            "max_flows": max_flows(),
        },
        sort_keys=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def plan_path(story: Story) -> Path:
    root = Path(os.environ.get("WEB_QA_PLANS", PLANS))
    return root / story.target / f"{story.id}.json"


def problems_with(plan: PlanOut, story: Story) -> list[str]:
    total, problems = len(story.acceptance_criteria), []
    if len(plan.flows) > max_flows():
        problems.append(f"{len(plan.flows)} flows; at most {max_flows()} allowed")
    covered = {c for flow in plan.flows for c in flow.criteria}
    if missing := sorted(set(range(1, total + 1)) - covered):
        problems.append(f"criteria {missing} are not in any flow")
    if extra := sorted(c for c in covered if not 1 <= c <= total):
        problems.append(f"criteria {extra} do not exist (the story has 1 to {total})")
    for number, text in enumerate(story.acceptance_criteria, 1):
        flows = [f for f in plan.flows if number in f.criteria]
        for example in missing_examples(text, [f.instruction for f in flows]):
            problems.append(
                f'criterion {number} lists "{example}", but no flow for it says "{example}" '
                "exactly: every listed example must be checked"
            )
    for flow in plan.flows:
        problems += recipes.problems_with(story.target, flow.preconditions)
    return problems


QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')


def missing_examples(criterion: str, instructions: list[str]) -> list[str]:
    """Quoted values in a criterion that no instruction repeats. Matching ignores case, except
    between values that differ only by case ("LINEN" or "linen"), which must both appear."""
    examples = [a or b for a, b in QUOTED.findall(criterion)]
    folded = [e.casefold() for e in examples]
    missing = []
    for example in examples:
        exact = folded.count(example.casefold()) > 1
        if exact:
            found = any(example in text for text in instructions)
        else:
            found = any(example.casefold() in text.casefold() for text in instructions)
        if not found and example not in missing:
            missing.append(example)
    return missing


def to_flows(story: Story, plan: PlanOut) -> list[Flow]:
    """Stable ids: flows ordered by their first criterion, numbered F1, F2, ..."""
    ordered = sorted(plan.flows, key=lambda f: (min(f.criteria), f.criteria))
    return [
        Flow(
            id=f"{story.id}-F{n}",
            story_id=story.id,
            criteria=sorted(set(spec.criteria)),
            preconditions=spec.preconditions,
            instruction=" ".join(spec.instruction.split()),
        )
        for n, spec in enumerate(ordered, 1)
    ]


def whole_story(story: Story) -> list[Flow]:
    return [
        Flow(
            id=f"{story.id}-F1",
            story_id=story.id,
            criteria=list(range(1, len(story.acceptance_criteria) + 1)),
            preconditions=[],
            instruction="Check the whole story as written.",
        )
    ]


def messages_for(story: Story, description: str) -> list[Message]:
    criteria = "\n".join(f"{i}. {c}" for i, c in enumerate(story.acceptance_criteria, 1))
    listed = recipes.describe(story.target) or "- none: write every precondition as plain text"
    return [
        Message(role="system", content=SYSTEM.format(max_flows=max_flows())),
        Message(
            role="user",
            content=(
                f"App: {' '.join(description.split())}\n\n"
                f"Set-up recipes for this app:\n{listed}\n\n"
                f"STORY {story.id}: {story.title}\n{story.story.strip()}\n\n"
                f"Acceptance criteria:\n{criteria}\n\nReply with the JSON plan."
            ),
        ),
    ]


async def plan_story(story: Story, llm: LLMClient | None, log=None) -> dict:
    """Return the plan file content, from the cache if the story is unchanged."""
    description = target_settings(story.target).get("description", story.target)
    key, path = plan_key(story, description), plan_path(story)
    cached = read_finished(path, ("key", "flows"))
    if cached is not None and cached.get("key") == key:
        if log:
            log("plan.cached", story=story.id, flows=len(cached["flows"]))
        return cached
    source, notes, flows = "planner", [], None
    if llm is None:
        source, notes, flows = "fallback", ["no planner available"], whole_story(story)
    else:
        messages = messages_for(story, description)
        for attempt in range(2):
            try:
                plan = (await llm.complete(messages, PlanOut)).value
            except (LLMAgentError, ValidationError) as error:
                notes.append(f"attempt {attempt + 1}: {str(error)[:200]}")
                break
            problems = problems_with(plan, story)
            if not problems:
                flows = to_flows(story, plan)
                break
            notes.append(f"attempt {attempt + 1}: " + "; ".join(problems))
            messages = [
                *messages,
                Message(role="assistant", content=plan.model_dump_json()),
                Message(
                    role="user",
                    content="That plan is invalid: "
                    + "; ".join(problems)
                    + ". Reply with a corrected JSON plan.",
                ),
            ]
        if flows is None:
            source, flows = "fallback", whole_story(story)
    content = {
        "key": key,
        "planner_version": PLANNER_VERSION,
        "story": story.id,
        "target": story.target,
        "source": source,
        "notes": notes,
        "flows": [flow.model_dump() for flow in flows],
    }
    write_json(path, content)
    if log:
        log("plan.made", story=story.id, flows=len(flows), source=source)
    return content
