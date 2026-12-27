"""Settings from the environment, read when the app is created (create_app), not when a module is imported."""

import os
from collections.abc import Mapping
from datetime import timedelta
from typing import Any


def flag(value: str | None, default: bool = False) -> bool:
    """An environment flag: True, true, 1 or t."""
    return default if value is None else value.lower() in ('true', '1', 't')


def from_env(environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    """Every setting create_app puts in app.config. SECRET_KEY is required."""
    secret_key = environ.get('SECRET_KEY')
    if not secret_key:
        # Without it Flask can't sign sessions or CSRF tokens: fail at start, not on the first sign-in.
        raise RuntimeError('Set SECRET_KEY (a long random string) in the environment.')
    origins = [origin.strip() for origin in environ.get('BASE_URL', 'http://127.0.0.1:8000').split(',')]
    use_redis = flag(environ.get('USE_REDIS'))
    # Cookies only over HTTPS when the site is (local development runs over http).
    secure = all(origin.startswith('https://') for origin in origins)
    application_id = environ.get('DISCORD_APPLICATION_ID', '')
    return dict(
        SECRET_KEY=secret_key,
        SQLALCHEMY_DATABASE_URI=environ.get('SQLALCHEMY_DATABASE_URI'),
        BASE_URL=origins[0],
        ALLOWED_ORIGINS=origins,
        # The whiteboard inside a Discord Activity (#423) is served from Discord's proxy, so its Socket.IO
        # connection comes from that origin. It signs in with its own token, never a cookie.
        DISCORD_ACTIVITY_ORIGIN=f'https://{application_id}.discordsays.com' if application_id else None,
        REDIS_URL=environ.get('REDIS_URL', 'redis://127.0.0.1:6379/0') if use_redis else None,
        # USE_FLASK: `flask run` in development (threads); production runs gunicorn with gevent.
        SOCKETIO_ASYNC_MODE='threading' if flag(environ.get('USE_FLASK')) else 'gevent',
        # Cookies: never sent with another site's POST or embedded request.
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=secure,
        SESSION_COOKIE_HTTPONLY=True,
        # Keep me logged in, on the login page (#663); its label says the days.
        REMEMBER_COOKIE_DURATION=timedelta(days=30),
        REMEMBER_COOKIE_SAMESITE='Lax',
        REMEMBER_COOKIE_SECURE=secure,
        REMEMBER_COOKIE_HTTPONLY=True,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=24),
        # A CSRF token lasts as long as the session it belongs to: a sheet or article left open for hours still
        # saves. No Referer check over HTTPS: the Discord Activity's requests come through Discord's proxy, and the
        # token (tied to the signed session) is the check that matters.
        WTF_CSRF_TIME_LIMIT=None,
        WTF_CSRF_SSL_STRICT=False,
        DISCORD_APPLICATION_ID=application_id,
        DISCORD_PUBLIC_KEY=environ.get('DISCORD_PUBLIC_KEY', ''),
        DISCORD_CLIENT_SECRET=environ.get('DISCORD_CLIENT_SECRET', ''),
        DISCORD_BOT_TOKEN=environ.get('DISCORD_BOT_TOKEN', ''),
        DISCORD_BASE_URL=environ.get('DISCORD_BASE_URL', origins[0]),
        # Sign in with Google (app/blueprints/google.py): off unless both are set.
        GOOGLE_CLIENT_ID=environ.get('GOOGLE_CLIENT_ID', ''),
        GOOGLE_CLIENT_SECRET=environ.get('GOOGLE_CLIENT_SECRET', ''),
        GOOGLE_BASE_URL=environ.get('GOOGLE_BASE_URL', origins[0]),
        # The whiteboard's Load map waits until there are maps worth loading (#438).
        WHITEBOARD_LOAD_MAP=flag(environ.get('WHITEBOARD_LOAD_MAP')),
        # Where webassets keeps its cache; static/.webassets-cache when unset. Apps that run side by side from
        # one checkout (the test workers) each use their own, since webassets' cache writes are not safe to share.
        ASSETS_CACHE_DIR=environ.get('ASSETS_CACHE_DIR'),
        # Verification codes and SMTP credentials must not appear in debug logs.
        MAIL_DEBUG=False,
        MAIL_SERVER=environ.get('MAIL_SERVER'),
        MAIL_PORT=environ.get('MAIL_PORT'),
        MAIL_USERNAME=environ.get('MAIL_USERNAME'),
        MAIL_PASSWORD=environ.get('MAIL_PASSWORD'),
        MAIL_USE_TLS=environ.get('MAIL_USE_TLS'),
    )


def socketio_options(config: Mapping[str, Any]) -> dict[str, Any]:
    """Flask-SocketIO's options for this app's settings."""
    origins = config['ALLOWED_ORIGINS'] + (
        [config['DISCORD_ACTIVITY_ORIGIN']] if config['DISCORD_ACTIVITY_ORIGIN'] else []
    )
    options: dict[str, Any] = dict(
        manage_session=True, cors_allowed_origins=origins, async_mode=config['SOCKETIO_ASYNC_MODE']
    )
    if config['REDIS_URL']:
        options['message_queue'] = config['REDIS_URL']
    return options
