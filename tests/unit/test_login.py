"""The login page: Keep me logged in for 30 days (#663)."""

import re
from datetime import UTC, datetime, timedelta

import pytest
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
