"""Recipes for OWASP Juice Shop (not our app): found by element ids and aria labels the app
ships with. Each recipe checks its own result."""

import re

from playwright.async_api import expect

from web_qa_agent.recipes import Recipe, Setup

BANNER = "button[aria-label='Close Welcome Banner']"
COOKIES = "a[aria-label='dismiss cookie message']"


async def dismissed_banners(s: Setup, _arg: str | None = None) -> None:
    """Close the welcome dialog and the cookie banner the app shows on first load."""
    if "banners" in s.done:
        return
    page = s.page
    async with s.step("open the home page"):
        await page.goto(s.url("/"))
    async with s.step("close the welcome dialog"):
        await page.locator(BANNER).click()
        await expect(page.locator(BANNER)).to_have_count(0)
    async with s.step("dismiss the cookie banner"):
        await page.locator(COOKIES).click()
        await expect(page.locator(COOKIES)).to_be_hidden()
    s.done.add("banners")
    s.state.append("The welcome dialog and the cookie banner are already closed.")


async def signed_in_shopper(s: Setup, _arg: str | None = None) -> None:
    """Register the test-data user through the registration form, then sign in."""
    if s.signed_in:
        return
    await dismissed_banners(s)
    page, data = s.page, s.data
    async with s.step("open the registration page"):
        await page.goto(s.url("/#/register"))
        await expect(page.locator("#registerButton")).to_be_visible()
    async with s.step("fill in the registration form"):
        await page.locator("#emailControl").fill(data.email)
        await page.locator("#passwordControl").fill(data.password)
        await page.locator("#repeatPasswordControl").fill(data.password)
        await page.locator("mat-select").first.click()
        await page.locator("mat-option").first.click()
        await page.locator("#securityAnswerControl").fill(data.name)
    async with s.step("submit the registration form"):
        await page.locator("#registerButton").click()
        if s.retry:  # an earlier attempt may have registered it: go and sign in either way
            await page.goto(s.url("/#/login"))
        await expect(page).to_have_url(re.compile(r"#/login"))
    async with s.step("sign in with the new account"):
        await page.locator("#email").fill(data.email)
        await page.locator("#password").fill(data.password)
        await page.locator("#loginButton").click()
        await expect(page).to_have_url(re.compile(r"#/search"))
    s.signed_in = True
    s.state.append(
        f"You are signed in as {data.email}, an account registered for this run with the test data."
    )


async def item_in_basket(s: Setup, arg: str | None) -> None:
    """Sign in if needed, find the product by search, add it once, check the basket."""
    product = (arg or "").strip()
    await signed_in_shopper(s)
    page = s.page
    async with s.step(f"search for {product}"):
        await page.goto(s.url(f"/#/search?q={product}"))
        card = page.locator("mat-card").filter(has_text=product).first
        await expect(card).to_be_visible()
    async with s.step(f"add {product} to the basket"):
        await card.locator("button[aria-label='Add to Basket']").click()
        await expect(page.get_by_text(f"Placed {product} into basket")).to_be_visible()
    s.basket[product] = s.basket.get(product, 0) + 1
    async with s.step("check the basket"):
        await page.goto(s.url("/#/basket"))
        await expect(
            page.locator("mat-table, mat-row").filter(has_text=product).first
        ).to_be_visible()
    s.state = [line for line in s.state if not line.startswith("Your basket contains")]
    contents = ", ".join(f"{n} × {name}" for name, n in s.basket.items())
    s.state.append(f"Your basket contains {contents}, and nothing else.")


RECIPES = (
    Recipe(
        "dismissed_banners",
        dismissed_banners,
        "closes the welcome dialog and the cookie banner",
        covers=(
            r"\b(welcome|cookie)\b.*\b(closed|dismissed)\b",
            r"\bdismiss",
        ),
    ),
    Recipe(
        "signed_in_shopper",
        signed_in_shopper,
        "closes the banners, registers the test-data user, then signs in",
        covers=(r"\bsign(ed)?[- ]?in\b", r"\blogged[- ]?in\b", r"\bregistered\b"),
    ),
    Recipe(
        "item_in_basket",
        item_in_basket,
        "signs in if needed, then adds one of a product to the basket and checks it is there",
        arg="product",
        covers=(r"\bin (the|your|a) (basket|cart)\b", r"\bbasket (contains|with|has)\b"),
    ),
)
