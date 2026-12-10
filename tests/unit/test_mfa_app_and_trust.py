"""#583: computers a user trusts skip the code, and codes from an authenticator app instead of email."""

import time
from unittest.mock import patch

import pytest

from app.models import db, User, MFAChallenge, TrustedDevice
from app.lib.mfa import STEP, app_code, open_key, seal_key
from tests.unit.test_email_mfa import code, login, mfa  # noqa: F401

KEY = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
# The middle of a 30-second step, frozen: a test never sees the code change under it.
NOW = (int(time.time()) // STEP) * STEP + STEP // 2


@pytest.fixture(autouse=True)
def frozen_clock():
    with patch('app.lib.mfa.time.time', return_value=NOW):
        yield


def now_code(key=KEY, shift=0):
    return app_code(key, NOW // STEP + shift)


def signed_in(client):
    with client.session_transaction() as session:
        return session.get('_user_id') == '1'


def use_app(app, key=KEY):
    with app.app_context():
        user = db.session.get(User, 1)
        user.totp_secret = seal_key(key)
        db.session.commit()


def test_app_codes_follow_the_standard():
    """RFC 6238's test key and time (the SHA-1 vector, last six digits)."""
    import base64

    key = base64.b32encode(b'12345678901234567890').decode()
    assert app_code(key, 59 // 30) == '287082'
    assert app_code(key, 1111111109 // 30) == '081804'


def test_a_trusted_computer_skips_the_code_until_the_password_changes(mfa):
    app, client, send = mfa
    login(client)
    assert client.post('/mfa/verify', data={'code': code(send), 'trust': 'y'}).location.endswith('/account')
    cookie = client.get_cookie('kw_trusted_1')
    assert cookie and cookie.http_only
    with app.app_context():
        device = TrustedDevice.query.one()
        assert device.token_hash != cookie.value  # Only its hash is kept.
    client.get('/logout')
    send.reset_mock()
    assert login(client).location.endswith('/account')
    assert signed_in(client) and not send.called
    # Another browser, without the cookie, still needs a code.
    other = app.test_client()
    assert login(other).location.endswith('/mfa/verify') and not signed_in(other)
    # A new password ends the trust.
    client.get('/logout')
    with app.app_context():
        MFAChallenge.query.delete()  # The other browser's code: no wait before the next one.
        db.session.get(User, 1).password = 'password123'  # Rehashed: a new hash, the same password.
        db.session.commit()
    assert login(client).location.endswith('/mfa/verify') and not signed_in(client)


def test_without_trust_nothing_is_remembered(mfa):
    app, client, send = mfa
    login(client)
    client.post('/mfa/verify', data={'code': code(send)})
    assert client.get_cookie('kw_trusted_1') is None
    with app.app_context():
        assert TrustedDevice.query.count() == 0


def test_forget_all_trusted_computers(mfa):
    app, client, send = mfa
    login(client)
    client.post('/mfa/verify', data={'code': code(send), 'trust': 'y'})
    assert 'Forget all trusted computers' in client.get('/account/mfa').text
    assert client.post('/account/mfa/forget').location.endswith('/account/mfa')
    with app.app_context():
        assert TrustedDevice.query.count() == 0
    client.get('/logout')
    assert login(client).location.endswith('/mfa/verify')


def test_sign_in_with_the_app_code_once(mfa):
    app, client, send = mfa
    use_app(app)
    assert login(client).location.endswith('/mfa/verify')
    assert not send.called
    page = client.get('/mfa/verify').text
    assert 'authenticator app' in page and 'Email me a code instead' in page
    assert (
        client.post('/mfa/verify', data={'code': '000000' if now_code() != '000000' else '111111'}).status_code == 200
    )
    assert not signed_in(client)
    assert client.post('/mfa/verify', data={'code': now_code()}).location.endswith('/account')
    assert signed_in(client)
    # The same code can't sign in again (another browser, the next minute).
    other = app.test_client()
    login(other)
    other.post('/mfa/verify', data={'code': now_code()})
    assert not signed_in(other)


def test_app_attempts_are_limited(mfa):
    app, client, send = mfa
    use_app(app)
    login(client)
    bad = '000000' if now_code() != '000000' else '111111'
    for _ in range(5):
        client.post('/mfa/verify', data={'code': bad})
    client.post('/mfa/verify', data={'code': now_code()})
    assert not signed_in(client)


def test_email_code_instead_of_the_app(mfa):
    app, client, send = mfa
    use_app(app)
    login(client)
    assert client.post('/mfa/resend').location.endswith('/mfa/verify')
    assert send.call_count == 1
    assert 'Check your email' in client.get('/mfa/verify').text
    assert client.post('/mfa/verify', data={'code': code(send)}).location.endswith('/account')


def test_set_up_and_remove_the_app(mfa):
    app, client, send = mfa
    with app.app_context():
        db.session.get(User, 1).mfa_enabled = False
        db.session.commit()
    login(client)
    page = client.get('/account/mfa/app').text
    assert '<svg' in page and 'otpauth://totp/Kettlewright:mfa%40example.com?secret=' in page
    key = page.split('secret=')[1].split('&')[0]
    # The key waits in the session encrypted, not as typed.
    with client.session_transaction() as session:
        assert key not in str(dict(session))
    client.post('/account/mfa/app', data={'password': 'wrong', 'code': now_code(key)})
    with app.app_context():
        assert db.session.get(User, 1).totp_secret is None
    assert client.post('/account/mfa/app', data={'password': 'password123', 'code': now_code(key)}).location.endswith(
        '/account/mfa'
    )
    with app.app_context():
        user = db.session.get(User, 1)
        assert user.mfa_enabled and open_key(user.totp_secret) == key and key not in user.totp_secret
    assert 'Remove the app' in client.get('/account/mfa').text
    client.post('/account/mfa/app/remove', data={'password': 'password123'})
    with app.app_context():
        user = db.session.get(User, 1)
        assert user.totp_secret is None and user.mfa_enabled


def test_turning_verification_off_removes_the_app(mfa):
    app, client, send = mfa
    use_app(app)
    login(client)
    client.post('/mfa/verify', data={'code': now_code()})
    assert client.post('/account/mfa', data={'password': 'password123'}).location.endswith('/mfa/verify')
    client.post('/mfa/verify', data={'code': code(send)})
    with app.app_context():
        user = db.session.get(User, 1)
        assert not user.mfa_enabled and user.totp_secret is None and MFAChallenge.query.count() == 0


def test_an_unreadable_key_falls_back_to_email(mfa):
    """A changed SECRET_KEY can't read the stored key: sign-in sends an email code instead of locking the user out."""
    app, client, send = mfa
    with app.app_context():
        db.session.get(User, 1).totp_secret = 'not-a-sealed-key'
        db.session.commit()
    assert login(client).location.endswith('/mfa/verify')
    assert send.called
