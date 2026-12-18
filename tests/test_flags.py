"""Each flag changes behaviour only when it is on, and leaves every other behaviour alone."""

import re
from collections import Counter

import pytest
import yaml
from fastapi.testclient import TestClient
from shop.app import create_app
from shop.catalogue import PRODUCTS
from shop.flags import BUGS, COSMETIC, KNOWN, Flags
from test_shop import ACCOUNT, ADDRESS, IDS, add, names


def make(tmp_path, enabled=(), seed=0, hooks=False):
    app = create_app(tmp_path / "shop.db", Flags(set(enabled), seed), test_hooks=hooks)
    return TestClient(app, raise_server_exceptions=False)


def signed_in(client):
    client.post("/register", data=ACCOUNT)
    return client


def basket_with_discount_items(client):
    add(client, "Speckled Mug", 2)
    add(client, "Cast Iron Skillet")


# Each probe returns True when the symptom is present.
def b01(c):
    basket_with_discount_items(c)
    return "£6.20" not in c.post("/basket/coupon", data={"code": "WELCOME10"}).text


def b02(c):
    signed_in(c)
    add(c, "Speckled Mug")
    return c.post("/checkout", data=ADDRESS | {"email": "sam@example"}).status_code == 200


def b03(c):
    add(c, "Speckled Mug")
    c.post("/basket/update", data={"product_id": IDS["Speckled Mug"], "qty": 3})
    first = c.get("/basket").text
    assert 'value="3"' in first or 'value="1"' in first
    return 'value="3"' not in c.get("/basket").text


def b04(c):
    return bool(
        set(names(c.get("/products?page=1").text)) & set(names(c.get("/products?page=2").text))
    )


def b05(c):
    return "Nothing found" in c.get("/search?q=LINEN").text


def b06(c):
    home = c.get("/").text
    link = re.search(r'<a href="([^"]+)">Garden</a>', home).group(1)
    return c.get(link).status_code == 404


def b07(c):
    return c.get("/search", params={"q": "baker's"}).status_code == 500


def b08(c):
    basket_with_discount_items(c)
    c.post("/basket/coupon", data={"code": "WELCOME10"})
    return "£11.20" in c.post("/basket/coupon", data={"code": "SAVE5"}).text


def b09(c):
    signed_in(c)
    add(c, "Speckled Mug")
    c.post("/checkout", data=ADDRESS)
    return "£15.95" not in c.get("/orders").text


def b10(c):
    """One shopper adds twenty different products; some silently do not arrive."""
    in_stock = [name for name, _, _, stock, _ in PRODUCTS if stock][:20]
    for name in in_stock:
        add(c, name)
    return f"Basket ({len(in_stock)})" not in c.get("/basket").text


def c01(c):
    return "Add to bag" in c.get("/products/speckled-mug").text


def c02(c):
    nav = c.get("/").text
    return nav.index(">Shop all<") < nav.index(">Home<")


def c03(c):
    return "#2b5f7a" in c.get("/static/shop.css").text


def c04(c):
    html = c.get("/products/speckled-mug").text
    return html.index("Quantity") < html.index("soft speckled glaze")


def c05(c):
    return 'class="inner"' in c.get("/products").text


def c06(c):
    return '<label for="email">Email</label>' in c.get("/login").text


def c07(c):
    return ">Next page</a>" in c.get("/products").text


def c08(c):
    html = c.get("/products/speckled-mug").text
    return html.index("</main>") < html.index('action="/basket/add"')


def c09(c):
    return "No products match" in c.get("/search?q=zzz").text


def c10(c):
    return '<article class="card">' in c.get("/products").text


PROBES = {f: globals()[f.lower()] for f in KNOWN}


def test_every_flag_has_a_probe_and_ground_truth():
    with open("eval/ground_truth.yaml") as handle:
        entries = {e["id"]: e for e in yaml.safe_load(handle)["flags"]}
    assert set(entries) == set(KNOWN)
    assert all(entries[f]["type"] == "bug" for f in BUGS)
    assert all(entries[f]["type"] == "cosmetic" for f in COSMETIC)
    assert entries["B10"]["trigger_rate"] == 0.25


def test_ground_truth_only_names_real_stories():
    with open("eval/ground_truth.yaml") as handle:
        entries = yaml.safe_load(handle)["flags"]
    stories = set()
    for path in __import__("pathlib").Path("stories/buggy_shop").glob("*.yaml"):
        stories.add(yaml.safe_load(path.read_text())["id"])
    for entry in entries:
        assert entry["stories"] and set(entry["stories"]) <= stories, entry["id"]


@pytest.mark.parametrize("flag", KNOWN)
def test_symptom_is_absent_with_no_flags(tmp_path, flag):
    assert PROBES[flag](make(tmp_path)) is False


@pytest.mark.parametrize("flag", KNOWN)
def test_symptom_is_present_with_only_that_flag(tmp_path, flag):
    assert PROBES[flag](make(tmp_path, {flag})) is True


@pytest.mark.parametrize("flag", KNOWN)
def test_other_symptoms_stay_absent(tmp_path, flag):
    for other in KNOWN:
        if other != flag:
            probe_client = make(tmp_path / other, {flag})
            assert PROBES[other](probe_client) is False, f"{flag} leaks into {other}"


def test_all_and_none_from_environment(monkeypatch):
    monkeypatch.setenv("BUG_FLAGS", "all")
    assert Flags.from_env().enabled == set(KNOWN)
    monkeypatch.setenv("BUG_FLAGS", "b01, c03")
    assert Flags.from_env().enabled == {"B01", "C03"}
    monkeypatch.delenv("BUG_FLAGS")
    assert Flags.from_env().enabled == set()
    with pytest.raises(ValueError, match="unknown"):
        Flags({"B99"})


def drops(client, users, adds=10, prefix="u"):
    """For each user: register, add `adds` different products, record which were dropped."""
    names = [name for name, _, _, stock, _ in PRODUCTS if stock][:adds]
    pattern = []
    for n in range(users):
        client.cookies.clear()
        client.post("/register", data=ACCOUNT | {"email": f"{prefix}{n}@example.com"})
        for name in names:
            before = client.get("/basket").text.count("<tr>")
            add(client, name)
            pattern.append(client.get("/basket").text.count("<tr>") == before)
    return pattern


def test_intermittent_bug_is_seeded_and_close_to_its_rate(tmp_path):
    first = drops(make(tmp_path / "a", {"B10"}, seed=7), 40)
    again = drops(make(tmp_path / "b", {"B10"}, seed=7), 40)
    other = drops(make(tmp_path / "c", {"B10"}, seed=8), 40)
    assert first == again and first != other
    assert 0.18 < Counter(first)[True] / len(first) < 0.32


def test_intermittent_pattern_is_per_shopper_not_global(tmp_path):
    """Another shopper using the app in between does not change this shopper's pattern."""
    alone = drops(make(tmp_path / "a", {"B10"}, seed=7), 1, prefix="me")
    app = make(tmp_path / "b", {"B10"}, seed=7)
    drops(app, 3, prefix="someone-else")
    assert drops(app, 1, prefix="me") == alone


def test_reset_hook_is_off_by_default_and_restarts_the_sequence(tmp_path):
    assert make(tmp_path / "off").post("/_test/reset").status_code == 404
    client = make(tmp_path / "on", {"B10"}, seed=3, hooks=True)
    first = drops(client, 3)
    assert client.post("/_test/reset").status_code == 200
    assert drops(client, 3) == first
    assert client.post("/login", data=ACCOUNT).status_code == 401  # database was reseeded


PAGES = [
    "/",
    "/products",
    "/products?page=2",
    "/products/speckled-mug",
    "/search?q=mug",
    "/search?q=zzz",
    "/basket",
    "/checkout",
    "/delivery",
    "/login",
    "/register",
    "/missing",
    "/static/shop.css",
    "/static/checkout.js",
]


def test_nothing_reveals_the_flags(tmp_path):
    tell_tales = re.compile(r"\b[BC]\d\d\b|\bbug|flag|cosmetic|BUG_|TEST_HOOKS|seed", re.IGNORECASE)
    plain, loaded = make(tmp_path / "p"), make(tmp_path / "l", set(KNOWN))
    for path in PAGES:
        for client in (plain, loaded):
            response = client.get(path)
            assert not tell_tales.search(response.text), path
            assert not tell_tales.search(str(dict(response.headers))), path
        assert set(plain.get(path).headers) == set(loaded.get(path).headers), path
    for client in (plain, loaded):
        client.get("/search", params={"q": "baker's"})
        assert not tell_tales.search(client.get("/search", params={"q": "baker's"}).text)


def test_order_date_can_be_pinned_only_with_test_hooks(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOP_DATE", "2026-01-02")
    for hooks, pinned in ((True, True), (False, False)):
        client = signed_in(make(tmp_path / str(hooks), hooks=hooks))
        add(client, "Speckled Mug")
        page = client.post("/checkout", data=ADDRESS).text
        assert ("Placed on 2026-01-02" in page) is pinned
