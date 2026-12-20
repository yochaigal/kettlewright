from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Any, TYPE_CHECKING
from urllib.parse import quote

from flask import current_app, request
from app.models import db, MFAChallenge, TrustedDevice
from app.lib.translations import N_
from flask_babel import _

if TYPE_CHECKING:
    from app.models.user import User
    from nacl.secret import SecretBox
    from werkzeug.wrappers import Response as WerkzeugResponse

LIFETIME = 600
COOLDOWN = 60
MAX_ATTEMPTS = 5


def digest(value: str) -> str:
    return hmac.new(current_app.config['SECRET_KEY'].encode(), value.encode(), hashlib.sha256).hexdigest()


def binding(user: Any) -> str:
    return digest(f'{user.id}:{user.email}:{user.password_hash}:{bool(user.mfa_enabled)}')


def issue_challenge(user: Any, purpose: str) -> str | None:
    now = int(time.time())
    old = db.session.get(MFAChallenge, user.id)
    if old and now - old.sent_at < COOLDOWN:
        return None
    nonce = secrets.token_urlsafe(32)
    code = f'{secrets.randbelow(1000000):06d}'
    values: dict[Any, Any] = dict(
        nonce=nonce,
        code_hash=digest(nonce + ':' + code),
        binding=binding(user),
        purpose=purpose,
        expires=now + LIFETIME,
        sent_at=now,
        attempts=0,
    )
    if old:
        changed = (
            MFAChallenge.query.filter_by(user_id=user.id)
            .filter(MFAChallenge.sent_at <= now - COOLDOWN)
            .update(values, synchronize_session=False)
        )
        if not changed:
            db.session.rollback()
            return None
    else:
        db.session.add(MFAChallenge(user_id=user.id, **values))
    from sqlalchemy.exc import IntegrityError

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    from app.email import send_email

    try:
        send_email(
            user.email, _('Kettlewright verification code'), 'auth/email/mfa', code=code, user=user, synchronous=True
        )
    except Exception:
        MFAChallenge.query.filter_by(user_id=user.id, nonce=nonce).delete()
        db.session.commit()
        current_app.logger.warning('Unable to deliver MFA email')
        raise ValueError(N_('Unable to send a verification code. Please try again.')) from None
    return nonce


def issue_app_challenge(user: User) -> str:
    """A sign-in that waits for a code from the user's authenticator app (#583). Nothing is sent; the challenge keeps
    the attempt count and expiry. It never holds up an email code asked for instead (no cooldown)."""
    now = int(time.time())
    MFAChallenge.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    nonce = secrets.token_urlsafe(32)
    db.session.add(
        MFAChallenge(
            user_id=user.id,
            nonce=nonce,
            code_hash='',
            binding=binding(user),
            purpose='app',
            expires=now + LIFETIME,
            sent_at=0,
            attempts=0,
        )
    )
    db.session.commit()
    return nonce


def pending_challenge(nonce: str) -> MFAChallenge | None:
    challenge = MFAChallenge.query.filter_by(nonce=nonce).first() if nonce else None
    if (
        not challenge
        or challenge.expires <= int(time.time())
        or challenge.attempts >= MAX_ATTEMPTS
        or challenge.binding != binding(challenge.user)
    ):
        return None
    return challenge


def consume_challenge(nonce: str, code: str) -> tuple[User, str] | None:
    challenge = pending_challenge(nonce)
    if challenge is None:
        return None
    # The counter and one-time consumption live in the database, not a replayable cookie.
    changed = (
        MFAChallenge.query.filter_by(nonce=nonce)
        .filter(MFAChallenge.attempts < MAX_ATTEMPTS, MFAChallenge.expires > int(time.time()))
        .update({MFAChallenge.attempts: MFAChallenge.attempts + 1}, synchronize_session=False)
    )
    if not changed:
        db.session.rollback()
        return None
    if challenge.purpose == 'app':
        matched = check_app_code(challenge.user, code)
    else:
        matched = hmac.compare_digest(challenge.code_hash, digest(nonce + ':' + code))
    if not matched:
        db.session.commit()
        return None
    user, purpose = challenge.user, 'login' if challenge.purpose == 'app' else challenge.purpose
    removed = MFAChallenge.query.filter_by(nonce=nonce).delete(synchronize_session=False)
    if not removed:
        db.session.rollback()
        return None
    if purpose in ('enable', 'disable'):
        user.mfa_enabled = purpose == 'enable'
        if purpose == 'disable':
            user.totp_secret = user.totp_last_step = None
    db.session.commit()
    return user, purpose


# ----- An authenticator app (#583): time-based codes (RFC 6238), as Bitwarden or Google Authenticator make -----

STEP = 30
DRIFT = 1  # A code from the step before or after is accepted too: the phone's clock may be a little off.


def _box() -> SecretBox:
    from nacl.secret import SecretBox

    return SecretBox(hashlib.sha256(b'kettlewright-totp:' + current_app.config['SECRET_KEY'].encode()).digest())


def new_app_key() -> str:
    """A new key for an authenticator app, as it is typed in (base32, 32 characters)."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def seal_key(key: str) -> str:
    """The key as stored: encrypted with the site's secret, so the database alone can't make codes."""
    return base64.urlsafe_b64encode(_box().encrypt(key.encode())).decode()


def open_key(sealed: str) -> str | None:
    """The stored key, or None if it can't be read (the site's secret changed): the user signs in by email."""
    from nacl.exceptions import CryptoError

    try:
        return _box().decrypt(base64.urlsafe_b64decode(sealed.encode())).decode()
    except (CryptoError, ValueError, TypeError):
        return None


def app_code(key: str, step: int) -> str:
    """The six-digit code for a time step."""
    digest_ = hmac.new(base64.b32decode(key), struct.pack('>Q', step), hashlib.sha1).digest()
    offset = digest_[-1] & 0x0F
    return f'{(struct.unpack(">I", digest_[offset : offset + 4])[0] & 0x7FFFFFFF) % 1000000:06d}'


def code_step(key: str, code: str, after: int | None = None) -> int | None:
    """The time step the code is for (now, or one step either side), or None. A step at or before `after` (the
    last one used) doesn't count, so a code can't be used twice."""
    now = int(time.time()) // STEP
    for step in range(now - DRIFT, now + DRIFT + 1):
        if (after is None or step > after) and hmac.compare_digest(app_code(key, step), code or ''):
            return step
    return None


def check_app_code(user: User, code: str) -> bool:
    """Whether the code is the user's app's, unused; remembers its step. The caller commits."""
    key = open_key(user.totp_secret) if user.totp_secret else None
    step = code_step(key, code, user.totp_last_step) if key else None
    if step is None:
        return False
    user.totp_last_step = step
    return True


def app_link(user: Any, key: str) -> str:
    """The otpauth:// link an authenticator app reads (from the QR code, or tapped on the phone)."""
    return (
        f'otpauth://totp/Kettlewright:{quote(user.email or user.username or "")}'
        f'?secret={key}&issuer=Kettlewright&digits=6&period={STEP}'
    )


def qr_svg(text: str) -> str:
    """The text as a QR code, an inline SVG (black squares on white, with the quiet zone around it)."""
    from reportlab.graphics.barcode import qrencoder

    qr = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    qr.addData(text)
    qr.make()
    size, border = qr.getModuleCount(), 4
    path = ''.join(
        f'M{c + border} {r + border}h1v1h-1z'
        for r, row in enumerate(qr.modules or [])
        for c, dark in enumerate(row)
        if dark
    )
    full = size + 2 * border
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full} {full}" shape-rendering="crispEdges" '
        f'role="img"><rect width="{full}" height="{full}" fill="#fff"/><path d="{path}" fill="#000"/></svg>'
    )


# ----- Trusted computers (#583): a browser where the user chose to skip the code -----

TRUST_DAYS = 30


def trust_cookie(user: User) -> str:
    return f'kw_trusted_{user.id}'


def trust_device(user: User, response: WerkzeugResponse) -> WerkzeugResponse:
    """Trust this browser: it skips the code for TRUST_DAYS. Keeps only the cookie's hash."""
    now, token = int(time.time()), secrets.token_urlsafe(32)
    lifetime = TRUST_DAYS * 86400
    TrustedDevice.query.filter(TrustedDevice.user_id == user.id, TrustedDevice.expires <= now).delete(
        synchronize_session=False
    )
    db.session.add(
        TrustedDevice(
            user_id=user.id,
            token_hash=digest('trusted:' + token),
            binding=binding(user),
            created=now,
            expires=now + lifetime,
        )
    )
    db.session.commit()
    response.set_cookie(
        trust_cookie(user), token, max_age=lifetime, httponly=True, samesite='Lax', secure=request.is_secure, path='/'
    )
    return response


def device_trusted(user: User) -> bool:
    """Whether this browser is one the user trusts, still: not expired, and the same password, email and setting."""
    token = request.cookies.get(trust_cookie(user))
    if not token:
        return False
    device = TrustedDevice.query.filter_by(user_id=user.id, token_hash=digest('trusted:' + token)).first()
    return bool(device and device.expires > int(time.time()) and hmac.compare_digest(device.binding, binding(user)))


def trusted_count(user: Any) -> int:
    now, current = int(time.time()), binding(user)
    return sum(1 for device in user.trusted_devices if device.expires > now and device.binding == current)


def forget_devices(user: Any) -> None:
    """No computer is trusted any more: each one asks for a code again."""
    TrustedDevice.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    db.session.commit()
