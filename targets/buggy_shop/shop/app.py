"""Wrenfield, a small homeware shop."""

import tempfile
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from shop import db
from shop.routes import account, basket, browse, checkout
from shop.web import Visitor, page


def create_app(db_path: Path | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_path = db_path or Path(tempfile.mkdtemp(prefix="shop-")) / "shop.db"
    db.seed(app.state.db_path)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    for module in (browse, basket, checkout, account):
        app.include_router(module.router)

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
