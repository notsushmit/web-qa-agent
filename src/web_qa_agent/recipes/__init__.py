"""Precondition recipes: small scripted Playwright set-ups, no model involved.

A flow's preconditions name recipes ("signed_in_shopper", "item_in_basket(Speckled Mug)") or
are free text, which the agent then sets up itself. Recipes run in the flow's own browser
context before the agent starts; the agent is told exactly what state it starts in.

A recipe that fails ends the flow as `setup_failed`, with the recipe, its failing step and a
screenshot. That is never judged as a bug, but it is reported: on a buggy build a broken
recipe may itself be a symptom.
"""

import contextlib
import importlib
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from playwright.async_api import Page

if TYPE_CHECKING:  # the worker package imports this module
    from web_qa_agent.worker.testdata import TestData


class RecipeFailed(Exception):
    def __init__(self, recipe: str, step: str, message: str):
        super().__init__(f"recipe {recipe} failed at '{step}': {message}")
        self.recipe, self.step, self.message = recipe, step, message


@dataclass
class Setup:
    """What recipes share while setting up one flow."""

    page: Page
    base_url: str
    data: "TestData"
    state: list[str] = field(default_factory=list)  # told to the agent, in order
    start_path: str = "/"
    signed_in: bool = False
    basket: dict[str, int] = field(default_factory=dict)
    done: set[str] = field(default_factory=set)  # other one-off set-ups already made
    recipe: str = ""
    current: str = ""
    # A retried or resumed flow: its test-data account may exist from the earlier attempt.
    retry: bool = False

    def url(self, path: str) -> str:
        return self.base_url.rstrip("/") + path

    @contextlib.asynccontextmanager
    async def step(self, name: str):
        self.current = name
        yield


@dataclass(frozen=True)
class Recipe:
    name: str
    run: Callable[[Setup, str | None], Awaitable[None]]
    summary: str  # one line for the planner
    arg: str | None = None  # name of the argument, e.g. "product"; None: takes none
    # Free-text preconditions that describe what this recipe does (the planner must use it).
    covers: tuple[str, ...] = ()


CALL = re.compile(r"^([a-z][a-z0-9_]*)(?:\((.*)\))?$")


def recipes_for(target: str) -> dict[str, Recipe]:
    try:
        module = importlib.import_module(f"web_qa_agent.recipes.{target}")
    except ModuleNotFoundError:
        return {}
    return {recipe.name: recipe for recipe in module.RECIPES}


def parse(text: str) -> tuple[str, str | None] | None:
    """ "item_in_basket(Speckled Mug)" -> ("item_in_basket", "Speckled Mug"); None for text
    that is not written as a recipe call."""
    match = CALL.match(text.strip())
    if not match:
        return None
    arg = match.group(2)
    return match.group(1), (arg.strip().strip("\"'") if arg is not None else None)


def split(target: str, preconditions: list[str]) -> tuple[list[tuple[str, str | None]], list[str]]:
    """Recipe calls, in order, and the free-text preconditions."""
    known, calls, free = recipes_for(target), [], []
    for text in preconditions:
        parsed = parse(text)
        if parsed and parsed[0] in known:
            calls.append(parsed)
        else:
            free.append(text)
    return calls, free


def problems_with(target: str, preconditions: list[str]) -> list[str]:
    """Why a flow's preconditions are invalid (for the planner's repair round)."""
    known, problems = recipes_for(target), []
    for text in preconditions:
        parsed = parse(text)
        if parsed is not None:
            name, arg = parsed
            recipe = known.get(name)
            if recipe is None:
                problems.append(f"'{text}' is not a recipe; known: {', '.join(sorted(known))}")
            elif recipe.arg and not arg:
                problems.append(f"{name} needs an argument: {name}(<{recipe.arg}>)")
            elif not recipe.arg and arg:
                problems.append(f"{name} takes no argument")
            continue
        if re.search(r"\b(not|no|without|guest|signed out|logged out)\b", text, re.I):
            continue  # "not signed in" is free text, not a recipe
        for recipe in known.values():
            if any(re.search(pattern, text, re.IGNORECASE) for pattern in recipe.covers):
                usage = f"{recipe.name}(<{recipe.arg}>)" if recipe.arg else recipe.name
                problems.append(f"'{text}' is what recipe {usage} does: use the recipe")
                break
    return problems


@dataclass
class SetupResult:
    ok: bool
    state: list[str]
    start_path: str = "/"
    failure: dict | None = None  # recipe, step, message, screenshot


async def run_recipes(
    page: Page,
    target: str,
    base_url: str,
    data: "TestData",
    calls: list[tuple[str, str | None]],
    evidence_dir: Path | None = None,
    tracing=None,
    retry: bool = False,
) -> SetupResult:
    known = recipes_for(target)
    setup = Setup(page, base_url, data, retry=retry)
    for name, arg in calls:
        setup.recipe, setup.current = name, "start"
        label = f"{name}({arg})" if arg else name
        if tracing:
            await tracing.group(f"setup: {label}")
        try:
            await known[name].run(setup, arg)
        except Exception as error:  # noqa: BLE001 - any failure of a scripted set-up
            failure = {
                "recipe": label,
                "step": setup.current,
                "message": " ".join(str(error).split())[:400],
            }
            if evidence_dir:
                shot = evidence_dir / "setup-failed.png"
                evidence_dir.mkdir(parents=True, exist_ok=True)
                with contextlib.suppress(Exception):
                    await page.screenshot(path=shot, full_page=True)
                    failure["screenshot"] = shot.name
            return SetupResult(False, setup.state, setup.start_path, failure)
        finally:
            if tracing:
                await tracing.group_end()
    return SetupResult(True, setup.state, setup.start_path)


def describe(target: str) -> str:
    """The recipe list for the planner prompt."""
    lines = []
    for recipe in recipes_for(target).values():
        usage = f"{recipe.name}(<{recipe.arg}>)" if recipe.arg else recipe.name
        lines.append(f"- {usage}: {recipe.summary}")
    return "\n".join(lines)
