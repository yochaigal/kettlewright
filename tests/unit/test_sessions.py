"""A new password logs the account out everywhere else, and a deleted account's sessions open nothing."""

from unittest.mock import patch

import pytest

from app.models import User, db
from tests.unit.test_login import COOKIE, end_session, sign_in, site  # noqa: F401


def change_password(client, new='password456'):
    form = dict(old_password='password123', password=new, password2=new, submit2='y')
    return client.post('/change_password', data=form)


def test_a_new_password_logs_out_every_other_device(site):
    mine, other, remembered = (site.test_client() for _ in range(3))
    sign_in(mine)
    sign_in(other)
    sign_in(remembered, remember_me='y')
    end_session(remembered)
    assert change_password(mine).location == '/account'
    assert mine.get('/account').status_code == 200
    assert mine.get_cookie(COOKIE) is None  # It hadn't asked to be kept logged in.
    for client in (other, remembered):
        assert client.get('/account').location.startswith('/login')
    assert other.post('/login', data=dict(email='ann@example.com', password='password456')).status_code == 302
    assert other.get('/account').status_code == 200


def test_a_browser_kept_logged_in_still_is_after_changing_the_password(site):
    client = site.test_client()
    sign_in(client, remember_me='y')
    change_password(client)
    end_session(client)
    assert client.get('/account').status_code == 200


def test_a_wrong_current_password_ends_nothing(site):
    mine, other = site.test_client(), site.test_client()
    sign_in(mine)
    sign_in(other)
    form = dict(old_password='nope', password='password456', password2='password456', submit2='y')
    mine.post('/change_password', data=form)
    assert other.get('/account').status_code == 200


def test_a_reset_password_logs_out_everywhere(site):
    client = site.test_client()
    sign_in(client)
    with site.app_context():
        token = db.session.get(User, 1).generate_reset_token()
    form = dict(password='password456', password2='password456')
    assert site.test_client().post(f'/reset/{token}', data=form).location == '/login'
    assert client.get('/account').location.startswith('/login')


def test_an_old_session_does_not_open_a_new_account_with_the_same_number(site):
    old = site.test_client()
    sign_in(old)
    with site.app_context():
        db.session.delete(db.session.get(User, 1))
        db.session.commit()
    form = dict(user_name='bob', email='bob@example.com', password='password123', password2='password123')
    with patch('app.blueprints.auth.send_email'):
        site.test_client().post('/signup', data=form)
    with site.app_context():
        assert db.session.get(User, 1).username == 'bob'
    assert old.get('/account').location.startswith('/login')


@pytest.mark.parametrize('session_id', ['', 'x', '1.', '1.other', '99'])
def test_a_session_without_an_account_is_nobodys(site, session_id):
    client = site.test_client()
    with client.session_transaction() as session:
        session['_user_id'], session['_fresh'] = session_id, True
    assert client.get('/account').location.startswith('/login')
