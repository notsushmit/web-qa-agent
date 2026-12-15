"""Basket and discount codes."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request

from shop import pricing
from shop.routes.deps import visitor
from shop.web import Visitor, page, redirect

router = APIRouter(prefix="/basket")
MAX_QTY = 10
INTERMITTENT_RATE = 0.25


def parse_qty(raw: str) -> int | None:
    raw = raw.strip()
    if raw.isdecimal() and len(raw) < 4 and 1 <= int(raw) <= MAX_QTY:
        return int(raw)
    return None


def find_product(v: Visitor, product_id: int):
    item = None
    if 0 < product_id < 2**31:
        item = v.conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if not item:
        raise HTTPException(404)
    return item


@router.get("")
def show(request: Request, v: Visitor = Depends(visitor, scope="function")):
    lines = [dict(x) for x in v.basket()]
    unsaved = v.flags.scratch.pop(v.token, {}) if v.flags.on("B03") else {}
    for line in lines:
        line["qty"] = unsaved.get(line["id"], line["qty"])
    totals = v.price([(x["price"], x["qty"]) for x in lines])
    return page(v, request, "basket.html", lines=lines, totals=totals, coupon=v.coupon)


@router.post("/add")
def add(
    product_id: int = Form(), qty: str = Form("1"), v: Visitor = Depends(visitor, scope="function")
):
    item = find_product(v, product_id)
    number = parse_qty(qty)
    back = f"/products/{item['slug']}"
    if not item["in_stock"]:
        v.flash(f"{item['name']} is out of stock.", error=True)
    elif number is None:
        v.flash(f"Choose a quantity from 1 to {MAX_QTY}.", error=True)
    else:
        token, nth = v.ensure(), v.count_add()
        shopper = v.user["email"] if v.user else "guest"
        if not (v.flags.on("B10") and v.flags.roll(INTERMITTENT_RATE, shopper, nth)):
            v.conn.execute(
                "INSERT INTO cart_items VALUES (?, ?, ?) ON CONFLICT (token, product_id)"
                " DO UPDATE SET qty = MIN(qty + excluded.qty, ?)",
                (token, product_id, number, MAX_QTY),
            )
        v.flash(f"Added {number} × {item['name']} to your basket.")
    return redirect(v, back)


@router.post("/update")
def update(
    product_id: int = Form(), qty: str = Form(""), v: Visitor = Depends(visitor, scope="function")
):
    item = find_product(v, product_id)
    number = parse_qty(qty)
    if number is None:
        v.flash(f"Choose a quantity from 1 to {MAX_QTY}.", error=True)
    else:
        if v.flags.on("B03"):
            v.flags.scratch.setdefault(v.token, {})[product_id] = number
        else:
            v.conn.execute(
                "UPDATE cart_items SET qty = ? WHERE token = ? AND product_id = ?",
                (number, v.token, product_id),
            )
        v.flash(f"Updated {item['name']}.")
    return redirect(v, "/basket")


@router.post("/remove")
def remove(product_id: int = Form(), v: Visitor = Depends(visitor, scope="function")):
    item = find_product(v, product_id)
    v.conn.execute(
        "DELETE FROM cart_items WHERE token = ? AND product_id = ?", (v.token, product_id)
    )
    v.flash(f"Removed {item['name']}.")
    return redirect(v, "/basket")


@router.post("/coupon")
def coupon(code: str = Form(""), v: Visitor = Depends(visitor, scope="function")):
    code = code.strip().upper()[:30]
    items = sum(x["price"] * x["qty"] for x in v.basket())
    problem = pricing.coupon_problem(code, items, v.has_ordered)
    if problem:
        v.flash(problem, error=True)
    else:
        current, stored = v.coupon, code
        if v.flags.on("B08") and current and code not in current.split(","):
            stored = f"{current},{code}"
        v.set("coupon", stored)
        v.flash(f"{code} applied.")
    return redirect(v, "/basket")
