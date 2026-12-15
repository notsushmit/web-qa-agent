"""The helper compiled tests call for every targeted step.

    h.locator("step-07", page.get_by_role("button", name="Add to basket", exact=True))

HEAL=off: returns the locator untouched (plain Playwright).
HEAL=record: returns it untouched and records the element's fingerprint (used by the compiler).
HEAL=on (default): returns it untouched when it matches exactly one element; otherwise tries to
heal (see web_qa_agent.heal.ladder) and records the attempt.
"""

import json
import os
from pathlib import Path

from playwright.sync_api import Locator, Page


class Healer:
    def __init__(self, page: Page, sidecar_path: Path, output_dir: Path | None = None):
        self.page = page
        self.sidecar_path = sidecar_path
        self.sidecar = json.loads(sidecar_path.read_text()) if sidecar_path.exists() else {}
        self.mode = os.environ.get("HEAL", "on").lower()
        self.output_dir = output_dir
        self.heals: list[dict] = []
        self.llm_calls = 0
        self.fingerprints: dict[str, dict] = {}

    @classmethod
    def for_test(cls, page: Page, test_file: Path, output_dir: Path | None = None) -> "Healer":
        story_id = test_file.stem.removeprefix("test_")
        return cls(page, test_file.with_name(f"{story_id}.locators.json"), output_dir)

    def step(self, step_id: str) -> dict:
        return self.sidecar.get("steps", {}).get(step_id, {})

    def locator(self, step_id: str, locator: Locator) -> Locator:
        if self.mode == "off":
            return locator
        if self.mode == "record":
            from web_qa_agent.heal.fingerprint import fingerprint

            locator.first.wait_for(state="attached")
            self.fingerprints[step_id] = fingerprint(locator, self.step(step_id))
            return locator
        from web_qa_agent.heal.ladder import resolve

        return resolve(self, step_id, locator)

    def finish(self, failed: bool) -> None:
        if self.mode == "record" and self.fingerprints and not failed:
            steps = self.sidecar.setdefault("steps", {})
            for step_id, print_ in self.fingerprints.items():
                steps.setdefault(step_id, {})["fingerprint"] = print_
            self.sidecar_path.write_text(
                json.dumps(self.sidecar, indent=1, ensure_ascii=False) + "\n"
            )
        if self.heals and self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            for heal in self.heals:
                if failed and heal["outcome"] == "healed":
                    heal["outcome"] = "healed, then failed"
            report = {
                "test_file": str(
                    self.sidecar_path.with_name(f"test_{self.sidecar_path.name.split('.')[0]}.py")
                ),
                "sidecar": str(self.sidecar_path),
                "heals": self.heals,
            }
            (self.output_dir / "heals.json").write_text(json.dumps(report, indent=1) + "\n")
