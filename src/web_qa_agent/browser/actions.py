"""The only thing the model may output: one action, aimed at elements by role and name."""

import typing
from typing import Literal

from playwright.async_api import Page
from pydantic import BaseModel, Field, model_validator

ROLES: tuple[str, ...] = typing.get_args(typing.get_type_hints(Page.get_by_role)["role"])
Role = Literal[ROLES]  # type: ignore[valid-type]

Kind = Literal[
    "click",
    "fill",
    "select",
    "check",
    "press",
    "goto",
    "expect_visible",
    "expect_text",
    "expect_value",
    "expect_url",
    "done",
]
EXPECTATIONS = ("expect_visible", "expect_text", "expect_value", "expect_url")
NEEDS_TARGET = ("click", "fill", "select", "check", "expect_visible", "expect_value")


class Target(BaseModel):
    role: Role
    name: str = Field(
        max_length=200, description='Accessible name as shown in the snapshot; "" if it has none'
    )
    exact: bool = Field(True, description="false to match part of the name")


class Within(BaseModel):
    """A container that narrows the search, such as the list item or row holding the element."""

    role: Role
    name: str | None = Field(None, max_length=200, description="The container's accessible name")
    has_text: str | None = Field(
        None, max_length=200, description="Text inside the container, such as a product name"
    )

    @model_validator(mode="after")
    def _needs_something_to_match(self) -> "Within":
        if not self.name and not self.has_text:
            raise ValueError("within needs name or has_text")
        return self

    def describe(self) -> str:
        parts = [self.role]
        if self.name:
            parts.append(f'"{self.name}"')
        if self.has_text:
            parts.append(f'containing "{self.has_text}"')
        return " ".join(parts)


class Action(BaseModel):
    kind: Kind
    reason: str = Field("", max_length=300, description="One short sentence: why this step")
    target: Target | None = None
    within: Within | None = None
    value: str | None = Field(
        None,
        max_length=500,
        description="fill: text to type; select: option; expect_value: value the field must hold",
    )
    checked: bool = Field(True, description="check: true to tick, false to untick")
    key: str | None = Field(None, max_length=40, description="press: key name such as Enter")
    url: str | None = Field(None, max_length=500, description="goto: path; expect_url: part of URL")
    text: str | None = Field(None, max_length=300, description="expect_text: text to find")
    negate: bool = Field(False, description="expect_*: true to require the opposite")
    criterion: int | None = Field(None, ge=1, description="expect_*: acceptance criterion number")
    claimed_bug: str | None = Field(None, max_length=500, description="done: bug noticed, if any")

    @model_validator(mode="after")
    def _fields_fit_kind(self) -> "Action":
        problems = []
        if self.kind in NEEDS_TARGET and self.target is None:
            problems.append(f"{self.kind} needs target")
        if self.kind in ("fill", "select", "expect_value") and self.value is None:
            problems.append(f"{self.kind} needs value")
        if self.kind == "press" and not self.key:
            problems.append("press needs key")
        if self.kind in ("goto", "expect_url") and not self.url:
            problems.append(f"{self.kind} needs url")
        if self.kind == "expect_text" and not self.text:
            problems.append("expect_text needs text")
        if self.within and not self.target:
            problems.append("within only applies together with target")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def describe(self) -> str:
        """One line, used for short history entries."""
        parts = [self.kind]
        if self.target:
            parts.append(f'{self.target.role} "{self.target.name}"')
        if self.within:
            parts.append(f"in {self.within.describe()}")
        for label in ("value", "key", "url", "text"):
            if getattr(self, label) is not None:
                parts.append(f"{label}={getattr(self, label)!r}")
        if self.negate:
            parts.append("negated")
        if self.criterion:
            parts.append(f"[criterion {self.criterion}]")
        return " ".join(parts)
