"""The Flask extensions, created unconfigured; create_app (app/__init__.py) sets each one up for its app.
Import them from here (or from app, which re-exports them)."""

from __future__ import annotations

import importlib
import logging
import os
import sys
import uuid
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from functools import cached_property
from typing import TYPE_CHECKING, Any

from flask_babel import Babel, Domain, _get_current_context
from flask_login import LoginManager
from flask_mail import Mail
from flask_wtf.csrf import CSRFProtect
from werkzeug.local import LocalProxy

from app import config
from app.lib import revisions
from app.models import db


@contextmanager
def without(*names: str) -> Generator[None]:
    """Imports in here don't find these modules, as if they weren't installed."""
    loaded = {name: sys.modules[name] for name in names if name in sys.modules}
    for name in names:
        sys.modules[name] = None  # ty: ignore[invalid-assignment]  # Importing it fails.
    try:
        yield
    finally:
        for name in names:
            del sys.modules[name]
        sys.modules.update(loaded)


# Socket.IO's library loads two others when they are installed, 11 MB in every worker: a Redis client, which only a
# server with Redis uses (init_socketio loads it then), and the one that its own client, not its server, calls with.
with without('redis', 'requests'):
    from flask_socketio import SocketIO
    from socketio import PubSubManager

if TYPE_CHECKING:
    from flask import Flask


class PageDomain(Domain):
    """Flask-Babel looks up the language and its catalogue again for every message, several hundred times a page. This
    keeps the page's catalogue where Flask-Babel's refresh() and force_locale() clear it."""

    def get_translations(self) -> Any:
        context = _get_current_context()
        if context is None or getattr(context, 'babel_domain', None) is not self:
            return super().get_translations()
        translations = getattr(context, 'babel_translations', None)
        if translations is None:
            translations = context.babel_translations = super().get_translations()
        return translations


class PageBabel(Babel):
    @cached_property
    def domain_instance(self) -> Domain:
        return PageDomain(domain=self.domain)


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


class LiveSocketIO(SocketIO):
    def tell(self, user_ids: Iterable[int | None], event: str, data: Any, **kwargs: Any) -> None:
        """The same news for several users, on every page each has open: one message, written once for all of them.

        News of a change is counted for each (app/lib/revisions.py), whether or not they are connected."""
        people = [user_id for user_id in user_ids if user_id is not None]
        if event in revisions.CHANGES:
            revisions.bump(people)
        if people:
            self.emit(event, data, to=[f'user_{user_id}' for user_id in people], **kwargs)


babel = PageBabel()
csrf = CSRFProtectJSON()
login_manager = LoginManager()
mail = Mail()
socketio = LiveSocketIO()


def init_migrations(app: Flask) -> None:
    """`flask db ...` for the `flask` command. A server doesn't load Flask-Migrate, which brings Alembic: about 10 MB it
    would keep for nothing. Anything else that asks for it (a test's upgrade()) loads it then."""

    def load() -> Any:
        from flask_migrate import Migrate

        Migrate(app, db)  # Puts its settings in the place of the stand-in below.
        return app.extensions['migrate']

    if os.environ.get('FLASK_RUN_FROM_CLI') == 'true':  # Set by the `flask` command.
        load()
    else:
        app.extensions['migrate'] = LocalProxy(load)


def init_socketio(app: Flask) -> None:
    options = config.socketio_options(app.config)
    if 'message_queue' in options:
        importlib.reload(sys.modules['socketio.redis_manager'])  # Now it finds the Redis client.
    logging.info('Socket.IO message queue: %s', 'Redis' if 'message_queue' in options else 'none (one process)')
    socketio.init_app(app, **options)


def new_message_queue_id() -> None:
    """Give a forked worker its own name on the Socket.IO message queue (Redis).

    The queue's manager names its process with a random host_id when the app is built, and its listener skips
    every message carrying that name, as already delivered here. gunicorn --preload (several workers) builds the
    app once and forks the workers from it, so they all shared one name: each delivered only its own events, and
    a save handled by one worker never reached the pages connected to the others."""
    manager = getattr(socketio.server, 'manager', None)
    if isinstance(manager, PubSubManager):
        manager.host_id = uuid.uuid4().hex


os.register_at_fork(after_in_child=new_message_queue_id)

__all__ = ['babel', 'csrf', 'db', 'login_manager', 'mail', 'socketio']
