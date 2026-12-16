"""Behaviour of the shop as the user stories describe it."""

import re

import pytest
from fastapi.testclient import TestClient
from shop.app import create_app
from shop.catalogue import PRODUCTS

ADDRESS = {
    "name": "Sam O'Neill",
    "email": "sam@example.com",
    "address": "1 Quay Street",
    "city": "Bristol",
    "postcode": "BS1 4DJ",
    "method": "standard",
}
ACCOUNT = {
    "name": "Sam O'Neill",
    "email": "sam@example.com",
    "password": "correct-horse",
    "confirm": "correct-horse",
}
IDS = {name: number for number, (name, *_) in enumerate(PRODUCTS, start=1)}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "shop.db")) as test_client:
        yield test_client


def add(client, name, qty=1):
    return client.post("/basket/add", data={"product_id": IDS[name], "qty": qty})


def names(html):
    return re.findall(r'<h3><a href="/products/[^"]+">([^<]+)</a>', html)


def test_pages_show_every_product_once(client):
    pages = [names(client.get(f"/products?page={n}").text) for n in range(1, 5)]
    assert [len(p) for p in pages] == [8, 8, 8, 6]
    assert len({name for p in pages for name in p}) == len(PRODUCTS)
    assert client.get("/products?page=5").status_code == 404


def test_categories(client):
    assert len(names(client.get("/products?category=Garden").text)) == 6
    assert "Page 1 of 2" in client.get("/products?category=Kitchen").text
    assert client.get("/products?category=Toys").status_code == 404


def test_search(client):
    assert client.get("/search?q=LINEN").text.count("<h3>") == client.get(
        "/search?q=linen"
    ).text.count("<h3>")
    assert "Apron" in client.get("/search", params={"q": "baker's"}).text
    assert "Nothing found" in client.get("/search?q=bicycle").text
    assert "Nothing found" in client.get("/search?q=%25").text


def test_basket_totals_and_persistence(client):
    add(client, "Speckled Mug")
    add(client, "Cast Iron Skillet")
    assert "£50.00" in client.get("/basket").text
    client.post("/basket/update", data={"product_id": IDS["Speckled Mug"], "qty": 3})
    client.get("/products")
    assert "£74.00" in client.get("/basket").text
    client.post("/basket/remove", data={"product_id": IDS["Cast Iron Skillet"]})
    assert "Basket (3)" in client.get("/basket").text


def test_out_of_stock_and_bad_quantity(client):
    assert "is out of stock" in add(client, "Paper Floor Lantern").text
    assert "Choose a quantity" in add(client, "Speckled Mug", "abc").text
    assert "Basket (0)" in client.get("/").text


def test_coupons_replace_each_other(client):
    add(client, "Speckled Mug", 2)
    add(client, "Cast Iron Skillet")
    text = client.post("/basket/coupon", data={"code": "welcome10"}).text
    assert "£6.20" in text
    text = client.post("/basket/coupon", data={"code": "SAVE5"}).text
    assert "£5.00" in text and "£6.20" not in text
    assert "recognised" in client.post("/basket/coupon", data={"code": "FREE"}).text


def test_checkout_history_and_first_order_offer(client):
    client.post("/register", data=ACCOUNT)
    add(client, "Speckled Mug", 2)
    client.post("/basket/coupon", data={"code": "WELCOME10"})
    confirmation = client.post("/checkout", data=ADDRESS).text
    assert "order has been placed" in confirmation and "£25.55" in confirmation
    assert "Basket (0)" in confirmation
    assert "£25.55" in client.get("/orders").text
    add(client, "Speckled Mug")
    assert "first orders only" in client.post("/basket/coupon", data={"code": "WELCOME10"}).text


@pytest.mark.parametrize(
    ("field", "value"),
    [("email", "sam@example"), ("email", "sam.example.com"), ("postcode", "12345"), ("city", "")],
)
def test_checkout_rejects_bad_input(client, field, value):
    client.post("/register", data=ACCOUNT)
    add(client, "Speckled Mug")
    response = client.post("/checkout", data=ADDRESS | {field: value})
    assert response.status_code == 422
    assert f'id="{field}-error"' in response.text


def test_sign_in_keeps_basket_and_orders_are_private(client):
    client.post("/register", data=ACCOUNT)
    add(client, "Speckled Mug")
    order = client.post("/checkout", data=ADDRESS, follow_redirects=False).headers["location"]
    assert re.fullmatch(r"/orders/WF-\d{6}", order)
    client.post("/logout")
    assert client.get(order, follow_redirects=False).status_code == 303
    add(client, "Wool Throw")
    client.post("/register", data=ACCOUNT | {"email": "other@example.com"})
    assert "Basket (1)" in client.get("/").text
    assert client.get(order).status_code == 404


def test_login_errors_and_safe_redirect(client):
    client.post("/register", data=ACCOUNT)
    assert "already an account" in client.post("/register", data=ACCOUNT).text
    client.post("/logout")
    wrong = client.post("/login", data={"email": ACCOUNT["email"], "password": "nope"})
    assert wrong.status_code == 401
    response = client.post(
        "/login",
        data={"email": ACCOUNT["email"], "password": ACCOUNT["password"], "next": "//evil.test"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/"


def test_every_internal_link_works(client):
    for start in ("/", "/delivery"):
        for link in set(re.findall(r'href="(/[^"]*)"', client.get(start).text)):
            assert client.get(link.replace("&amp;", "&")).status_code == 200, link


def test_odd_input_is_handled(client):
    assert client.get("/nope").status_code == 404
    assert client.post("/basket/add", data={"product_id": "x"}).status_code == 400
    assert client.post("/basket/add", data={"product_id": 10**20}).status_code == 404
    assert client.get(f"/orders/{10**20}").status_code == 404
    assert client.get("/orders/WF-123456").status_code == 200  # sign-in page


def test_parallel_requests_do_not_trip_over_sqlite_threads(client):
    from concurrent.futures import ThreadPoolExecutor

    def visit(n):
        return client.get("/products" if n % 2 else "/basket").status_code

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(visit, range(64))) == {200}


def test_order_numbers_depend_on_the_shopper_not_on_interleaving(tmp_path):
    """Parallel flows: each shopper's numbers are the same whatever order shoppers check out."""

    def place(app_client, email):
        page = app_client.post("/checkout", data=ADDRESS)
        return re.search(r"<h1>Order (WF-\d{6})</h1>", page.text).group(1)

    def run(order, folder):
        app = create_app(tmp_path / folder / "shop.db")
        clients = {}
        numbers = {"a@example.com": [], "b@example.com": []}
        with TestClient(app) as first, TestClient(app) as second:
            for email, shopper in (("a@example.com", first), ("b@example.com", second)):
                shopper.post("/register", data=ACCOUNT | {"email": email})
                clients[email] = shopper
            for email in order:
                add(clients[email], "Speckled Mug")
                numbers[email].append(place(clients[email], email))
        return numbers

    one = run(["a@example.com", "b@example.com", "a@example.com"], "one")
    two = run(["b@example.com", "a@example.com", "a@example.com"], "two")
    assert one == two
    assert len({*one["a@example.com"], *one["b@example.com"]}) == 3
