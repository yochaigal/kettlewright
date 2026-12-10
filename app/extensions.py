"""The Flask extensions, created unconfigured; create_app (app/__init__.py) sets each one up for its app.
Import them from here (or from app, which re-exports them)."""

from __future__ import annotations

from flask_babel import Babel
from flask_login import LoginManager
from flask_mail import Mail
from flask_migrate import Migrate
from flask_socketio import SocketIO
from flask_wtf.csrf import CSRFProtect

from app.models import db


class CSRFProtectJSON(CSRFProtect):
    """Every POST, PUT, PATCH and DELETE needs the session's CSRF token: the form field csrf_token, an X-CSRFToken
    header (static/src/js/csrf.js adds it to HTMX and fetch), or, as FlaskForm reads it too, csrf_token in a JSON
    body (the whiteboard's saves). Exempt: requests signed another way (create_app)."""

    def _get_csrf_token(self) -> str | None:
        from flask import current_app, request

        token = super()._get_csrf_token()
        if token is None and request.is_json:
            data = request.get_json(silent=True)
            token = data.get(current_app.config['WTF_CSRF_FIELD_NAME']) if isinstance(data, dict) else None
        return token if isinstance(token, str) else None


babel = Babel()
csrf = CSRFProtectJSON()
login_manager = LoginManager()
mail = Mail()
migrate = Migrate()
socketio = SocketIO()

__all__ = ['babel', 'csrf', 'db', 'login_manager', 'mail', 'migrate', 'socketio']
