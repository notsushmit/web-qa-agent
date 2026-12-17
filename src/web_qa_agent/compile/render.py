"""Turns cleaned steps into a readable pytest-playwright test and its locator sidecar."""

import json
import re
import textwrap
import tomllib

from web_qa_agent.compile.source import RunSource, Step
from web_qa_agent.llm.config import ROOT
from web_qa_agent.worker.testdata import make_test_data, value_template


def py_str(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def locator_code(locator: dict) -> str:
    within = locator.get("within")
    code = "page"
    if within:
        code += f".get_by_role({py_str(within['role'])}"
        if within.get("name"):
            code += f", name={py_str(within['name'])}"
        code += ")"
        if within.get("has_text"):
            code += f".filter(has_text={py_str(within['has_text'])})"
    if locator.get("name"):
        exact = locator.get("exact", True)
        code += (
            f".get_by_role({py_str(locator['role'])}, name={py_str(locator['name'])}, "
            f"exact={exact})"
        )
    else:
        code += f".get_by_role({py_str(locator['role'])})"
    return code


def escape(text: str) -> str:
    """Escape only real regex characters, so patterns stay readable."""
    return re.sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", text)


def url_regex(path: str, anchor: bool) -> str:
    """A raw-string regex for a recorded path. Numeric path segments, and order numbers such as
    WF-123456, differ between runs, so they match any number."""
    escaped = re.sub(r"(?<=/)(WF-)?\d+(?=/|$|\\\?|#)", r"\1\\d+", escape(path))
    pattern = escaped + ("$" if anchor else "")
    if '"' in pattern:
        return f"re.compile({py_str(pattern)})"
    return f're.compile(r"{pattern}")'


def overrides(story_id: str) -> dict:
    """Notes from config/compile.toml for one story (test name, weak-test explanation)."""
    with open(ROOT / "config" / "compile.toml", "rb") as handle:
        return tomllib.load(handle).get(story_id, {})


class Renderer:
    def __init__(self, source: RunSource, repro: bool = False, point_step: int | None = None):
        self.source = source
        self.repro = repro  # throwaway reproduction script: marks each step it reaches
        # In a reproduction, checks before the failing one go through soft(): fatal on the
        # target, recorded but not fatal on the baseline (see graph.reproduce).
        self.point_step = point_step
        self.notes = {} if repro else overrides(source.story.id)
        self.data = make_test_data(source.data_key or source.story.id, source.seed)
        self.criteria = source.story.acceptance_criteria
        self.sidecar: dict[str, dict] = {}

    def value(self, text: str) -> str:
        template = value_template(text, self.data)
        if template is None:
            return py_str(text)
        exact = re.fullmatch(r"\{(\w+)\}", template)
        if exact:
            return f"data.{exact.group(1)}"
        body = re.sub(r"(?<!\{)\{(\w+)\}(?!\})", r"{data.\1}", template)
        return "f" + py_str(body)

    def target(self, step: Step, assertion: bool) -> str:
        step_id = f"step-{step.index:02d}"
        locator = step.locator
        weak = []
        if locator.get("role_only") or not locator.get("name"):
            weak.append("role only, no accessible name")
        if (locator.get("within") or {}).get("has_text"):
            weak.append("container picked by text inside it")
        self.sidecar[step_id] = {
            "kind": step.action["kind"],
            "assertion": assertion,
            "locator": locator,
            "weak": weak,
            "fingerprint": None,
        }
        return f"h.locator({py_str(step_id)}, {locator_code(locator)})"

    def step_lines(self, step: Step, kept_duplicate: str | None) -> list[str]:
        action, kind = step.action, step.action["kind"]
        lines: list[str] = []
        if kept_duplicate:
            lines.append(f"# {kept_duplicate}")
        negate = action.get("negate", False)
        if self.repro:
            lines.append(f"reached({step.index})")
        if kind == "goto" and self.repro:
            lines.append(f"go({py_str(action['url'])})")  # typed by the agent: its 404 is not
        elif kind == "goto":
            lines.append(f"page.goto(target_url + {py_str(action['url'])})")
        elif kind == "press" and not step.locator:
            lines.append(f"page.keyboard.press({py_str(action['key'])})")
        elif kind == "expect_url":
            verb = "not_to_have_url" if negate else "to_have_url"
            lines.append(f"expect(page).{verb}({url_regex(action['url'], anchor=False)})")
        elif kind == "expect_text" and not step.locator:
            step_id = f"step-{step.index:02d}"
            self.sidecar[step_id] = {
                "kind": kind,
                "assertion": True,
                "locator": None,
                "weak": ["page-wide text check (no target)"],
                "fingerprint": None,
            }
            verb = "not_to_contain_text" if negate else "to_contain_text"
            lines.append(f'expect(page.locator("body")).{verb}({self.value(action["text"])})')
        elif kind == "expect_visible" and negate:
            # Absence checks are never healed: use the recorded locator as is.
            lines.append(
                f"expect({locator_code(step.locator)}.filter(visible=True)).to_have_count(0)"
            )
        elif kind.startswith("expect"):
            target = self.target(step, assertion=True)
            if kind == "expect_visible":
                lines.append(f"expect({target}).to_be_visible()")
            elif kind == "expect_text":
                verb = "not_to_contain_text" if negate else "to_contain_text"
                lines.append(f"expect({target}).{verb}({self.value(action['text'])})")
            elif kind == "expect_value":
                verb = "not_to_have_value" if negate else "to_have_value"
                lines.append(f"expect({target}).{verb}({self.value(action['value'])})")
        else:
            target = self.target(step, assertion=False)
            if kind == "click":
                lines.append(f"{target}.click()")
            elif kind == "fill":
                lines.append(f"{target}.fill({self.value(action['value'])})")
            elif kind == "select":
                lines.append(f"{target}.select_option(label={self.value(action['value'])})")
            elif kind == "check":
                lines.append(f"{target}.set_checked({action.get('checked', True)})")
            elif kind == "press":
                lines.append(f"{target}.press({py_str(action['key'])})")
        if self.repro and kind.startswith("expect") and step.index != self.point_step:
            lines = [
                f"soft({step.index}, lambda: {lines[-1]})" if i == len(lines) - 1 else x
                for i, x in enumerate(lines)
            ]
        if not kind.startswith("expect") and step.path_after != step.path_before:
            lines.append(f"page.wait_for_url({url_regex(step.path_after, anchor=True)})")
        return lines

    def criterion_comment(self, number: int) -> list[str]:
        text = self.criteria[number - 1] if 0 < number <= len(self.criteria) else ""
        wrapped = textwrap.wrap(f"{number}. {' '.join(text.split())}", 92)
        return [f"# {line}" for line in wrapped]

    def render(self, steps: list[Step], log: list[str], kept: dict[int, str]) -> str:
        story = self.source.story
        name = re.sub(r"[^a-z0-9]+", "_", f"{story.id} {story.title}".lower()).strip("_")
        header = [
            f'"""{story.id}: {story.title}',
            "",
            f"Compiled from a passing agent run: {self.source.origin}",
            f"Story: {self.source.story_path.relative_to(self.source.story_path.parents[2])}"
            f"; recorded with bug flags: {self.source.bug_flags.lower()}.",
            "Locators go through h.locator(...), which only steps in when a locator stops",
            "matching exactly one element (see web_qa_agent.heal). With HEAL=off this is plain",
            "Playwright.",
        ]
        if self.notes.get("weak"):
            header += ["", *self.notes["weak"].strip().splitlines()]
        if log:
            header += ["", "Clean-up applied when compiling:"] + [f"- {line}" for line in log]
        header.append('"""')
        # A reproduction starts where the flow's precondition recipes left the agent.
        body: list[str] = [
            "page.goto(target_url + start_path)" if self.repro else 'page.goto(target_url + "/")'
        ]
        last_criterion = None
        for step in steps:
            criterion = step.action.get("criterion")
            is_check = step.action["kind"].startswith("expect")
            if is_check and criterion and criterion != last_criterion:
                body += ["", *self.criterion_comment(criterion)]
                last_criterion = criterion
            elif not is_check and last_criterion is not None:
                body.append("")
                last_criterion = None
            body += self.step_lines(step, kept.get(step.index))
        uses_re = any("re.compile" in line for line in body)
        uses_data = any("data." in line for line in body)
        params = ["page: Page", "target_url: str", "h: Healer"] + (
            ["data: TestData"] if uses_data else []
        )
        if self.repro:
            params += ["reached", "go", "start_path", "soft"]
        imports = (["import re", ""] if uses_re else []) + [
            "import pytest",
            "from playwright.sync_api import Page, expect",
            "",
            "from web_qa_agent.heal import Healer",
        ]
        if uses_data:
            imports.append("from web_qa_agent.worker.testdata import TestData")
        lines = [*header, "", *imports, "", "pytestmark = pytest.mark.compiled", "", ""]
        test_name = "test_repro" if self.repro else self.notes.get("test_name") or f"test_{name}"
        lines.append(f"def {test_name}({', '.join(params)}) -> None:")
        lines += [f"    {line}" if line else "" for line in body]
        return "\n".join(lines) + "\n"

    def sidecar_json(self) -> dict:
        return {
            "story": self.source.story.id,
            "source": self.source.origin,
            "bug_flags": self.source.bug_flags,
            "weak_test": " ".join(self.notes["weak"].split()) if self.notes.get("weak") else None,
            "steps": dict(sorted(self.sidecar.items())),
        }
