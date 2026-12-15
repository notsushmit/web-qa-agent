"""Wrenfield, a small homeware shop."""

import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from shop import db
from shop.flags import Flags
from shop.routes import account, basket, browse, checkout
from shop.web import Visitor, page

STATIC = Path(__file__).parent / "static"
CSS_VARIANT = [
    ("--accent: #2f5d46", "--accent: #2b5f7a"),
    ("gap: 1.25rem", "gap: 1.75rem"),
    ("padding: 2rem; min-height", "padding: 2.5rem 2rem; min-height"),
]


def create_app(
    db_path: Path | None = None, flags: Flags | None = None, test_hooks: bool | None = None
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_path = db_path or Path(tempfile.mkdtemp(prefix="shop-")) / "shop.db"
    app.state.flags = flags or Flags.from_env()
    if test_hooks is None:
        test_hooks = os.environ.get("TEST_HOOKS") == "1"
    # Recorded test runs need stable pages, so test hooks may pin the date shown on orders.
    app.state.fixed_date = os.environ.get("SHOP_DATE") if test_hooks else None
    db.seed(app.state.db_path)

    @app.get("/static/shop.css")
    def stylesheet():
        css = (STATIC / "shop.css").read_text()
        if app.state.flags.on("C03"):
            for old, new in CSS_VARIANT:
                css = css.replace(old, new)
        return Response(css, media_type="text/css")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    for module in (browse, basket, checkout, account):
        app.include_router(module.router)

    if test_hooks:

        @app.post("/_test/reset")
        def reset():
            app.state.flags.reset()
            db.seed(app.state.db_path)
            return {"status": "reset"}

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    def error_page(request: Request, status: int):
        with db.connect(app.state.db_path) as conn:
            return page(Visitor(conn, request), request, "error.html", status, code=status)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException):
        return error_page(request, exc.status_code)

    @app.exception_handler(RequestValidationError)
    def bad_request(request: Request, exc: RequestValidationError):
        return error_page(request, 400)

    @app.exception_handler(Exception)
    def server_error(request: Request, exc: Exception):
        return error_page(request, 500)

    return app
