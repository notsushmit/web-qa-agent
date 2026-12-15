"""Scripted actions against buggy-shop with BUG_FLAGS=none. No LLM. Needs `make up`."""

import pytest

from web_qa_agent.browser import Action

pytestmark = pytest.mark.e2e


def act(**fields) -> Action:
    return Action(**fields)


def test_click_fill_press_and_expectations(run):
    async def body(page, ex, obs):
        steps = [
            await ex.execute(act(kind="click", target={"role": "link", "name": "Shop all"})),
            await ex.execute(
                act(
                    kind="fill",
                    target={"role": "searchbox", "name": "Search products"},
                    value="mug",
                )
            ),
            await ex.execute(
                act(
                    kind="press",
                    target={"role": "searchbox", "name": "Search products"},
                    key="Enter",
                )
            ),
            await ex.execute(act(kind="expect_url", url="/search?q=mug", criterion=1)),
            await ex.execute(
                act(
                    kind="expect_visible",
                    target={"role": "link", "name": "Speckled Mug"},
                    criterion=1,
                )
            ),
            await ex.execute(
                act(
                    kind="expect_text",
                    target={"role": "heading", "name": "Results", "exact": False},
                    text="mug",
                )
            ),
            await ex.execute(act(kind="expect_text", text="1 found")),
        ]
        return steps

    steps = run(body)
    assert [s.status for s in steps] == ["ok"] * 7, [s.message for s in steps]
    assert steps[0].url_before.endswith("/") and steps[0].url_after.endswith("/products")
    assert steps[1].code == (
        'page.get_by_role("searchbox", name="Search products", exact=True).fill("mug")'
    )
    assert steps[1].locator == {
        "role": "searchbox",
        "name": "Search products",
        "exact": True,
        "within": None,
    }
    assert steps[4].code.startswith('expect(page.get_by_role("link", name="Speckled Mug"')
    assert all(s.duration_ms >= 0 for s in steps)


def test_failed_expectations_are_failures_not_errors(run):
    async def body(page, ex, obs):
        return [
            await ex.execute(
                act(
                    kind="expect_text",
                    target={"role": "heading", "name": "Useful things, well made"},
                    text="Useless",
                )
            ),
            await ex.execute(
                act(kind="expect_visible", target={"role": "link", "name": "Gift cards"})
            ),
            await ex.execute(act(kind="expect_url", url="/checkout")),
        ]

    steps = run(body)
    assert [s.status for s in steps] == ["failed"] * 3
    assert "Useless" in steps[0].message


def test_negated_expectation(run):
    async def body(page, ex, obs):
        await page.goto(page.url + "products?page=4")
        return [
            await ex.execute(
                act(kind="expect_visible", target={"role": "link", "name": "Next"}, negate=True)
            ),
            await ex.execute(
                act(kind="expect_visible", target={"role": "link", "name": "Previous"}, negate=True)
            ),
        ]

    steps = run(body)
    assert [s.status for s in steps] == ["ok", "failed"]
    assert steps[0].code.endswith(".filter(visible=True)).to_have_count(0)")


def test_ambiguous_target_lists_candidates_and_within_resolves_it(run):
    async def body(page, ex, obs):
        await page.goto(page.url + "products")
        ambiguous = await ex.execute(act(kind="click", target={"role": "link", "name": "Kitchen"}))
        scoped = await ex.execute(
            act(
                kind="click",
                target={"role": "link", "name": "Kitchen"},
                within={"role": "navigation", "name": "Footer"},
            )
        )
        by_text = await ex.execute(
            act(
                kind="click",
                target={"role": "link", "name": "Cast Iron Skillet"},
                within={"role": "listitem", "has_text": "Cast Iron Skillet"},
            )
        )
        return ambiguous, scoped, by_text

    ambiguous, scoped, by_text = run(body)
    assert ambiguous.status == "locator_error" and "2 elements match" in ambiguous.message
    assert any("navigation" in c for c in ambiguous.candidates)
    assert (
        any('"Footer"' in c or "Footer" in c for c in ambiguous.candidates)
        or len(ambiguous.candidates) == 2
    )
    assert scoped.status == "ok" and scoped.url_after.endswith("category=Kitchen")
    assert scoped.locator["within"] == {"role": "navigation", "name": "Footer"}
    assert scoped.code.startswith('page.get_by_role("navigation", name="Footer").get_by_role(')
    assert by_text.status == "ok", by_text.message
    assert by_text.locator["within"] == {"role": "listitem", "has_text": "Cast Iron Skillet"}
    assert by_text.code.startswith(
        'page.get_by_role("listitem").filter(has_text="Cast Iron Skillet").get_by_role("link"'
    )


def test_missing_target_lists_similar_elements(run):
    async def body(page, ex, obs):
        return await ex.execute(
            act(kind="click", target={"role": "button", "name": "Checkout now"})
        )

    step = run(body)
    assert step.status == "locator_error" and "no button" in step.message
    assert any('button "Search"' in c for c in step.candidates)


def test_select_and_check(run):
    async def body(page, ex, obs):
        await page.set_content(
            "<label for=s>Size</label><select id=s><option>Small</option><option>Large</option>"
            "</select><label><input type=checkbox> Gift wrap</label>"
            "<fieldset><legend>Delivery</legend><label><input type=radio name=m> Express</label>"
            "</fieldset>"
        )
        steps = [
            await ex.execute(
                act(kind="select", target={"role": "combobox", "name": "Size"}, value="Large")
            ),
            await ex.execute(act(kind="check", target={"role": "checkbox", "name": "Gift wrap"})),
            await ex.execute(
                act(
                    kind="check",
                    target={"role": "radio", "name": "Express"},
                    within={"role": "group", "name": "Delivery"},
                )
            ),
        ]
        values = await page.evaluate(
            "[document.querySelector('select').value, document.querySelector('input').checked,"
            " document.querySelector('[type=radio]').checked]"
        )
        return steps, values

    steps, values = run(body)
    assert [s.status for s in steps] == ["ok"] * 3, [s.message for s in steps]
    assert values == ["Large", True, True]


def test_navigation_is_held_to_the_target_origin(run):
    async def body(page, ex, obs):
        external = await ex.execute(act(kind="goto", url="https://example.com/"))
        internal = await ex.execute(act(kind="goto", url="/delivery"))
        await page.evaluate(
            "document.body.insertAdjacentHTML('beforeend', '<a href=\"https://example.org/x\">Away</a>')"
        )
        clicked = await ex.execute(act(kind="click", target={"role": "link", "name": "Away"}))
        return external, internal, clicked, page.url

    external, internal, clicked, url = run(body)
    assert external.status == "blocked"
    assert internal.status == "ok" and internal.code == 'page.goto(BASE_URL + "/delivery")'
    assert clicked.status == "blocked" and url.endswith("/delivery")


def test_observation_reports_trimmed_snapshot_and_app_errors(run):
    async def body(page, ex, obs):
        first = await obs.observe()
        await ex.execute(act(kind="goto", url="/products/not-a-product"))
        second = await obs.observe()
        await page.goto(page.url.rsplit("/", 2)[0] + "/products")
        tight = await obs.observe()
        return first, second, tight

    first, second, tight = run(body)
    assert (
        first.title == "Homeware · Wrenfield"
        and 'heading "Useful things, well made"' in first.snapshot
    )
    assert "/url:" not in first.snapshot and first.snapshot_tokens < first.original_tokens
    assert second.http_app_errors() == [f"HTTP 404 on navigation to {second.url}"]
    assert first.http_app_errors() == [] and tight.http_app_errors() == []


def test_snapshot_budget_is_applied_to_real_pages(run):
    async def body(page, ex, obs):
        await page.goto(page.url + "products")
        return await obs.observe()

    observation = run(lambda page, ex, obs: body(page, ex, type(obs)(page, 250)))
    assert observation.snapshot_tokens <= 250 < observation.original_tokens
    assert 'link "Basket (0)"' in observation.snapshot or "not shown" in observation.snapshot


def test_role_only_locators_are_marked_weak(run):
    async def body(page, ex, obs):
        await page.set_content("<input aria-label=''><button>Go</button>")
        return await ex.execute(act(kind="fill", target={"role": "textbox", "name": ""}, value="x"))

    step = run(body)
    assert step.status == "ok" and step.locator["role_only"] is True
    assert step.code == 'page.get_by_role("textbox").fill("x")'


def test_within_needs_name_or_text():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="name or has_text"):
        act(kind="click", target={"role": "link", "name": "x"}, within={"role": "listitem"})


def test_expect_value_checks_what_a_field_holds(run):
    async def body(page, ex, obs):
        box = {"role": "searchbox", "name": "Search products"}
        return [
            await ex.execute(act(kind="fill", target=box, value="mug")),
            await ex.execute(act(kind="expect_value", target=box, value="mug", criterion=1)),
            await ex.execute(act(kind="expect_value", target=box, value="cup", negate=True)),
            await ex.execute(act(kind="expect_value", target=box, value="cup")),
            await ex.execute(
                act(kind="expect_value", target={"role": "textbox", "name": "Nope"}, value="x")
            ),
        ]

    steps = run(body)
    assert [s.status for s in steps] == ["ok", "ok", "ok", "failed", "locator_error"]
    assert steps[1].code == (
        'expect(page.get_by_role("searchbox", name="Search products", exact=True))'
        '.to_have_value("mug")'
    )
    assert steps[2].code.endswith('.not_to_have_value("cup")')
    assert "cup" in steps[3].message


def test_expect_value_needs_target_and_value():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="expect_value needs"):
        act(kind="expect_value", value="x")
    with pytest.raises(ValidationError, match="expect_value needs value"):
        act(kind="expect_value", target={"role": "textbox", "name": "Email"})


def test_target_can_drop_known_transient_lines(run):
    async def body(page, ex, obs):
        await page.set_content(
            "<h1>Shop</h1><div>Language has been changed to English</div>"
            "<button>Force page reload</button><button>Force page reload now</button>"
        )
        observer = type(obs)(
            page, 3500, ["^- text: Language has been changed to ", '^- button "Force page reload"$']
        )
        return await observer.observe()

    observation = run(body)
    assert "Language has been changed" not in observation.snapshot
    assert 'button "Force page reload now"' in observation.snapshot
    assert 'button "Force page reload"\n' not in observation.snapshot + "\n"


def test_add_to_basket_feedback_reaches_the_observation(run):
    """Root-cause check for the S04 double add: the model must be able to see its click worked."""
    from web_qa_agent.worker.settings import target_settings

    async def body(page, ex, obs):
        observer = type(obs)(
            page, 3500, target_settings("buggy_shop").get("ignore_snapshot_lines", ())
        )
        await page.goto(page.url + "products/cast-iron-skillet")
        before = await observer.observe()
        await ex.execute(act(kind="click", target={"role": "button", "name": "Add to basket"}))
        return before, await observer.observe()

    before, after = run(body)
    assert 'link "Basket (0)"' in before.snapshot and "status:" not in before.snapshot
    assert "- status: Added 1 × Cast Iron Skillet to your basket." in after.snapshot
    assert 'link "Basket (1)"' in after.snapshot
    assert after.trim_steps == []  # nothing trimmed on this page
