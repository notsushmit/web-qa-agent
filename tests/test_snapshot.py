from web_qa_agent.browser.actions import Action
from web_qa_agent.browser.snapshot import trim_snapshot

LISTING = "\n".join(
    ["- main:", '  - heading "Shop all" [level=1]', "  - list:"]
    + [
        line
        for n in range(30)
        for line in (
            "    - listitem:",
            f'      - heading "Product {n}" [level=3]:',
            f'        - link "Product {n}":',
            f"          - /url: /products/p{n}",
            f"      - paragraph: £{n}.00 " + "a long description " * 3,
        )
    ]
    + ['  - button "Load more"']
)


def test_link_targets_are_dropped_and_long_text_shortened():
    result = trim_snapshot('- link "Home":\n  - /url: /\n- text: ' + "x" * 400, 10_000)
    assert result.text.splitlines() == ['- link "Home"', "- text: " + "x" * 94 + "…"]


def test_small_snapshots_keep_every_list_item():
    result = trim_snapshot(LISTING, 10_000)
    assert "Product 29" in result.text and not result.steps


def test_long_lists_collapse_to_fit_and_report_tokens():
    result = trim_snapshot(LISTING, 500)
    assert result.tokens <= 500 < result.original_tokens
    assert "Product 0" in result.text and "Product 29" not in result.text
    assert "more listitem not shown" in result.text
    assert 'button "Load more"' in result.text  # interactive elements after the list survive
    assert 'heading "Shop all"' in result.text


def test_plain_text_goes_before_interactive_elements():
    result = trim_snapshot(LISTING, 200)
    assert result.tokens <= 200
    assert 'link "Product 0"' in result.text


def test_hard_limit_is_always_respected():
    huge = "\n".join(f'- button "Button number {n}"' for n in range(2000))
    result = trim_snapshot(huge, 300)
    assert result.tokens <= 300 and "more lines not shown" in result.text


def test_action_schema_requires_the_fields_each_kind_needs():
    import pytest
    from pydantic import ValidationError

    Action(kind="click", target={"role": "button", "name": "Search"})
    Action(kind="expect_text", text="Nothing found", criterion=4)
    for bad in (
        {"kind": "click"},
        {"kind": "fill", "target": {"role": "textbox", "name": "Email"}},
        {"kind": "goto"},
        {"kind": "click", "target": {"role": "not-a-role", "name": "x"}},
        {"kind": "click", "target": {"role": "button", "name": "x"}, "css": "#id"},
    ):
        if "css" in bad:
            assert "css" not in Action(**bad).model_dump()
            continue
        with pytest.raises(ValidationError):
            Action(**bad)
