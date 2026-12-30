"""The login page: Keep me logged in for 30 days (#663)."""

import importlib.util
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from werkzeug.http import parse_date

from app.models import User, db

COOKIE = 'remember_token'


@pytest.fixture
def site(app_with_babel):
    with app_with_babel.app_context():
        user = User(id=1, username='ann', email='ann@example.com', confirmed=True)
        user.password = 'password123'
        db.session.add(user)
        db.session.commit()
    return app_with_babel


def sign_in(client, **extra):
    return client.post('/login', data=dict(email='ann@example.com', password='password123', **extra))


def end_session(client):
    """As after 24 hours, or closing the browser."""
    client.delete_cookie('session')


def test_the_login_page_offers_it_unticked(site):
    page = site.test_client().get('/login').get_data(as_text=True)
    box = page[page.index('class="login-remember"') :].partition('</label>')[0]
    assert 'name="remember_me"' in box and 'type="checkbox"' in box and 'checked' not in box
    assert 'Keep me logged in for 30 days' in box


def test_ticked_the_browser_stays_logged_in_for_30_days(site):
    client = site.test_client()
    response = sign_in(client, remember_me='y')
    (cookie,) = [value for value in response.headers.getlist('Set-Cookie') if value.startswith(COOKIE)]
    expires = parse_date(re.search(r'Expires=([^;]+)', cookie).group(1))
    assert timedelta(days=29) < expires - datetime.now(UTC) <= timedelta(days=30) and 'HttpOnly' in cookie
    end_session(client)
    assert client.get('/account').status_code == 200
    client.get('/logout')  # Logging out forgets it.
    assert client.get_cookie(COOKIE) is None
    assert client.get('/account').status_code == 302


def test_left_alone_the_login_ends_with_the_session(site):
    client = site.test_client()
    sign_in(client)
    assert client.get_cookie(COOKIE) is None and client.get('/account').status_code == 200
    end_session(client)
    assert client.get('/account').status_code == 302


def test_a_new_email_with_capitals_still_logs_in(site):
    client = site.test_client()
    sign_in(client)
    form = dict(password='password123', email='Ann.New@Example.com', email2='Ann.New@Example.com', submit1='y')
    assert client.post('/change_email', data=form).location == '/account'
    with site.app_context():
        assert db.session.get(User, 1).email == 'ann.new@example.com'
    again = site.test_client()
    data = dict(email='Ann.New@Example.com', password='password123')
    assert again.post('/login', data=data).location == '/users/ann/characters/'


def test_the_migration_lowers_the_emails_that_had_capitals():
    path = Path('migrations/versions/675a02_lowercase_emails.py')
    spec = importlib.util.spec_from_file_location('lowercase_emails', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT UNIQUE)'))
        rows = "(1, 'Ann@Example.com'), (2, 'bob@example.com'), (3, 'Bob@example.com'), (4, NULL), (5, 'CARA@x.com')"
        connection.execute(text(f'INSERT INTO users VALUES {rows}'))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        emails = connection.execute(text('SELECT email FROM users ORDER BY id')).scalars().all()
    assert emails == ['ann@example.com', 'bob@example.com', 'Bob@example.com', None, 'cara@x.com']


def test_ten_wrong_passwords_and_the_account_waits(site):
    client = site.test_client()
    wrong = dict(email='Ann@example.com', password='nope')
    assert [client.post('/login', data=wrong).status_code for _ in range(10)] == [200] * 10
    refused = sign_in(client)  # Even the right one.
    assert refused.status_code == 429 and 'Too many tries' in refused.get_data(as_text=True)
    # Another account doesn't wait, and one that doesn't exist answers the same.
    nobody = dict(email='nobody@example.com', password='nope')
    assert [client.post('/login', data=nobody).status_code for _ in range(11)] == [200] * 10 + [429]


def test_after_resetting_the_password_the_account_no_longer_waits(site):
    client = site.test_client()
    for _ in range(11):
        client.post('/login', data=dict(email='ann@example.com', password='nope'))
    with site.app_context():
        token = db.session.get(User, 1).generate_reset_token()
    client.post(f'/reset/{token}', data=dict(password='password456', password2='password456'))
    assert client.post('/login', data=dict(email='ann@example.com', password='password456')).status_code == 302


def test_logging_in_starts_the_count_again(site):
    for _ in range(3):
        client = site.test_client()
        for _ in range(9):
            client.post('/login', data=dict(email='ann@example.com', password='nope'))
        assert sign_in(client).status_code == 302


def test_login_works_while_the_limiter_is_down(site, monkeypatch):
    def down(*args):
        raise ConnectionError('Redis is away')

    monkeypatch.setattr(site.extensions['login_limiter'], 'allow', down)
    monkeypatch.setattr(site.extensions['login_limiter'], 'forget', down)
    assert sign_in(site.test_client()).status_code == 302
