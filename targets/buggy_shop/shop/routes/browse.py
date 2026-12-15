"""Home, catalogue, search, product pages and the information page."""

from math import ceil

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from shop.catalogue import CATEGORIES
from shop.routes.deps import visitor
from shop.web import Visitor, page

router = APIRouter()
PAGE_SIZE = 8
FEATURED = ("Speckled Mug", "Wool Throw", "Brass Desk Lamp", "Terracotta Planter")


@router.get("/")
def home(request: Request, v: Visitor = Depends(visitor, scope="function")):
    marks = ",".join("?" * len(FEATURED))
    featured = v.conn.execute(
        f"SELECT * FROM products WHERE name IN ({marks}) ORDER BY name", FEATURED
    ).fetchall()
    links = {name: f"/products?category={name}" for name in CATEGORIES}
    if v.flags.on("B06"):
        links["Garden"] = "/collections/garden"
    return page(v, request, "home.html", products=featured, links=links)


@router.get("/products")
def listing(
    request: Request,
    category: str = "",
    page_number: str = Query("1", alias="page"),
    v: Visitor = Depends(visitor, scope="function"),
):
    valid = page_number.isdecimal() and len(page_number) < 6
    number = int(page_number) if valid else 1
    if category and category not in CATEGORIES:
        raise HTTPException(404)
    where, args = ("WHERE category = ?", [category]) if category else ("", [])
    count = v.conn.execute(f"SELECT COUNT(*) FROM products {where}", args).fetchone()[0]
    pages = ceil(count / PAGE_SIZE)
    if not 1 <= number <= pages:
        raise HTTPException(404)
    offset = (number - 1) * PAGE_SIZE - (1 if number > 1 and v.flags.on("B04") else 0)
    products = v.conn.execute(
        f"SELECT * FROM products {where} ORDER BY name LIMIT ? OFFSET ?",
        [*args, PAGE_SIZE, offset],
    ).fetchall()
    return page(
        v,
        request,
        "listing.html",
        heading=category or "Shop all",
        category=category,
        products=products,
        count=count,
        number=number,
        pages=pages,
    )


@router.get("/search")
def search(request: Request, q: str = "", v: Visitor = Depends(visitor, scope="function")):
    term = q.strip()[:100]
    products = []
    if term and "'" in term and v.flags.on("B07"):
        raise RuntimeError("unterminated quoted string")
    if term and v.flags.on("B05"):
        products = v.conn.execute(
            "SELECT * FROM products WHERE instr(name, ?1) > 0 OR instr(description, ?1) > 0"
            " ORDER BY name",
            (term,),
        ).fetchall()
    elif term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        products = v.conn.execute(
            "SELECT * FROM products WHERE name LIKE ?1 ESCAPE '\\'"
            " OR description LIKE ?1 ESCAPE '\\' ORDER BY name",
            (f"%{escaped}%",),
        ).fetchall()
    return page(v, request, "search.html", query=term, products=products)


@router.get("/products/{slug}")
def product(request: Request, slug: str, v: Visitor = Depends(visitor, scope="function")):
    item = v.conn.execute("SELECT * FROM products WHERE slug = ?", (slug,)).fetchone()
    if not item:
        raise HTTPException(404)
    return page(v, request, "product.html", product=item)


@router.get("/delivery")
def delivery(request: Request, v: Visitor = Depends(visitor, scope="function")):
    return page(v, request, "delivery.html")
