"""Sign in with Google, for an account that linked its Google account from the account page."""

from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest

from app.models import db, User


@pytest.fixture
def site(app_with_babel):
    app = app_with_babel
    app.config.update(
        GOOGLE_CLIENT_ID='client-id',
        GOOGLE_CLIENT_SECRET='client-secret',
        GOOGLE_BASE_URL='https://kettlewright.example',
    )
    with app.app_context():
        for user_id, name in ((1, 'ann'), (2, 'bob')):
            user = User(
                id=user_id, username=name, email=f'{name}@example.com', confirmed=True, mfa_enabled=user_id == 2
            )
            user.password = 'password123'
            db.session.add(user)
        db.session.commit()
    return app


def google_says(sub='google-1', email='ann@gmail.com', verified=True):
    """Patch Google's token and userinfo endpoints."""
    token, info = MagicMock(), MagicMock()
    token.json.return_value = {'access_token': 'token'}
    info.json.return_value = {'sub': sub, 'email': email, 'email_verified': verified}
    return patch('app.blueprints.google.requests.post', return_value=token), patch(
        'app.blueprints.google.requests.get', return_value=info
    )


def signed_in(client):
    with client.session_transaction() as session:
        return session.get('_user_id')


def password_login(client, name='ann'):
    return client.post('/login', data=dict(email=f'{name}@example.com', password='password123'))


def go_to_google(client, url, **data):
    """Start the flow; returns Google's authorize URL parameters."""
    response = client.post(url, data=data)
    assert response.location.startswith('https://accounts.google.com/o/oauth2/v2/auth?')
    return {key: values[0] for key, values in parse_qs(urlsplit(response.location).query).items()}


def come_back(client, params, **extra):
    post, get = google_says(**extra)
    with post as token, get:
        response = client.get('/account/google/callback', query_string=dict(state=params['state'], code='code'))
    return response, token


def link(client, **extra):
    params = go_to_google(client, '/account/google', action='link')
    return come_back(client, params, **extra)


def test_link_then_sign_in_with_google(site):
    client = site.test_client()
    password_login(client)
    params = go_to_google(client, '/account/google', action='link')
    assert params['redirect_uri'] == 'https://kettlewright.example/account/google/callback'
    assert params['code_challenge_method'] == 'S256' and params['scope'] == 'openid email profile'
    response, token = come_back(client, params)
    assert response.location.endswith('/account')
    # The token request proves the PKCE verifier and uses the registered redirect URI.
    sent = token.call_args.kwargs['data']
    assert sent['code_verifier'] and sent['redirect_uri'] == params['redirect_uri']
    with site.app_context():
        ann = db.session.get(User, 1)
        assert (ann.google_sub, ann.google_email) == ('google-1', 'ann@gmail.com')
    assert 'Linked to ann@gmail.com' in client.get('/account').text

    other = site.test_client()
    assert 'Sign in with Google' in other.get('/login').text
    params = go_to_google(other, '/login/google?next=/account')
    response, _ = come_back(other, params)
    assert response.location.endswith('/account') and signed_in(other) == '1'


def test_an_unlinked_google_account_is_refused(site):
    """No sign-up through Google, and no match by email: ann's address at Google doesn't sign in as ann."""
    client = site.test_client()
    params = go_to_google(client, '/login/google')
    response, _ = come_back(client, params, sub='stranger', email='ann@example.com')
    assert response.location.endswith('/login') and signed_in(client) is None
    assert 'No Kettlewright account is linked' in client.get('/login').text


def test_google_skips_the_email_code(site):
    """bob has email verification on: Google's sign-in is the second step."""
    client = site.test_client()
    with site.app_context():
        db.session.get(User, 2).google_sub = 'google-bob'
        db.session.commit()
    with patch('app.email.send_email') as send:
        params = go_to_google(client, '/login/google')
        come_back(client, params, sub='google-bob')
        assert not send.called
    assert signed_in(client) == '2'


def test_google_skips_the_app_code_too(site):
    """bob uses an authenticator app: Google's sign-in still needs no code from it."""
    from app.lib.mfa import seal_key

    client = site.test_client()
    with site.app_context():
        bob = db.session.get(User, 2)
        bob.google_sub, bob.totp_secret = 'google-bob', seal_key('JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP')
        db.session.commit()
    params = go_to_google(client, '/login/google')
    response, _ = come_back(client, params, sub='google-bob')
    assert '/mfa/verify' not in response.location and signed_in(client) == '2'


def test_state_must_match_and_is_used_once(site):
    client = site.test_client()
    params = go_to_google(client, '/login/google')
    with site.app_context():
        db.session.get(User, 1).google_sub = 'google-1'
        db.session.commit()
    post, get = google_says()
    with post as token, get:
        assert client.get('/account/google/callback', query_string=dict(state='forged', code='code')).status_code == 400
        # The forged attempt used up the pending sign-in: the real state no longer works either.
        assert (
            client.get('/account/google/callback', query_string=dict(state=params['state'], code='code')).status_code
            == 400
        )
        assert not token.called
    assert signed_in(client) is None


def test_a_link_started_by_one_user_cannot_finish_as_another(site):
    client = site.test_client()
    password_login(client)
    params = go_to_google(client, '/account/google', action='link')
    with client.session_transaction() as session:
        session['_user_id'] = '2'
    response, _ = come_back(client, params)
    assert response.status_code == 400
    with site.app_context():
        assert User.query.filter(User.google_sub.isnot(None)).count() == 0


def test_one_google_account_links_one_kettlewright_account(site):
    client = site.test_client()
    password_login(client)
    link(client)
    with site.app_context():
        db.session.get(User, 2).mfa_enabled = False
        db.session.commit()
    bob = site.test_client()
    password_login(bob, 'bob')
    link(bob)
    with site.app_context():
        assert db.session.get(User, 2).google_sub is None
    assert 'linked to another Kettlewright account' in bob.get('/account').text


def test_unlink(site):
    client = site.test_client()
    password_login(client)
    link(client)
    client.post('/account/google', data={'action': 'unlink'})
    with site.app_context():
        ann = db.session.get(User, 1)
        assert ann.google_sub is None and ann.google_email is None


def test_an_old_session_reauthenticates_before_linking(site):
    client = site.test_client()
    with client.session_transaction() as session:
        session['_user_id'], session['_fresh'] = '1', False
    response = client.post('/account/google', data={'action': 'link'})
    assert '/reauthenticate' in response.location and response.location.endswith('next=/account')


def test_google_cancelled_or_unreachable(site):
    client = site.test_client()
    params = go_to_google(client, '/login/google')
    assert client.get(
        '/account/google/callback', query_string=dict(state=params['state'], error='access_denied')
    ).location.endswith('/login')
    params = go_to_google(client, '/login/google')
    with patch('app.blueprints.google.requests.post', side_effect=__import__('requests').ConnectionError):
        assert client.get(
            '/account/google/callback', query_string=dict(state=params['state'], code='c')
        ).location.endswith('/login')
    assert signed_in(client) is None


def test_off_without_credentials(site):
    site.config.update(GOOGLE_CLIENT_ID='', GOOGLE_CLIENT_SECRET='')
    client = site.test_client()
    assert 'Sign in with Google' not in client.get('/login').text
    assert client.post('/login/google').status_code == 404
    password_login(client)
    assert 'Link Google' not in client.get('/account').text
    assert client.post('/account/google', data={'action': 'link'}).status_code == 400
