"""Sessions, the current basket and page rendering, shared by all routes."""

import secrets
import sqlite3
from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from shop import pricing
from shop.catalogue import CATEGORIES

COOKIE = "session"
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["money"] = lambda pence: f"£{pence / 100:,.2f}"


class Visitor:
    """The session behind a request. A row is only created once something must be stored."""

    def __init__(self, conn: sqlite3.Connection, request: Request):
        self.conn = conn
        self.flags = request.app.state.flags
        token = request.cookies.get(COOKIE, "")
        self.row = conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
        self.token = token if self.row else None
        self.new_token = None

    def ensure(self) -> str:
        if not self.token:
            self.token = self.new_token = secrets.token_urlsafe(24)
            self.conn.execute("INSERT INTO sessions (token) VALUES (?)", (self.token,))
        return self.token

    def set(self, column: str, value) -> None:
        assert column in {"user_id", "coupon", "message", "is_error"}
        token = self.ensure()
        self.conn.execute(f"UPDATE sessions SET {column} = ? WHERE token = ?", (value, token))

    def flash(self, message: str, error: bool = False) -> None:
        self.set("message", message)
        self.set("is_error", error)

    def count_add(self) -> int:
        """Number this add-to-basket request within the session (1, 2, 3, ...)."""
        token = self.ensure()
        self.conn.execute("UPDATE sessions SET adds = adds + 1 WHERE token = ?", (token,))
        return self.conn.execute("SELECT adds FROM sessions WHERE token = ?", (token,)).fetchone()[
            0
        ]

    def sign_in(self, user_id: int) -> None:
        """Move the basket to a fresh token so a pre-login token cannot be reused."""
        old = self.ensure()
        self.token = self.new_token = secrets.token_urlsafe(24)
        for table in ("sessions", "cart_items"):
            self.conn.execute(f"UPDATE {table} SET token = ? WHERE token = ?", (self.token, old))
        self.set("user_id", user_id)

    def sign_out(self) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token = ?", (self.token,))
        self.conn.execute("DELETE FROM cart_items WHERE token = ?", (self.token,))
        self.token = self.new_token = self.row = None

    @property
    def user(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT u.* FROM users u JOIN sessions s ON s.user_id = u.id WHERE s.token = ?",
            (self.token,),
        ).fetchone()

    @property
    def coupon(self) -> str | None:
        row = self.conn.execute(
            "SELECT coupon FROM sessions WHERE token = ?", (self.token,)
        ).fetchone()
        return row["coupon"] if row else None

    @property
    def has_ordered(self) -> bool:
        user = self.user
        return bool(
            user
            and self.conn.execute(
                "SELECT 1 FROM orders WHERE user_id = ?", (user["id"],)
            ).fetchone()
        )

    def price(self, lines, method: str = "standard"):
        """Totals for (unit price, quantity) lines using this visitor's code and history."""
        return pricing.totals(
            self.coupon, lines, method, self.has_ordered, per_line=self.flags.on("B01")
        )

    def basket(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT p.*, c.qty FROM cart_items c JOIN products p ON p.id = c.product_id"
            " WHERE c.token = ? ORDER BY p.name",
            (self.token,),
        ).fetchall()


def page(visitor: Visitor, request: Request, name: str, status: int = 200, **context):
    message = visitor.conn.execute(
        "SELECT message, is_error FROM sessions WHERE token = ?", (visitor.token,)
    ).fetchone()
    if message and message["message"]:
        visitor.set("message", None)
    context.update(
        user=visitor.user,
        basket_count=sum(line["qty"] for line in visitor.basket()),
        flash=message,
        categories=CATEGORIES,
        ui={
            "buy_label": "Add to bag" if visitor.flags.on("C01") else "Add to basket",
            "shop_first": visitor.flags.on("C02"),
            "form_first": visitor.flags.on("C04"),
            "wrapped": visitor.flags.on("C05"),
            "email_label": "Email" if visitor.flags.on("C06") else "Email address",
            "page_words": visitor.flags.on("C07"),
            "buy_aside": visitor.flags.on("C08"),
            "no_match_heading": visitor.flags.on("C09"),
            "cards_as_articles": visitor.flags.on("C10"),
        },
    )
    response = templates.TemplateResponse(request, name, context, status_code=status)
    return _with_cookie(visitor, response)


def redirect(visitor: Visitor, url: str) -> RedirectResponse:
    return _with_cookie(visitor, RedirectResponse(url, status_code=303))


def _with_cookie(visitor: Visitor, response):
    if visitor.new_token:
        response.set_cookie(COOKIE, visitor.new_token, httponly=True, samesite="lax")
    return response
