"""SQLite storage. The database is rebuilt from the seed data on every start."""

import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from shop.catalogue import PRODUCTS

SCHEMA = """
CREATE TABLE products (
    id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT, category TEXT,
    price INTEGER, in_stock INTEGER, description TEXT);
CREATE TABLE users (
    id INTEGER PRIMARY KEY, email TEXT UNIQUE, name TEXT, salt BLOB, password BLOB);
CREATE TABLE sessions (
    token TEXT PRIMARY KEY, user_id INTEGER, coupon TEXT, message TEXT, is_error INTEGER,
    adds INTEGER NOT NULL DEFAULT 0);
CREATE TABLE cart_items (
    token TEXT, product_id INTEGER, qty INTEGER, PRIMARY KEY (token, product_id));
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, user_id INTEGER, placed_on TEXT, coupon TEXT, items INTEGER,
    discount INTEGER, delivery INTEGER, total INTEGER, name TEXT, email TEXT, address TEXT,
    city TEXT, postcode TEXT, method TEXT, number TEXT UNIQUE);
CREATE TABLE order_items (order_id INTEGER, name TEXT, price INTEGER, qty INTEGER);
"""


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-")


@contextmanager
def connect(path: Path):
    """One connection per unit of work; commits on success."""
    # FastAPI may open and close a request's connection on different pool threads; one
    # connection still serves one request at a time, so cross-thread use is safe here.
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def seed(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT INTO products (slug, name, category, price, in_stock, description)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(slugify(n), n, c, price, stock, d) for n, c, price, stock, d in PRODUCTS],
        )
