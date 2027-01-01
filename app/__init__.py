"""The Kettlewright app: create_app() builds it from the environment (app/config.py).

`app:application` (the Flask CLI and gunicorn, through wsgi.py) builds one on first use; importing this package
builds nothing.
"""

from werkzeug.wrappers import Response as WerkzeugResponse
from typing import Any
from flask.typing import ResponseReturnValue
import logging
import os
from datetime import datetime, timedelta, timezone

from flask import Flask, Response, g, has_request_context, request
import urllib.parse
from flask_cors import CORS
from flask_login import current_user
from flask_wtf.csrf import CSRFError

from app import config
from app.extensions import babel, csrf, db, init_migrations, login_manager, mail, socketio
from app.lib.parse_json import consolidate_json_files
from app.lib.translations import translate_term
from app.sqlite import use_wal

from .assets import compile_static_assets

__all__ = ['create_app', 'db', 'get_locale', 'mail', 'socketio']

UTC = timezone.utc

# The languages shipped in app/translations, and English.
SUPPORTED_LOCALES = {'en'} | set(os.listdir(os.path.join(os.path.dirname(__file__), 'translations')))


def get_locale() -> str:
    # Outside a request (CLI commands, background work, tests): English.
    if not has_request_context():
        return 'en'
    # Babel raises UnknownLocaleError on an unknown code, so ignore anything we don't ship.
    lang = request.args.get('lang')
    if lang in SUPPORTED_LOCALES:
        return lang
    lang = request.cookies.get('kw_lang')
    if lang in SUPPORTED_LOCALES:
        return lang
    return "en"


_json_consolidated = False


def consolidate_content() -> None:
    """Merge the system's tables kept as one file per entry (backgrounds/ and generators/ in Cairn) into the
    files the game reads (background_data.json, event_data.json; not in git). Once per process; create_app
    calls it, and so do the tests before any of them reads a table."""
    global _json_consolidated
    if _json_consolidated:
        return
    from kettlewright import load

    folder = load().content.folder
    for name, output in (('backgrounds', 'background_data.json'), ('generators', 'event_data.json')):
        if folder is not None and (folder / name).is_dir():
            consolidate_json_files(str(folder / name), str(folder / name / output))
    _json_consolidated = True


def create_app() -> Flask:
    app = Flask(__name__)
    if not app.debug:
        from app.templating import PageEnvironment

        app.jinja_environment = PageEnvironment  # ty: ignore[invalid-assignment]
    # Registered first, so it runs after every other after_request hook and sees the final body.
    from app.compression import init_compression

    init_compression(app)
    from app.lib.feature_access import init_feature_access

    init_feature_access(app)

    consolidate_content()

    app.config.update(config.from_env())

    # The public API (/api/v1) reads no cookies or user data, so any site may call it.
    CORS(app, resources={r"/api/v1/*": {"origins": "*"}, r"/*": {"origins": app.config['ALLOWED_ORIGINS']}})

    db.init_app(app)
    with app.app_context():
        use_wal(db.engine)
    init_migrations(app)

    login_manager.login_view = 'auth.login'
    login_manager.refresh_view = 'auth.reauthenticate'
    login_manager.init_app(app)

    compile_static_assets(app)
    from app.static_cache import init_static_cache

    init_static_cache(app)
    mail.init_app(app)
    babel.init_app(app, locale_selector=get_locale)

    options = config.socketio_options(app.config)
    logging.info('Socket.IO message queue: %s', 'Redis' if options.get('message_queue') else 'none (one process)')
    socketio.init_app(app, **options)

    from app.models import User

    @login_manager.user_loader
    def load_user(user_id: str) -> User | None:
        return User.from_session(user_id)

    # The whiteboard inside a Discord Activity has no cookie session; its requests carry a token (#423).
    from app.lib.activity import load_request_user

    login_manager.request_loader(load_request_user)

    @app.before_request
    def sign_in_the_activity_board() -> None:
        """The Activity's token puts the board's CSRF secret in the session (load_request_user): load the user before
        CSRFProtect checks the request. Registered before csrf.init_app, so it runs first."""
        from app.lib.activity import BOARD_ENDPOINTS

        if request.endpoint in BOARD_ENDPOINTS and request.headers.get('Authorization', '').startswith('Bearer '):
            current_user._get_current_object()

    csrf.init_app(app)

    @app.errorhandler(CSRFError)
    def csrf_refused(error: CSRFError) -> ResponseReturnValue:
        # JSON callers (the whiteboard) get the refusal they act on: renew the token and try again (#399).
        if request.is_json:
            return {'reason': 'csrf', 'message': error.description}, 400, {'Cache-Control': 'no-store'}
        return error.description or '', 400

    # The 403, 404 and 500 pages. Blueprints' own handlers (the API's) and CSRFError's come first.
    from app.errors import init_errors

    init_errors(app)

    # blueprint for auth routes
    from app.blueprints import auth as auth_blueprint

    # The game-system engine and its systems (kettlewright.web): their files, templates, and each page's system.
    from flask_babel import gettext
    from kettlewright.web import init_app as init_kettlewright

    # A system without web parts of its own (creation, PDF sheets) gets the app's plain ones.
    init_kettlewright(app, translate=gettext, fallback='app.lib.plain_web')

    app.register_blueprint(auth_blueprint)

    # blueprint for non-auth routes
    from .main import main as main_blueprint

    app.register_blueprint(main_blueprint)

    # blueprint for api routes
    from app.blueprints import api as api_blueprint

    app.register_blueprint(api_blueprint)

    # blueprint for partial character editors
    from app.blueprints import character_edit as character_edit_blueprint

    app.register_blueprint(character_edit_blueprint)

    # blueprint for marketplace dialog
    from app.blueprints import marketplace as marketplace_blueprint

    app.register_blueprint(marketplace_blueprint)

    # blueprint for party page
    from app.blueprints import party as party_blueprint

    app.register_blueprint(party_blueprint)

    # blueprint for generator

    # blueprint for character creation

    from app.blueprints.companions import companions

    app.register_blueprint(companions)

    from app.blueprints.discord import discord

    app.register_blueprint(discord)
    from app.blueprints.google import google

    app.register_blueprint(google)
    from app.blueprints.activity import activity

    app.register_blueprint(activity)
    from app.blueprints.ground import ground

    app.register_blueprint(ground)

    # A party's day in the game system's calendar (#147), for the party page.
    from app.lib.calendar import view as party_calendar

    app.add_template_global(party_calendar, 'party_calendar')
    from app.blueprints.campaigns import campaigns

    app.register_blueprint(campaigns)

    # The adventure database's page for creators (#559).
    from .blueprints.adventures import adventures

    app.register_blueprint(adventures)

    # The user guide, from docs/guide/ (#602).
    from .blueprints.guide import guide

    app.register_blueprint(guide)

    # Signed another way, and sent without a session: Discord's interactions (an Ed25519 signature) and the
    # Activity's sign-in (Discord's OAuth code).
    from app.blueprints.discord import interactions
    from app.blueprints.activity import token as activity_token

    csrf.exempt(interactions)
    csrf.exempt(activity_token)

    from app.static_first import SECURITY_HEADERS, init_static_first

    init_static_first(app)

    from .socket_events import register_socket_events

    register_socket_events(socketio, app.config['REDIS_URL'])

    from app.lib.item_description import render_item_description

    app.add_template_filter(render_item_description, 'item_description')

    from app.lib.rich_content import plain_text, render_content, render_inline

    app.add_template_filter(render_content, 'markdown')
    app.add_template_filter(render_inline, 'markdown_inline')
    app.add_template_filter(plain_text, 'plain')  # rich content as text, for a select's options

    # Convert end of line chars into HTML <br>
    @app.template_filter("eol2br")
    def eol2br_filter(text: str) -> str:
        return text.replace("\n", "<br/>")

    # Sanitize single quote for JS calls
    @app.template_filter("squote2js")
    def squote2js_filter(text: str) -> str:
        return text.replace("'", "’")

    # Translate
    @app.template_filter("tr")
    def tr_filter(text: str, context: str | None = None) -> str:
        return translate_term(text, context)

    # Cairn's creation pages, quick generator and traits sentence are its web plug-in's (system/cairn/web),
    # registered by kettlewright.web above.

    # The portrait picker's groups (#502)
    from app.lib.data import portrait_groups

    app.add_template_global(portrait_groups)

    # Every modal's close button: × in its top-right corner.
    from app.lib.modals import modal_close

    app.add_template_global(modal_close)

    # Scars whose effect the player applies when ready (#553): the sheet's Scars card lists them.
    from app.lib.scars import scar_effects, scar_summary, scar_table

    app.add_template_global(scar_effects)
    app.add_template_global(scar_summary)
    app.add_template_global(scar_table)

    # URL decode
    @app.template_filter("urldec")
    def urldec_filter(text: str | None) -> str | None:
        if not text:
            return None
        return urllib.parse.unquote_plus(text)

    # URL decode
    @app.template_filter("urlenc")
    def urlenc_filter(text: str | None) -> str | None:
        if not text:
            return None
        return urllib.parse.quote_plus(text)

    # Truncate text to x chars
    @app.template_filter("trunc")
    def trunc_filter(text: str, len: int) -> str:
        return text[0:len]

    # sum 2 integers
    @app.template_filter("intsum")
    def intsum_filter(text: Any, text2: Any) -> str:
        # Handle various input types (string, int, None)
        if isinstance(text, int):
            t1 = text
        elif text and str(text).strip():
            t1 = int(text)
        else:
            t1 = 0

        if isinstance(text2, int):
            t2 = text2
        elif text2 and str(text2).strip():
            t2 = int(text2)
        else:
            t2 = 0

        return str(t1 + t2)

    # Write error about party code
    @app.template_filter("party_code_error")
    def party_code_error_filter(text: str | None) -> str | None:
        if text is None:
            return None
        if text.startswith('Invalid last party code:'):
            return text
        return None

    from app.lib.generator_labels import generator_labels

    app.add_template_global(generator_labels)

    from app.lib import live_card

    app.add_template_global(live_card.state, 'card_state')
    app.add_template_global(live_card.free_slots)

    @app.context_processor
    def inject_locale() -> dict[str, Any]:
        from app.lib.dice_feedback import pending_dice

        return dict(locale=get_locale(), pending_dice=pending_dice)

    # Dice rolled while building an htmx partial or before a redirect (app/lib/dice_feedback.py).
    @app.after_request
    def send_queued_dice(response: WerkzeugResponse) -> WerkzeugResponse:
        from app.lib.dice_feedback import send_queued_dice as send

        return send(response, request)

    app.after_request(live_card.answer_with_cards)

    # A route that sets one of these itself keeps its own.
    @app.after_request
    def security_headers(response: Response) -> Response:
        for name, value in SECURITY_HEADERS.items():
            if not (name == 'X-Frame-Options' and g.get('framed_by_discord')):  # Discord does frame the Activity.
                response.headers.setdefault(name, value)
        return response

    # ?lang= only covers its own request; the HTMX and fetch calls a page makes
    # afterwards read the kw_lang cookie, so keep the cookie in step with it.
    @app.after_request
    def remember_lang_param(response: Response) -> Response:
        lang = request.args.get('lang')
        # API calls choose a language per request; they must not change the site's.
        if request.path.startswith('/api/'):
            return response
        if lang in SUPPORTED_LOCALES and request.cookies.get('kw_lang') != lang:
            response.set_cookie('kw_lang', lang, expires=datetime.now() + timedelta(days=180))
        return response

    return app


_application: Flask | None = None


def __getattr__(name: str) -> Flask:
    """`app:application` (Flask CLI, wsgi.py): the app, built on first use rather than when the package is imported."""
    global _application
    if name == 'application':
        if _application is None:
            _application = create_app()
        return _application
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
