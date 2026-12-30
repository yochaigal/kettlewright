"""The link in the Reset Password email works for an hour, and once."""

import time
from unittest.mock import patch

import pytest
from itsdangerous import URLSafeTimedSerializer

from app.models import User, db

ASK_AGAIN = '/reset'


@pytest.fixture
def site(app_with_babel):
    with app_with_babel.app_context():
        user = User(id=1, username='ann', email='ann@example.com', confirmed=True)
        user.password = 'password123'
        db.session.add(user)
        db.session.commit()
    return app_with_babel


def link(site):
    with site.app_context():
        return '/reset/' + db.session.get(User, 1).generate_reset_token()


def use(site, url, password='password456'):
    return site.test_client().post(url, data=dict(password=password, password2=password)).location


def has_password(site, password):
    with site.app_context():
        return db.session.get(User, 1).verify_password(password)


def test_the_link_changes_the_password(site):
    url = link(site)
    assert site.test_client().get(url).status_code == 200
    assert use(site, url) == '/login' and has_password(site, 'password456')


def test_it_works_once(site):
    url, other = link(site), link(site)
    use(site, url)
    for used in (url, other):  # Every link asked for before the change.
        assert use(site, used, 'password789') == ASK_AGAIN
    assert site.test_client().get(url).location == ASK_AGAIN
    assert has_password(site, 'password456')


def test_it_works_for_an_hour(site):
    url = link(site)
    with patch('itsdangerous.timed.time.time', return_value=time.time() + 3500):
        assert site.test_client().get(url).status_code == 200
    with patch('itsdangerous.timed.time.time', return_value=time.time() + 3700):
        assert use(site, url) == ASK_AGAIN
    assert has_password(site, 'password123')


def test_a_link_from_before_or_made_up_does_nothing(site):
    signed = URLSafeTimedSerializer(site.config['SECRET_KEY']).dumps
    for token in (signed({'reset': 1}), signed({'confirm': 1}), signed({'reset': 9, 'binding': ''}), signed([1]), 'x'):
        assert use(site, '/reset/' + token) == ASK_AGAIN
    assert has_password(site, 'password123')
