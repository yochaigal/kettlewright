import atexit
import os
import shutil
import sys
import tempfile
from functools import lru_cache

import pytest

# Set required environment variables before importing Flask app
os.environ.setdefault('SECRET_KEY', 'test-secret-key')
os.environ.setdefault('SQLALCHEMY_DATABASE_URI', 'sqlite:///:memory:')
os.environ.setdefault('USE_REDIS', 'False')
# Each test process (xdist worker) has its own webassets cache: webassets' cache writes are not safe to share.
_assets_cache = tempfile.mkdtemp(prefix='kw-assets-')
atexit.register(shutil.rmtree, _assets_cache, ignore_errors=True)
os.environ['ASSETS_CACHE_DIR'] = _assets_cache

# Add the project root to the Python path, and run from it: the app and its migrations
# use paths relative to the repository root, wherever pytest was started.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from app.models import db  # noqa: E402 (the environment above comes first)
from app import consolidate_content  # noqa: E402
from kettlewright import content  # noqa: E402
from tests.helpers import shared  # noqa: E402

# The system's merged tables exist before any test reads one, with or without an app (#624).
consolidate_content()

# Everyone reads the same tables (Content.read): code that would change one for the rest fails here.
_table = content._table
content._table = lru_cache(maxsize=64)(lambda path, changed: shared(_table(path, changed)))


def _build_app():
    """create_app() binds the database engine from SQLALCHEMY_DATABASE_URI (in-memory SQLite, set above)."""
    from app import create_app

    app = create_app()
    app.config.update(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "WTF_CSRF_ENABLED": False,
            "USE_REDIS": False,
        }
    )
    return app


def pytest_configure(config):
    """Build the stylesheets once, before any xdist worker starts. On a fresh checkout (CI) there are none,
    so every worker's create_app() built them at once, writing the same CSS files and webassets' pickled
    manifest (static/.webassets-manifest) while others read them: setup failed with "EOFError: Ran out of
    input". Built here first, they are up to date, and the workers only read them."""
    if not hasattr(config, 'workerinput'):  # The main process (or a run without xdist), not a worker.
        _build_app()


def _empty_database():
    """Delete every row (much faster than dropping tables); ids restart at 1 as in a new database."""
    db.session.remove()
    with db.engine.begin() as connection:
        for table in reversed(db.metadata.sorted_tables):
            connection.execute(table.delete())
        if connection.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").first():
            connection.exec_driver_sql('DELETE FROM sqlite_sequence')


@pytest.fixture(scope='session')
def _session_app():
    """Build the Flask app once per test session (per xdist worker).

    create_app() compiles ~230 routes and the stylesheet bundle, which used to cost
    most of the suite's run time when repeated for every test. Each test still gets
    an empty database and its own copy of the config; see `app` below.
    """
    app = _build_app()
    with app.app_context():
        db.create_all()
    yield app


@pytest.fixture
def app(_session_app):
    """The shared app with a fresh database, config and translation setup for this test."""
    app = _session_app
    config = dict(app.config)
    babel = app.extensions.get('babel')
    with app.app_context():
        _empty_database()

    yield app

    with app.app_context():
        db.session.remove()
    app.config.clear()
    app.config.update(config)
    if babel is None:
        app.extensions.pop('babel', None)
    else:
        app.extensions['babel'] = babel


@pytest.fixture
def fresh_app():
    """A brand-new app for the rare test that must change app setup (hooks, blueprints)."""
    app = _build_app()
    with app.app_context():
        db.create_all()
    yield app
    with app.app_context():
        db.session.remove()


@pytest.fixture
def app_with_babel(app):
    """The app. create_app now sets up Babel itself; this name stays for the tests that ask for it."""
    return app


@pytest.fixture
def client(app):
    """A test client for the app."""
    return app.test_client()


@pytest.fixture
def app_context(app):
    """Provide application context for tests."""
    with app.app_context():
        yield


@pytest.fixture
def runner(app):
    """A test runner for the app's Click commands."""
    return app.test_cli_runner()


@pytest.fixture(autouse=True)
def fresh_presence():
    """Every test starts with nobody connected (#424), so socket events never depend on test order."""
    import app.lib.presence as presence

    presence._presence = presence.Presence()
    yield presence._presence
    presence._presence = None


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """Socket and Discord limits are per process; a shared test app must not carry counts between tests."""
    from app.lib.socket_rate_limit import SocketRateLimiter

    SocketRateLimiter.reset_all()
    yield
