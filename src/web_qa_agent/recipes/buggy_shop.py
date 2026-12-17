"""Recipes for buggy-shop. Fields and buttons are found by form action and field name, not by
label, so cosmetic changes to labels do not break set-up. Each recipe checks its own result."""

import re

from playwright.async_api import expect

from web_qa_agent.recipes import Recipe, Setup

SIGNED_IN = "nav[aria-label='Account'] form[action='/logout'] button"


def slug(product: str) -> str:
    """The shop's product URLs: /products/<lower-case name, apostrophes dropped, hyphens>."""
    return re.sub(r"[^a-z0-9]+", "-", product.lower().replace("'", "")).strip("-")


async def signed_in_shopper(s: Setup, _arg: str | None = None) -> None:
    """Register the flow's test-data user through the registration form; the shop signs a new
    account in, which is checked. (Signing out and in again would empty the basket: the shop
    drops a signed-out session's basket, and recipes may run in any order.)"""
    if s.signed_in:
        return
    page, data = s.page, s.data
    async with s.step("open the registration page"):
        await page.goto(s.url("/register"))
    async with s.step("fill in the registration form"):
        form = page.locator("form[action='/register']")
        await form.locator("input[name=name]").fill(data.name)
        await form.locator("input[name=email]").fill(data.email)
        await form.locator("input[name=password]").fill(data.password)
        await form.locator("input[name=confirm]").fill(data.password)
    async with s.step("submit the registration form"):
        await form.locator("button[type=submit]").click()
        await page.wait_for_load_state()
    async with s.step("check the new account is signed in"):
        if await page.get_by_text("There is already an account").count():
            if not s.retry:
                raise RuntimeError(
                    f"{data.email} is already registered: the shop was not reset since this "
                    "test data was last used"
                )
            await sign_in(s)  # an earlier attempt of this flow registered it
        await expect(page.locator(SIGNED_IN)).to_have_count(1)
    s.signed_in = True
    s.state.append(
        f"You are signed in as {data.name} ({data.email}), an account registered for this run "
        "with the test data."
    )


async def sign_in(s: Setup) -> None:
    async with s.step("sign in with the account an earlier attempt registered"):
        await s.page.goto(s.url("/login"))
        form = s.page.locator("form[action='/login']")
        await form.locator("input[name=email]").fill(s.data.email)
        await form.locator("input[name=password]").fill(s.data.password)
        await form.locator("button[type=submit]").click()
        await s.page.wait_for_load_state()


def parse_item(arg: str) -> tuple[str, int]:
    """ "Speckled Mug" or "Speckled Mug, 2"."""
    name, _, count = arg.rpartition(",")
    if name and count.strip().isdigit():
        return name.strip(), int(count)
    return arg.strip(), 1


async def item_in_basket(s: Setup, arg: str | None) -> None:
    """Open the product's page, add it with the given quantity (default 1), then check the
    basket really holds it."""
    product, count = parse_item(arg or "")
    page = s.page
    async with s.step(f"open the {product} page"):
        response = await page.goto(s.url(f"/products/{slug(product)}"))
        if response is None or response.status != 200:
            status = response.status if response else "no response"
            raise RuntimeError(f"/products/{slug(product)} answered {status}")
        await expect(page.locator("main h1")).to_have_text(product)
    async with s.step(f"add {count} × {product} to the basket"):
        form = page.locator("form[action='/basket/add']")
        await form.locator("input[name=qty]").fill(str(count))
        await form.locator("button[type=submit]").click()
        await page.wait_for_load_state()
    s.basket[product] = s.basket.get(product, 0) + count
    async with s.step("check the basket"):
        await page.goto(s.url("/basket"))
        quantity = page.locator("input[name=qty]").and_(
            page.get_by_label(f"Quantity of {product}", exact=True)
        )
        await expect(quantity).to_have_value(str(s.basket[product]))
    s.state = [line for line in s.state if not line.startswith("Your basket contains")]
    contents = ", ".join(f"{n} × {name}" for name, n in s.basket.items())
    s.state.append(f"Your basket contains {contents}, and nothing else.")


async def at_checkout(s: Setup, arg: str | None = None) -> None:
    """Signed in, with Speckled Mug in the basket unless something is in it already; the run
    starts on the checkout form."""
    await signed_in_shopper(s)
    if not s.basket:
        await item_in_basket(s, "Speckled Mug")
    page = s.page
    async with s.step("open the checkout page"):
        await page.goto(s.url("/checkout"))
        await expect(page).to_have_url(re.compile(r"/checkout$"))
        await expect(page.locator("form[action='/checkout']")).to_have_count(1)
    s.start_path = "/checkout"
    s.state.append("You start on the checkout page (/checkout), with its form not yet submitted.")


RECIPES = (
    Recipe(
        "signed_in_shopper",
        signed_in_shopper,
        "registers the test-data user, who is then signed in; the run starts signed in",
        covers=(r"\bsign(ed)?[- ]?in\b", r"\blogged[- ]?in\b", r"\bregistered\b"),
    ),
    Recipe(
        "item_in_basket",
        item_in_basket,
        "adds a product to the basket and checks it is there; add ', N' for N of it, "
        "e.g. item_in_basket(Speckled Mug, 2); repeat it for more products",
        arg="product",
        covers=(r"\bin (the|your|a) (basket|cart|bag)\b", r"\bbasket (contains|with|has)\b"),
    ),
    Recipe(
        "at_checkout",
        at_checkout,
        "signed in, Speckled Mug in the basket unless items were added before, and the run "
        "starts on the checkout page",
        covers=(r"\b(on|at) (the )?checkout\b", r"\bcheckout (page|form)\b"),
    ),
)
