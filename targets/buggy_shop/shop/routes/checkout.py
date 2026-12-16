"""Checkout and order history. Both need a signed-in customer."""

import hashlib
import re
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request

from shop import forms, pricing
from shop.routes.deps import visitor
from shop.web import Visitor, page, redirect

router = APIRouter()
ORDER_NUMBER = re.compile(r"WF-\d{6}")


def order_number(v: Visitor, user) -> str:
    """Depends only on the seed, the shopper and how many orders they placed before, so a
    shopper's order numbers are the same however other shoppers' orders interleave."""
    count = v.conn.execute(
        "SELECT COUNT(*) FROM orders WHERE user_id = ?", (user["id"],)
    ).fetchone()[0]
    for attempt in range(100):
        key = f"{v.flags.seed}:{user['email']}:{count + 1}:{attempt}"
        digest = int(hashlib.sha256(key.encode()).hexdigest()[:12], 16)
        number = f"WF-{100000 + digest % 900000}"
        taken = v.conn.execute("SELECT 1 FROM orders WHERE number = ?", (number,)).fetchone()
        if not taken:
            return number
    raise RuntimeError("could not pick an order number")


FIELDS = ("name", "email", "address", "city", "postcode", "method")


def checkout_page(v: Visitor, request: Request, data: dict, errors: dict, status: int = 200):
    lines = v.basket()
    priced = [(x["price"], x["qty"]) for x in lines]
    options = {m: v.price(priced, m) for m in pricing.DELIVERY}
    return page(
        v,
        request,
        "checkout.html",
        status,
        lines=lines,
        data=data,
        errors=errors,
        options=options,
        totals=options[data["method"]],
    )


@router.get("/checkout")
def show(request: Request, v: Visitor = Depends(visitor, scope="function")):
    if not v.user:
        v.flash("Sign in or create an account to check out.")
        return redirect(v, "/login?next=/checkout")
    if not v.basket():
        return redirect(v, "/basket")
    data = dict.fromkeys(FIELDS, "") | {
        "name": v.user["name"],
        "email": v.user["email"],
        "method": "standard",
    }
    return checkout_page(v, request, data, {})


@router.post("/checkout")
def place(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    address: str = Form(""),
    city: str = Form(""),
    postcode: str = Form(""),
    method: str = Form(""),
    v: Visitor = Depends(visitor, scope="function"),
):
    values = (name, email, address, city, postcode, method)
    data = {f: value.strip()[:200] for f, value in zip(FIELDS, values, strict=True)}
    if data["method"] not in pricing.DELIVERY:
        data["method"] = "standard"
    user, lines = v.user, v.basket()
    if not user:
        return redirect(v, "/login?next=/checkout")
    if not lines:
        return redirect(v, "/basket")
    errors = forms.checkout_errors(data, loose_email=v.flags.on("B02"))
    if errors:
        return checkout_page(v, request, data, errors, 422)
    priced = [(x["price"], x["qty"]) for x in lines]
    totals = v.price(priced, data["method"])
    number = order_number(v, user)
    order_id = v.conn.execute(
        "INSERT INTO orders (user_id, placed_on, coupon, items, discount, delivery, total,"
        " name, email, address, city, postcode, method, number)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user["id"],
            request.app.state.fixed_date or date.today().isoformat(),
            v.coupon if totals.discount else None,
            totals.items,
            totals.discount,
            totals.delivery,
            totals.total,
            *(data[f] for f in FIELDS),
            number,
        ),
    ).lastrowid
    v.conn.executemany(
        "INSERT INTO order_items VALUES (?, ?, ?, ?)",
        [(order_id, x["name"], x["price"], x["qty"]) for x in lines],
    )
    v.conn.execute("DELETE FROM cart_items WHERE token = ?", (v.token,))
    v.set("coupon", None)
    v.flash("Thank you, your order has been placed.")
    return redirect(v, f"/orders/{number}")


@router.get("/orders")
def history(request: Request, v: Visitor = Depends(visitor, scope="function")):
    if not v.user:
        return redirect(v, "/login?next=/orders")
    orders = v.conn.execute(
        "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC", (v.user["id"],)
    ).fetchall()
    shown = [dict(o) for o in orders]
    if v.flags.on("B09"):
        for order in shown:
            order["total"] -= order["delivery"]
    return page(v, request, "orders.html", orders=shown)


@router.get("/orders/{number}")
def detail(request: Request, number: str, v: Visitor = Depends(visitor, scope="function")):
    if not ORDER_NUMBER.fullmatch(number):
        raise HTTPException(404)
    if not v.user:
        return redirect(v, f"/login?next=/orders/{number}")
    order = v.conn.execute(
        "SELECT * FROM orders WHERE number = ? AND user_id = ?", (number, v.user["id"])
    ).fetchone()
    if not order:
        raise HTTPException(404)
    items = v.conn.execute(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY name", (order["id"],)
    ).fetchall()
    return page(v, request, "order.html", order=order, items=items)
