from pathlib import Path

import yaml
from pydantic import BaseModel


class Story(BaseModel):
    id: str
    title: str
    story: str
    acceptance_criteria: list[str]
    target: str = ""  # folder name under stories/, e.g. buggy_shop


class Flow(BaseModel):
    """A part of a story that can run on its own with its own fresh user."""

    id: str  # stable, e.g. "S07-F2"
    story_id: str
    criteria: list[int]  # numbers of the story's acceptance criteria this flow checks
    preconditions: list[str] = []
    instruction: str


def load_story(path: Path) -> Story:
    data = yaml.safe_load(Path(path).read_text())
    return Story(**data, target=Path(path).parent.name)
