from __future__ import annotations

from flask.typing import ResponseReturnValue
from datetime import datetime, UTC

from flask import Blueprint, render_template, redirect, url_for, request, flash, session, current_app
from markupsafe import Markup
from flask_login import login_user, login_required, fresh_login_required, confirm_login, logout_user, current_user
from app.lib.token_form import TokenForm
from app.forms import MFASettingsForm, MFACodeForm, MFAAppForm
from app.lib.mfa import (
    digest,
    issue_challenge,
    issue_app_challenge,
    pending_challenge,
    consume_challenge,
    device_trusted,
    trust_device,
    trusted_count,
    forget_devices,
    new_app_key,
    seal_key,
    open_key,
    code_step,
    app_link,
    qr_svg,
)
from app.lib.socket_rate_limit import SocketRateLimiter
from app.models import db, User
from app.forms import (
    LoginForm,
    RegistrationForm,
    PasswordResetRequestForm,
    PasswordResetForm,
    ResendConfirmationForm,
    PasswordUpdateForm,
    EmailUpdateForm,
    DeleteAccountForm,
)
from app.email import send_email
import os
from flask_babel import _
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from flask.sansio.blueprints import BlueprintSetupState
    from werkzeug.wrappers import Response as WerkzeugResponse

auth = Blueprint('auth', __name__)

require_signup_code = os.environ.get('REQUIRE_SIGNUP_CODE', 'False').lower() == 'true'  # converts string to boolean
signup_code = os.environ.get('SIGNUP_CODE', 'default')

# __________ User Login and Logout __________

# Tries at one account's password before it waits. By account, not by address: behind the site's proxy every visitor
# has the same one.
LOGIN_TRIES, LOGIN_WINDOW = 10, 600


@auth.record_once
def init_login_limiter(state: BlueprintSetupState) -> None:
    state.app.extensions['login_limiter'] = SocketRateLimiter(state.app.config.get('REDIS_URL'))


def tries_key(email: str, user: User | None) -> str:
    """By its password too, so a reset one starts a new count."""
    return digest(f'login:{email}:{user.password_hash if user else ""}')


def may_try_password(email: str, user: User | None) -> bool:
    """Counts a try at this email's password, whether or not it has an account (so the answer doesn't tell)."""
    try:
        limiter = current_app.extensions['login_limiter']
        return limiter.allow(tries_key(email, user), 'login', LOGIN_TRIES, LOGIN_WINDOW)
    except Exception:  # Redis is away: people can still log in.
        current_app.logger.exception('Login limiter unavailable')
        return True


def forget_password_tries(email: str, user: User) -> None:
    try:
        current_app.extensions['login_limiter'].forget(tries_key(email, user), 'login')
    except Exception:
        current_app.logger.exception('Login limiter unavailable')


@auth.route('/login', methods=['GET', 'POST'])
def login() -> ResponseReturnValue:
    # if already logged in, redirect to index
    if current_user.is_authenticated:
        return redirect(url_for('main.characters', username=current_user.username))

    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.lower()
        user = User.query.filter_by(email=email).first()
        if not may_try_password(email, user):
            flash(_('Too many tries. Wait ten minutes, or reset your password.'), 'error')
            return _login_page(form), 429
        if user is not None and user.confirmed == 0:
            flash(
                Markup(
                    'Please confirm your account before logging in. If you did not receive a confirmation link, please click <a href="/resend_confirmation" class="alert-link">here</a> to resend.'
                ),
                'error',
            )
        elif user is not None and user.verify_password(form.password.data):
            forget_password_tries(email, user)
            if user.confirmed:
                session.pop('mfa_pending', None)
                # A computer the user trusts skips the code (#583).
                if user.mfa_enabled and device_trusted(user):
                    return finish_login(user, form.remember_me.data, request.args.get('next'))
                if user.mfa_enabled and user.totp_secret and open_key(user.totp_secret):
                    # An authenticator app's code (#583): nothing to send.
                    session['mfa_pending'] = dict(
                        nonce=issue_app_challenge(user),
                        remember=bool(form.remember_me.data),
                        next=safe_next(request.args.get('next')),
                    )
                    return redirect(url_for('auth.mfa_verify'))
                if user.mfa_enabled:
                    try:
                        nonce = issue_challenge(user, 'login')
                    except ValueError as error:
                        flash(_(str(error)), 'error')
                        return _login_page(form), 503
                    if nonce is None:
                        flash(_('Please wait a minute before requesting another code.'), 'error')
                        return _login_page(form), 429
                    session['mfa_pending'] = dict(
                        nonce=nonce, remember=bool(form.remember_me.data), next=safe_next(request.args.get('next'))
                    )
                    return redirect(url_for('auth.mfa_verify'))
                return finish_login(user, form.remember_me.data, request.args.get('next'))
            else:
                flash(
                    Markup(
                        'Please confirm your account before logging in. If you did not receive a confirmation link, please click <a href="/resend_confirmation" class="alert-link">here</a> to resend.'
                    ),
                    'error',
                )
        else:
            flash(Markup('Invalid email or password.'), 'error')

    return _login_page(form)


def _login_page(form: LoginForm) -> str:
    """The login page, with Sign in with Google when it is set up."""
    from app.blueprints.google import enabled as google_enabled

    return render_template('auth/login.html', form=form, google=google_enabled(), google_form=TokenForm())


@auth.route('/logout')
@login_required
def logout() -> ResponseReturnValue:
    logout_user()
    return redirect(url_for('main.index'))


# __________ User Registration and Confirmation __________


@auth.route('/signup', methods=['GET', 'POST'])
def signup() -> ResponseReturnValue:
    use_captcha = False
    if os.environ.get('USE_CAPTCHA') == "True":
        use_captcha = True
    captcha_block = False
    if os.environ.get('CAPTCHA_BLOCK') == "True":
        captcha_block = True
    captcha_key = os.environ.get('CAPTCHA_KEY')

    form = RegistrationForm()
    if form.validate_on_submit():
        # Convert email to lowercase immediately after form validation
        form.email.data = form.email.data.lower()

        # Check if the username is restricted
        restricted_usernames = ["admin", "administrator", "guest"]
        if form.user_name.data.lower() in restricted_usernames:
            flash('This username is restricted. Please choose a different username.', 'error')
            return redirect(url_for('auth.signup'))

        # check if the email already exists in database
        user = User.query.filter_by(email=form.email.data.lower()).first()
        if user:
            flash('Email address already exists', 'error')
            return redirect(url_for('auth.signup'))

        # check if the username already exists in database
        user = User.query.filter_by(username=form.user_name.data).first()
        if user:
            flash('An account with this name already exists', 'error')
            return redirect(url_for('auth.signup'))

        # check captcha assessment
        if use_captcha:
            token = form.captcha_token.data
            project_id = os.environ.get('CAPTCHA_PROJECT_ID')
            api_key = os.environ.get('CAPTCHA_API_KEY')
            resp = {}
            # Without the keys there is nothing to ask: the check fails, as an unanswered request would.
            if token and project_id and api_key and captcha_key:
                import requests

                try:
                    resp = create_assessment(
                        project_id, captcha_key, api_key, token, 'signup', request.remote_addr or ''
                    )
                except (requests.RequestException, ValueError):
                    # Do not log the request URL or payload: they contain secrets.
                    current_app.logger.warning('reCAPTCHA assessment request failed')
            if not assessment_allows_signup(resp):
                current_app.logger.info('reCAPTCHA signup assessment rejected')
                if captcha_block:
                    flash(
                        'Signup try marked as risky by recaptcha. If this is a real signup, please contact administrator.',
                        'error',
                    )
                    return redirect(url_for('auth.signup'))

        # create a new user with the form data and hash the password
        new_user = User(email=form.email.data, username=form.user_name.data, password=form.password.data)
        new_user.end_sessions()  # Those of a deleted account whose number it gets.

        db.session.add(new_user)
        db.session.commit()

        # send email to new user
        token = new_user.generate_confirmation_token()

        assert new_user.email  # The signup form requires it.
        send_email(new_user.email, "Confirm Your Account", "auth/email/confirm", user=new_user, token=token)
        flash(
            Markup(
                'A confirmation email has been sent. If you did not receive a link, please click <a href="/resend_confirmation" class="alert-link">here</a> to resend'
            ),
            'success',
        )
        return redirect(url_for('auth.login'))

    return render_template(
        'auth/signup.html',
        form=form,
        require_signup_code=require_signup_code,
        use_captcha=use_captcha,
        captcha_key=captcha_key,
    )


@auth.route('/confirm/<token>')
def confirm(token: str) -> ResponseReturnValue:
    # returns user id if token is valid
    confirmed_id = User.confirm_email(token)
    # confirm account in db
    user = db.session.get(User, confirmed_id) if confirmed_id else None
    if user:  # A valid link for an account that still exists.
        user.confirmed = True
        db.session.commit()
        flash('You have confirmed your account! Please login to continue.', 'success')
        return redirect(url_for('auth.login'))
    else:
        flash(
            Markup(
                'The confirmation link is invalid or has expired. Please click <a href="/resend_confirmation" class="alert-link">here</a> to resend confirmation email.'
            ),
            'error',
        )
        return redirect(url_for('auth.login'))


@auth.route('/resend_confirmation', methods=['GET', 'POST'])
def resend_confirmation() -> ResponseReturnValue:
    form = ResendConfirmationForm()
    if form.validate_on_submit():
        email = form.email.data.lower()
        user = User.query.filter_by(email=form.email.data.lower()).first()
        if user:
            token = user.generate_confirmation_token()
            send_email(user.email, "Confirm Your Account", "auth/email/confirm", user=user, token=token)
            flash(f'A new confirmation email has been sent to {email}', 'success')
        else:
            flash('Email address does not exist', 'error')
    return render_template('auth/resend_confirmation.html', form=form)


# __________ User Forgot Password __________


@auth.route('/reset', methods=['GET', 'POST'])
def password_reset_request() -> ResponseReturnValue:
    if not current_user.is_anonymous:
        return redirect(url_for('main.index'))
    form = PasswordResetRequestForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data.lower()).first()
        if user:
            token = user.generate_reset_token()
            send_email(user.email, 'Reset Your Password', 'auth/email/reset_password', user=user, token=token)
            flash('An email with instructions to reset your password has been sent to you.', 'success')
        else:
            flash('Email address does not exist', 'error')

        return redirect(url_for('auth.login'))
    return render_template('auth/reset_password_request.html', form=form)


@auth.route('/reset/<token>', methods=['GET', 'POST'])
def password_reset(token: str) -> ResponseReturnValue:
    if not current_user.is_anonymous:
        return redirect(url_for('main.index'))
    if User.from_reset_token(token) is None:
        flash('This link has expired or was already used. Ask for a new one.', 'error')
        return redirect(url_for('auth.password_reset_request'))
    form = PasswordResetForm()
    if form.validate_on_submit() and User.reset_password(token, form.password.data):
        db.session.commit()
        flash('Your password has been updated.', 'success')
        return redirect(url_for('auth.login'))
    return render_template('auth/reset_password.html', form=form)


# __________ User Update Email or Password __________
@auth.route('/account', methods=['GET', 'POST'])
@login_required
def account() -> ResponseReturnValue:
    from app.blueprints.google import enabled as google_enabled

    return render_template(
        'auth/account.html',
        username=current_user.username,
        email=current_user.email,
        google=google_enabled(),
        google_form=TokenForm(),
    )


@auth.route('/change_password', methods=['GET', 'POST'])
@login_required
def change_password() -> ResponseReturnValue:
    form = PasswordUpdateForm()
    if form.validate_on_submit():
        if current_user.verify_password(form.old_password.data):
            current_user.password = form.password.data
            db.session.commit()
            # Every other session has ended; this browser stays logged in, for as long as it had asked to.
            login_user(current_user._get_current_object(), remember='remember_token' in request.cookies)
            flash('Your password has been updated.', 'success')
            return redirect(url_for('auth.account'))
        else:
            flash('Invalid password.', 'error')
        return redirect(url_for('auth.change_password'))
    elif form.submit2.data:
        for errors in form.errors.values():
            for error in errors:
                flash(error, 'error')
    return render_template('auth/change_password.html', form=form)


@auth.route('/change_email', methods=['GET', 'POST'])
@login_required
def change_email() -> ResponseReturnValue:
    if current_user.mfa_enabled:
        flash(_('Disable email verification before changing your email address.'), 'error')
        return redirect(url_for('auth.mfa_settings'))
    form = EmailUpdateForm()

    if form.validate_on_submit():
        # verify password
        if current_user.verify_password(form.password.data):
            # check to see if new email address in already in the db
            user = User.query.filter_by(email=form.email.data.lower()).first()
            if user:
                flash('Email address already exists', 'error')
                return redirect(url_for('auth.change_email'))
            else:
                current_user.email = form.email.data.lower()  # As login looks it up.
                db.session.commit()
                flash('Your email address has been updated.', 'success')
                return redirect(url_for('auth.account'))
        else:
            flash('Invalid password.', 'error')
        return redirect(url_for('auth.change_email'))
    elif form.submit1.data:
        for errors in form.errors.values():
            for error in errors:
                flash(error, 'error')

    return render_template('auth/change_email.html', form=form)


# __________ Delete account __________
@auth.route('/delete_account', methods=['GET', 'POST'])
@login_required
def delete_account() -> ResponseReturnValue:
    form = DeleteAccountForm()

    if form.validate_on_submit():
        # validate_on_submit() ensures method is POST and CSRF token is valid
        password = form.password.data  # Accessing data via form object

        # Verify if password is correct
        if current_user.verify_password(password):
            user_id = current_user.id

            # Logout before deleting to clear session
            logout_user()

            # Delete user from database
            user_to_delete = db.session.get(User, user_id)
            if user_to_delete:
                from app.lib.portraits import uploaded_portraits_of, delete_unreferenced_portrait
                from app.lib.material_images import remove_owner_images
                from app.lib.drawing_files import remove_pictures, shown_pictures

                from app.lib.party_utils import remove_character_from_party

                portraits, pictures = uploaded_portraits_of(user_id), shown_pictures()
                for character in user_to_delete.characters:
                    remove_character_from_party(character)
                db.session.delete(user_to_delete)
                db.session.commit()
                # Uploaded images go too, as the privacy policy says (#455), unless other content still shows them.
                for url in portraits:
                    delete_unreferenced_portrait(url)
                remove_owner_images(user_id)
                remove_pictures(pictures - shown_pictures())

            flash(_('Your account has been successfully deleted.'), 'success')
            return redirect(url_for('main.index'))
        else:
            flash(_('Invalid password. Account deletion cancelled.'), 'error')
            return redirect(url_for('auth.delete_account'))

    return render_template('auth/delete_account.html', form=form)


# ________________ CAPTCHA STUFF __________________________________
def assessment_allows_signup(assessment: dict[str, dict[str, Any] | None] | list[Any] | None) -> bool:
    if not isinstance(assessment, dict):
        return False
    token_properties = assessment.get('tokenProperties')
    risk_analysis = assessment.get('riskAnalysis')
    if not isinstance(token_properties, dict) or not isinstance(risk_analysis, dict):
        return False
    score = risk_analysis.get('score')
    # Higher scores mean lower risk. Keep the existing threshold of 0.7.
    return (
        token_properties.get('valid') is True
        and token_properties.get('action') == 'signup'
        and isinstance(score, (int, float))
        and not isinstance(score, bool)
        and 0.7 <= score <= 1.0
    )


def create_assessment(
    project_id: str,
    recaptcha_site_key: str,
    api_key: str,
    token: str,
    recaptcha_action: str,
    user_ip_address: str,
    # user_agent: str,
    # ja3: str,
) -> Any:
    import requests

    msg = {
        "event": {
            "token": token,
            "siteKey": recaptcha_site_key,
            # "userAgent": user_agent,
            "userIpAddress": user_ip_address,
            # "ja3": ja3,
            "expectedAction": recaptcha_action,
        }
    }
    url = f"https://recaptchaenterprise.googleapis.com/v1/projects/{project_id}/assessments?key={api_key}"
    response = requests.post(url, json=msg, timeout=10)
    response.raise_for_status()
    return response.json()


def safe_next(value: str | None) -> str | None:
    from urllib.parse import urlsplit

    if (
        not value
        or not value.startswith('/')
        or value.startswith('//')
        or '\\' in value
        or any(ord(c) < 32 for c in value)
    ):
        return None
    parsed = urlsplit(value)
    return value if not parsed.scheme and not parsed.netloc else None


def finish_login(user: User, remember: bool = False, destination: str | None = None) -> WerkzeugResponse:
    login_user(user, remember)
    user.last_login = datetime.now(UTC)
    db.session.commit()
    session.permanent = True
    return redirect(safe_next(destination) or url_for('main.characters', username=user.username))


@auth.route('/account/mfa', methods=['GET', 'POST'])
@fresh_login_required
def mfa_settings() -> ResponseReturnValue:
    form = MFASettingsForm()
    if form.validate_on_submit():
        if not current_user.verify_password(form.password.data):
            flash(_('Invalid password.'), 'error')
        else:
            try:
                nonce = issue_challenge(current_user, 'disable' if current_user.mfa_enabled else 'enable')
            except ValueError as error:
                flash(_(str(error)), 'error')
                return render_template('auth/mfa_settings.html', form=form, **_mfa_extras()), 503
            if nonce:
                session['mfa_pending'] = dict(nonce=nonce)
                return redirect(url_for('auth.mfa_verify'))
            flash(_('Please wait a minute before requesting another code.'), 'error')
    return render_template('auth/mfa_settings.html', form=form, **_mfa_extras())


def _mfa_extras() -> dict[str, Any]:
    """What the settings page shows besides the email codes (#583): the app, and the trusted computers."""
    return dict(
        app_form=TokenForm(),
        forget_form=TokenForm(),
        trusted=trusted_count(current_user),
        remove_form=MFASettingsForm(),
    )


@auth.route('/account/mfa/app', methods=['GET', 'POST'])
@fresh_login_required
def mfa_app() -> ResponseReturnValue:
    """Set up an authenticator app (#583): scan the QR code or type the key, then enter a code from the app.
    The key waits in the session, encrypted, until a code shows the app has it."""
    key = open_key(session['mfa_app_setup']) if session.get('mfa_app_setup') else None
    if key is None:
        key = new_app_key()
        session['mfa_app_setup'] = seal_key(key)
    form = MFAAppForm()
    if form.validate_on_submit():
        step = code_step(key, form.code.data)
        if not current_user.verify_password(form.password.data):
            flash(_('Invalid password.'), 'error')
        elif step is None:
            flash(_('That code does not match. Check the time on your phone, then try the newest code.'), 'error')
        else:
            current_user.totp_secret, current_user.totp_last_step = seal_key(key), step
            current_user.mfa_enabled = True
            db.session.commit()
            session.pop('mfa_app_setup', None)
            flash(_('Your authenticator app is set up. Sign-in now asks for its code.'), 'success')
            return redirect(url_for('auth.mfa_settings'))
    link = app_link(current_user, key)
    return render_template(
        'auth/mfa_app.html',
        form=form,
        qr=Markup(qr_svg(link)),
        link=link,
        key=[key[i : i + 4] for i in range(0, len(key), 4)],
    )


@auth.post('/account/mfa/app/remove')
@fresh_login_required
def mfa_app_remove() -> ResponseReturnValue:
    """Stop using the app (#583): codes come by email again."""
    form = MFASettingsForm()
    if form.validate_on_submit():
        if current_user.verify_password(form.password.data):
            current_user.totp_secret = current_user.totp_last_step = None
            db.session.commit()
            flash(_('Authenticator app removed. Sign-in codes come by email again.'), 'success')
        else:
            flash(_('Invalid password.'), 'error')
    return redirect(url_for('auth.mfa_settings'))


@auth.post('/account/mfa/forget')
@fresh_login_required
def mfa_forget() -> ResponseReturnValue:
    """Forget every trusted computer (#583): each asks for a code at its next sign-in."""
    if TokenForm().validate_on_submit():
        forget_devices(current_user)
        flash(_('No computer is trusted any more. Each one asks for a code at its next sign-in.'), 'success')
    return redirect(url_for('auth.mfa_settings'))


@auth.route('/mfa/verify', methods=['GET', 'POST'])
def mfa_verify() -> ResponseReturnValue:
    pending = session.get('mfa_pending', {})
    challenge = pending_challenge(pending.get('nonce'))
    if challenge is None:
        session.pop('mfa_pending', None)
        flash(_('Code expired or too many attempts. Please start again.'), 'error')
        return redirect(url_for('auth.mfa_settings' if current_user.is_authenticated else 'auth.login'))
    if challenge.purpose not in ('login', 'app') and (
        not current_user.is_authenticated or current_user.id != challenge.user_id
    ):
        session.pop('mfa_pending', None)
        return redirect(url_for('auth.login'))
    form = MFACodeForm()
    if form.validate_on_submit():
        result = consume_challenge(challenge.nonce, form.code.data)
        if result:
            user, purpose = result
            session.pop('mfa_pending', None)
            if purpose == 'login':
                response = finish_login(user, pending.get('remember', False), pending.get('next'))
                return trust_device(user, response) if form.trust.data else response
            flash(
                _('Email verification enabled.') if purpose == 'enable' else _('Email verification disabled.'),
                'success',
            )
            return redirect(url_for('auth.account'))
        flash(_('Invalid verification code.'), 'error')
    return render_template('auth/mfa_verify.html', form=form, resend_form=TokenForm(), purpose=challenge.purpose)


@auth.post('/mfa/resend')
def mfa_resend() -> ResponseReturnValue:
    if not TokenForm().validate_on_submit():
        return '', 400
    pending = session.get('mfa_pending', {})
    challenge = pending_challenge(pending.get('nonce'))
    if challenge is None:
        return redirect(url_for('auth.mfa_verify'))
    if challenge.purpose not in ('login', 'app') and (
        not current_user.is_authenticated or current_user.id != challenge.user_id
    ):
        return '', 403
    try:
        # Instead of the app's code (#583): a code by email, for a phone that's lost or not at hand.
        nonce = issue_challenge(challenge.user, 'login' if challenge.purpose == 'app' else challenge.purpose)
    except ValueError as error:
        flash(_(str(error)), 'error')
        return redirect(url_for('auth.mfa_verify'))
    if nonce:
        session['mfa_pending'] = dict(pending, nonce=nonce)
        flash(
            _('We emailed you a code.') if challenge.purpose == 'app' else _('A new verification code has been sent.'),
            'success',
        )
    else:
        flash(_('Please wait a minute before requesting another code.'), 'error')
    return redirect(url_for('auth.mfa_verify'))


@auth.route('/reauthenticate', methods=['GET', 'POST'])
@login_required
def reauthenticate() -> ResponseReturnValue:
    form = MFASettingsForm()
    if form.validate_on_submit():
        if current_user.verify_password(form.password.data):
            confirm_login()
            return redirect(safe_next(request.args.get('next')) or url_for('auth.mfa_settings'))
        flash(_('Invalid password.'), 'error')
    return render_template('auth/reauthenticate.html', form=form)
