"""The pages shown when something can't be: 403 (not yours), 404 (not there) and 500 (our mistake).

Only a browser opening a page gets them, by the text/html it asks for. HTMX, fetch, images and the API keep the plain
answer they had, which their code reads (and a blueprint's own handler, like the API's, still comes first)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from flask import current_app, render_template, request
from werkzeug.exceptions import HTTPException

from app.extensions import db

if TYPE_CHECKING:
    from flask import Flask
    from flask.typing import ResponseReturnValue

PAGES = (403, 404, 500)


def opens_a_page() -> bool:
    """Whether the browser is opening a page, rather than a script asking for a part of one."""
    return 'text/html' in request.headers.get('Accept', '') and 'HX-Request' not in request.headers


def error_page(error: HTTPException) -> ResponseReturnValue:
    if error.code not in PAGES or error.response is not None or not opens_a_page():
        return error
    # A reason given by the page that refused (abort(403, '...')), not werkzeug's own sentence.
    reason = error.description if error.code != 500 and error.description != type(error).description else None
    if error.code != 500:
        return render_template('error.html', code=error.code, reason=reason), error.code
    # The page asks who is signed in, which a broken transaction or database would refuse: then the plain answer.
    try:
        db.session.rollback()
        return render_template('error.html', code=500, reason=None), 500
    except Exception:
        current_app.logger.exception('Unable to show the error page')
        return error


def init_errors(app: Flask) -> None:
    app.register_error_handler(HTTPException, error_page)
