"""Compiler clean-up and code generation, without a browser."""

import json

import pytest

from web_qa_agent.compile.cleanup import clean
from web_qa_agent.compile.render import Renderer, url_regex
from web_qa_agent.compile.source import NotCompilable, RunSource, Step, load_source, pick_for_all
from web_qa_agent.worker.story import load_story
from web_qa_agent.worker.testdata import make_test_data

STORY = "stories/buggy_shop/S07-checkout-validation.yaml"
BUTTON = {"role": "button", "name": "Place order", "exact": True, "within": None}


def step(index, kind, status="ok", locator=None, before="/", after="/", **action):
    return Step(index, {"kind": kind, **action}, status, locator, before, after)


def source(steps):

    from web_qa_agent.llm.config import ROOT

    return RunSource(ROOT / STORY, load_story(ROOT / STORY), "NONE", "0", "pass", steps, "test")


def test_cleanup_drops_failures_dones_and_superseded_gotos_but_never_checks():
    steps = [
        step(1, "goto", url="/shop"),
        step(2, "goto", url="/"),
        step(3, "click", "locator_error", BUTTON),
        step(4, "click", locator=BUTTON),
        step(5, "click", locator=BUTTON),
        step(6, "expect_text", text="Please correct", criterion=1),
        step(7, "expect_text", text="Please correct", criterion=1),
        step(8, "done"),
        step(9, "goto", url="/basket"),
        step(10, "expect_url", url="/basket", criterion=1),
        step(11, "done"),
    ]
    cleaned = clean(steps)
    assert [s.index for s in cleaned.steps] == [2, 4, 5, 6, 7, 9, 10]
    assert cleaned.duplicates == [5]  # 7 repeats 6, but checks are never dropped
    assert "dropped step 1: goto superseded by step 2" in cleaned.log
    assert "dropped step 3: locator_error (click)" in cleaned.log


def test_rendered_test_uses_test_data_waits_and_criterion_comments():
    data = make_test_data("S07")
    textbox = {"role": "textbox", "name": "Email address", "exact": True, "within": None}
    steps = [
        step(1, "fill", locator=textbox, value=data.email),
        step(2, "fill", locator=textbox, value=f"{data.email_local}+x@example.com"),
        step(3, "click", locator=BUTTON, before="/checkout", after="/orders/12"),
        step(
            4,
            "expect_value",
            locator={**textbox, "name": "Full name"},
            value=data.name,
            criterion=4,
        ),
        step(5, "expect_text", text="Please correct", negate=True, criterion=4),
        step(
            6,
            "expect_visible",
            locator={"role": "link", "name": "Next", "exact": True, "within": None},
            negate=True,
            criterion=2,
        ),
        step(7, "press", key="Enter"),
    ]
    renderer = Renderer(source(steps))
    code = renderer.render(steps, ["dropped step 9: goto superseded by step 10"], {})
    assert ".fill(data.email)" in code
    assert '.fill(f"{data.email_local}+x@example.com")' in code
    assert 'page.wait_for_url(re.compile(r"/orders/\\d+$"))' in code
    assert "# 4. Whatever I already typed correctly is still filled in after an error." in code
    assert ".to_have_value(data.name)" in code
    assert 'expect(page.locator("body")).not_to_contain_text("Please correct")' in code
    assert (
        'expect(page.get_by_role("link", name="Next", exact=True).filter(visible=True))'
        ".to_have_count(0)"
    ) in code
    assert 'page.keyboard.press("Enter")' in code
    assert "- dropped step 9: goto superseded by step 10" in code
    assert "data: TestData" in code and "step 1" not in code.split('"""')[2]
    sidecar = renderer.sidecar_json()["steps"]
    assert sidecar["step-04"]["assertion"] is True and sidecar["step-01"]["assertion"] is False
    assert sidecar["step-05"]["weak"] == ["page-wide text check (no target)"]
    assert "step-06" not in sidecar  # absence checks are never healed
    compile(code, "generated", "exec")


def test_weak_locators_are_marked_in_the_sidecar():
    steps = [
        step(
            1,
            "fill",
            locator={
                "role": "textbox",
                "name": "",
                "exact": True,
                "within": None,
                "role_only": True,
            },
            value="apple",
        ),
        step(
            2,
            "click",
            locator={
                "role": "link",
                "name": "Mug",
                "exact": True,
                "within": {"role": "listitem", "has_text": "Mug"},
            },
        ),
    ]
    renderer = Renderer(source(steps))
    code = renderer.render(steps, [], {})
    assert 'page.get_by_role("textbox")).fill("apple")' in code
    assert 'page.get_by_role("listitem").filter(has_text="Mug").get_by_role("link"' in code
    weak = {k: v["weak"] for k, v in renderer.sidecar_json()["steps"].items()}
    assert weak == {
        "step-01": ["role only, no accessible name"],
        "step-02": ["container picked by text inside it"],
    }


def test_url_patterns_stay_readable():
    assert url_regex("/products/speckled-mug", True) == 're.compile(r"/products/speckled-mug$")'
    assert url_regex("/search?q=baker%27s", True) == 're.compile(r"/search\\?q=baker%27s$")'
    assert url_regex("/orders/12/edit", False) == 're.compile(r"/orders/\\d+/edit")'
    assert url_regex("/orders/WF-482913", True) == 're.compile(r"/orders/WF-\\d+$")'


def test_only_passing_runs_compile_and_all_picks_one_clean_source_per_story(tmp_path):
    from web_qa_agent.llm.config import ROOT

    with pytest.raises(NotCompilable, match="only passing runs"):
        load_source(ROOT / "tests/cassettes/buggy_shop/S04-none.recorded.json")
    chosen, skipped = pick_for_all(sorted((ROOT / "tests/cassettes").glob("*/*.recorded.json")))
    names = [p.name for p in chosen]
    assert names == [
        "J01-none.recorded.json",
        "S02-none.recorded.json",
        "S04-C01+C05.recorded.json",
        "S05-none.recorded.json",
        "S07-none.recorded.json",
    ]
    assert any("S07-B02" in line for line in skipped)
    assert (
        json.loads((ROOT / "tests/cassettes/buggy_shop/S07-B02.recorded.json").read_text())[
            "verdict"
        ]
        == "pass"
    )
