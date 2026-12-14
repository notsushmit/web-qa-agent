from fastapi import Request

from shop import db
from shop.web import Visitor


def visitor(request: Request):
    with db.connect(request.app.state.db_path) as conn:
        yield Visitor(conn, request)
