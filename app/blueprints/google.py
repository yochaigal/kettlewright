"""Sign in with Google, for an account that linked its Google account first.

A signed-in user links Google from the account page (and can unlink it). After that, "Sign in with Google" on the login
page signs in that account. A Google account that no Kettlewright account linked is refused: nobody signs up through
Google, and no account is matched by its email address, so a Google account with someone's address can't take over
their account. Google's sign-in is the second step itself, so it skips Kettlewright's verification code (email or app).

OAuth 2.0 authorization code flow with PKCE; `state` and the verifier wait in the session for 10 minutes. The identity
comes from Google's userinfo endpoint (`sub` is the account's stable id). Off unless GOOGLE_CLIENT_ID and
GOOGLE_CLIENT_SECRET are set; the redirect URI to register with Google is GOOGLE_BASE_URL + /account/google/callback.
"""

from __future__ import annotations

from flask.typing import ResponseReturnValue
import base64
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlencode

from flask import Blueprint, abort, current_app, flash, redirect, request, session, url_for
from flask_babel import _
from flask_login import current_user, login_fresh, login_required
from sqlalchemy.exc import IntegrityError

from app.lib.token_form import TokenForm
from app.models import User, db
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from werkzeug.wrappers import Response as WerkzeugResponse

google = Blueprint('google', __name__)
AUTHORIZE = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
USERINFO = 'https://openidconnect.googleapis.com/v1/userinfo'
LIFETIME = 600


def enabled() -> bool:
    return bool(current_app.config.get('GOOGLE_CLIENT_ID') and current_app.config.get('GOOGLE_CLIENT_SECRET'))


def callback_url() -> str:
    return current_app.config['GOOGLE_BASE_URL'].rstrip('/') + url_for('google.callback')


def _start(purpose: str, **extra: int | str | None) -> WerkzeugResponse:
    """Send the browser to Google, remembering why (link or login) in the session."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    session['google_oauth'] = dict(
        state=state, verifier=verifier, purpose=purpose, expires=int(time.time()) + LIFETIME, **extra
    )
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return redirect(
        AUTHORIZE
        + '?'
        + urlencode(
            dict(
                client_id=current_app.config['GOOGLE_CLIENT_ID'],
                response_type='code',
                scope='openid email profile',
                redirect_uri=callback_url(),
                state=state,
                code_challenge=challenge,
                code_challenge_method='S256',
                prompt='select_account',
            )
        )
    )


def _identity(code: str, verifier: str) -> dict[str, str | None]:
    """The Google account that signed in: {'sub': ..., 'email': ...}. Raises ValueError or requests errors."""
    import requests

    response = requests.post(
        TOKEN,
        data=dict(
            client_id=current_app.config['GOOGLE_CLIENT_ID'],
            client_secret=current_app.config['GOOGLE_CLIENT_SECRET'],
            grant_type='authorization_code',
            code=code,
            code_verifier=verifier,
            redirect_uri=callback_url(),
        ),
        timeout=5,
    )
    response.raise_for_status()
    token = response.json()['access_token']
    response = requests.get(USERINFO, headers={'Authorization': 'Bearer ' + token}, timeout=5)
    response.raise_for_status()
    identity = response.json()
    sub = identity.get('sub')
    if not isinstance(sub, str) or not sub.isascii() or not 1 <= len(sub) <= 255:
        raise ValueError('Invalid identity')
    email = identity.get('email') if identity.get('email_verified') else None
    return {'sub': sub, 'email': str(email)[:255] if email else None}


@google.post('/account/google')
@login_required
def link() -> ResponseReturnValue:
    """Link (or unlink) the signed-in user's Google account. Asks for the password again if the session is old."""
    if not TokenForm().validate_on_submit():
        abort(400)
    if not login_fresh():
        return redirect(url_for('auth.reauthenticate', next=url_for('auth.account')))
    if request.form.get('action') == 'unlink':
        current_user.google_sub = current_user.google_email = None
        db.session.commit()
        flash(_('Google unlinked. Sign in with your password.'), 'success')
        return redirect(url_for('auth.account'))
    if request.form.get('action') != 'link' or not enabled():
        abort(400)
    if current_user.google_sub:
        flash(_('A Google account is already linked. Unlink it before linking another.'), 'error')
        return redirect(url_for('auth.account'))
    return _start('link', user_id=current_user.id)


@google.post('/login/google')
def login() -> ResponseReturnValue:
    """Sign in with Google, for an account that linked it."""
    if not TokenForm().validate_on_submit():
        abort(400)
    if current_user.is_authenticated:
        return redirect(url_for('main.characters', username=current_user.username))
    if not enabled():
        abort(404)
    from app.blueprints.auth import safe_next

    return _start('login', next=safe_next(request.args.get('next')))


@google.get('/account/google/callback')
def callback() -> ResponseReturnValue:
    import requests

    pending = session.pop('google_oauth', None)
    if (
        not pending
        or pending['expires'] < time.time()
        or not hmac.compare_digest(pending['state'], request.args.get('state', ''))
    ):
        abort(400)
    linking = pending['purpose'] == 'link'
    if linking and (not current_user.is_authenticated or current_user.id != pending.get('user_id')):
        abort(400)
    back = url_for('auth.account') if linking else url_for('auth.login')
    if request.args.get('error') or not request.args.get('code') or not enabled():
        flash(_('Google sign-in was cancelled. Please try again.'), 'error')
        return _no_referrer(redirect(back))
    try:
        identity = _identity(request.args['code'], pending['verifier'])
    except (requests.RequestException, ValueError, KeyError, TypeError):
        # Do not log OAuth responses, codes or tokens.
        flash(_('Unable to reach Google. Please try again.'), 'error')
        return _no_referrer(redirect(back))
    owner = User.query.filter_by(google_sub=identity['sub']).first()
    if linking:
        if owner is not None and owner.id != current_user.id:
            flash(_('That Google account is linked to another Kettlewright account.'), 'error')
        else:
            current_user.google_sub, current_user.google_email = identity['sub'], identity['email']
            try:
                db.session.commit()
                flash(_('Google linked. You can now sign in with Google.'), 'success')
            except IntegrityError:
                db.session.rollback()
                flash(_('That Google account is linked to another Kettlewright account.'), 'error')
        return _no_referrer(redirect(back))
    if owner is None or not owner.confirmed:
        flash(
            _(
                'No Kettlewright account is linked to that Google account. Sign in with your password, then link '
                'Google from your account page.'
            ),
            'error',
        )
        return _no_referrer(redirect(back))
    from app.blueprints.auth import finish_login

    session.pop('mfa_pending', None)
    return _no_referrer(finish_login(owner, False, pending.get('next')))


def _no_referrer(response: WerkzeugResponse) -> WerkzeugResponse:
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Cache-Control'] = 'no-store'
    return response
