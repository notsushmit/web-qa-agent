"""Register, sign in and sign out."""

import hashlib
import hmac
import secrets
import sqlite3

from fastapi import APIRouter, Depends, Form, Request

from shop import forms
from shop.routes.deps import visitor
from shop.web import Visitor, page, redirect

router = APIRouter()
NEXT_PAGES = ("/checkout", "/orders")


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def safe_next(target: str) -> str:
    """Only ever send people to our own pages."""
    allowed = target in NEXT_PAGES or (
        target.startswith("/orders/") and target.removeprefix("/orders/").isdecimal()
    )
    return target if allowed else "/"


@router.get("/register")
def register_form(
    request: Request, next: str = "", v: Visitor = Depends(visitor, scope="function")
):
    return page(v, request, "register.html", data={}, errors={}, next=next)


@router.post("/register")
def register(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    confirm: str = Form(""),
    next: str = Form(""),
    v: Visitor = Depends(visitor, scope="function"),
):
    data = {"name": name.strip()[:100], "email": email.strip().lower()[:200]}
    errors = forms.register_errors(data | {"password": password, "confirm": confirm})
    if not errors:
        salt = secrets.token_bytes(16)
        try:
            user_id = v.conn.execute(
                "INSERT INTO users (email, name, salt, password) VALUES (?, ?, ?, ?)",
                (data["email"], data["name"], salt, hash_password(password, salt)),
            ).lastrowid
        except sqlite3.IntegrityError:
            errors["email"] = "There is already an account with that email address."
        else:
            v.sign_in(user_id)
            v.flash("Welcome to Wrenfield.")
            return redirect(v, safe_next(next))
    return page(v, request, "register.html", 422, data=data, errors=errors, next=next)


@router.get("/login")
def login_form(request: Request, next: str = "", v: Visitor = Depends(visitor, scope="function")):
    return page(v, request, "login.html", email="", error=None, next=next)


@router.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
    v: Visitor = Depends(visitor, scope="function"),
):
    email = email.strip().lower()[:200]
    user = v.conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if user and hmac.compare_digest(user["password"], hash_password(password, user["salt"])):
        v.sign_in(user["id"])
        v.flash("You're signed in.")
        return redirect(v, safe_next(next))
    return page(
        v,
        request,
        "login.html",
        401,
        email=email,
        error="The email or password is incorrect.",
        next=next,
    )


@router.post("/logout")
def logout(v: Visitor = Depends(visitor, scope="function")):
    v.sign_out()
    v.flash("You're signed out.")
    return redirect(v, "/")
