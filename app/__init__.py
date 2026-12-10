import os
import logging
from flask_wtf.csrf import CSRFError, CSRFProtect
from flask import Flask, current_app, request
from flask_migrate import Migrate
from app.models import db
from flask_login import LoginManager, current_user
from flask_mail import Mail
from flask_socketio import SocketIO
from flask_cors import CORS
from .assets import compile_static_assets
from app.lib import consolidate_json_files
from datetime import datetime, timezone
from datetime import timedelta
from flask_babel import Babel
from flask_babel import _
from app.lib.translations import translate_term
import urllib.parse

UTC = timezone.utc

migrate = Migrate()
mail = Mail()


class CSRFProtectJSON(CSRFProtect):
    """Every POST, PUT, PATCH and DELETE needs the session's CSRF token: the form field csrf_token, an X-CSRFToken
    header (static/src/js/csrf.js adds it to HTMX and fetch), or, as FlaskForm reads it too, csrf_token in a JSON
    body (the whiteboard's saves). Exempt: requests signed another way (create_app)."""

    def _get_csrf_token(self):
        token = super()._get_csrf_token()
        if token is None and request.is_json:
            data = request.get_json(silent=True)
            token = data.get(current_app.config['WTF_CSRF_FIELD_NAME']) if isinstance(data, dict) else None
        return token if isinstance(token, str) else None


csrf = CSRFProtectJSON()


# Setup basic logging
logging.basicConfig(level=logging.INFO)

# Get allowed origins from BASE_URL and split to allow multiple origins
base_url = os.getenv('BASE_URL', 'http://127.0.0.1:8000')
allowed_origins = base_url.split(',')
# The whiteboard inside a Discord Activity (#423) is served from Discord's proxy, so its
# Socket.IO connection comes from that origin. It signs in with its own token, never a cookie.
discord_activity_origin = (f"https://{os.environ['DISCORD_APPLICATION_ID']}.discordsays.com"
                           if os.getenv('DISCORD_APPLICATION_ID') else None)
socket_origins = allowed_origins + ([discord_activity_origin] if discord_activity_origin else [])

# Check if Redis should be used
use_redis = os.getenv('USE_REDIS', 'False').lower() in ['true', '1', 't']
redis_url = os.getenv(
    'REDIS_URL', 'redis://127.0.0.1:6379/0') if use_redis else None
use_flask = os.getenv('USE_FLASK', 'False').lower() in [
    'true', '1', 't']  # Use Flask Server for local development

# Log whether Redis is being used
if use_redis:
    logging.info(f"Using Redis as a message queue: {redis_url}")
    socketio_config = {
        'manage_session': True,
        'cors_allowed_origins': socket_origins,
        'message_queue': redis_url
    }
else:
    logging.info("Not using Redis; falling back to local sessions.")
    socketio_config = {
        'manage_session': True,
        'cors_allowed_origins': socket_origins
    }


if use_flask:
    socketio_config['async_mode'] = 'threading'
else:
    socketio_config['async_mode'] = 'gevent'

socketio = SocketIO(**socketio_config)

# Determine locale
SUPPORTED_LOCALES = {'en'} | set(os.listdir(os.path.join(os.path.dirname(__file__), 'translations')))

def get_locale():
    # Babel raises UnknownLocaleError on an unknown code, so ignore anything we don't ship.
    lang = request.args.get('lang')
    if lang in SUPPORTED_LOCALES:
        return lang
    lang = request.cookies.get('kw_lang')
    if lang in SUPPORTED_LOCALES:
        return lang
    return "en"
    
_json_consolidated = False


def create_app():
    app = Flask(__name__)
    from app.lib.feature_access import init_feature_access
    init_feature_access(app)

    # Consolidate the JSON data once per process; tests build many apps.
    global _json_consolidated
    if not _json_consolidated:
        # The system's tables kept as one file per entry (kettlewright): backgrounds/ and generators/ in Cairn.
        from kettlewright import load
        folder = load().content.folder
        for name, output in (('backgrounds', 'background_data.json'), ('generators', 'event_data.json')):
            if folder is not None and (folder / name).is_dir():
                consolidate_json_files(str(folder / name), str(folder / name / output))
        _json_consolidated = True

    # Configure CORS using allowed origins
    # The public API (/api/v1) reads no cookies or user data, so any site may call it.
    CORS(app, resources={r"/api/v1/*": {"origins": "*"}, r"/*": {"origins": allowed_origins}})

    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY')
    if not app.config['SECRET_KEY']:
        # Without it Flask can't sign sessions or CSRF tokens: fail at start, not on the first sign-in.
        raise RuntimeError('Set SECRET_KEY (a long random string) in the environment.')
    # Cookies: never sent with another site's POST or embedded request, and only over HTTPS when the site is.
    secure = all(origin.strip().startswith('https://') for origin in allowed_origins)
    app.config.update(SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=secure, SESSION_COOKIE_HTTPONLY=True,
                      REMEMBER_COOKIE_SAMESITE='Lax', REMEMBER_COOKIE_SECURE=secure, REMEMBER_COOKIE_HTTPONLY=True)
    # A token lasts as long as the session it belongs to: a sheet or article left open for hours still saves.
    # No Referer check over HTTPS: the Discord Activity's requests come through Discord's proxy, and the token
    # (tied to the signed session) is the check that matters.
    app.config.update(WTF_CSRF_TIME_LIMIT=None, WTF_CSRF_SSL_STRICT=False)
    for key in ('APPLICATION_ID', 'PUBLIC_KEY', 'CLIENT_SECRET', 'BOT_TOKEN'):
        app.config['DISCORD_' + key] = os.environ.get('DISCORD_' + key, '')
    app.config['DISCORD_BASE_URL'] = os.environ.get('DISCORD_BASE_URL', base_url.split(',')[0])
    # Sign in with Google (app/blueprints/google.py): off unless both are set.
    app.config['GOOGLE_CLIENT_ID'] = os.environ.get('GOOGLE_CLIENT_ID', '')
    app.config['GOOGLE_CLIENT_SECRET'] = os.environ.get('GOOGLE_CLIENT_SECRET', '')
    app.config['GOOGLE_BASE_URL'] = os.environ.get('GOOGLE_BASE_URL', base_url.split(',')[0])
    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get(
        'SQLALCHEMY_DATABASE_URI')
    # The whiteboard's Load map waits until there are maps worth loading (#438).
    app.config['WHITEBOARD_LOAD_MAP'] = os.getenv('WHITEBOARD_LOAD_MAP', 'False').lower() in ('true', '1', 't')

    db.init_app(app)

    # db migrate
    migrate.init_app(app, db)

    # login
    login_manager = LoginManager()
    login_manager.login_view = 'auth.login'
    login_manager.refresh_view = 'auth.reauthenticate'
    login_manager.init_app(app)

    # flask-assets
    compile_static_assets(app)

    # Verification codes and SMTP credentials must not appear in debug logs.
    app.config['MAIL_DEBUG'] = False

    # Mail configuration
    app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER')
    app.config['MAIL_PORT'] = os.environ.get('MAIL_PORT')
    app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME')
    app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD')
    app.config['MAIL_USE_TLS'] = os.environ.get('MAIL_USE_TLS')

    mail.init_app(app)

    # Set the session timeout to 24 hours
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=24)

    # Initialize SocketIO with the app
    socketio.init_app(app)

    from app.models import User

    @login_manager.user_loader
    def load_user(user_id):
        # since the user_id is the primary key
        return db.session.get(User, int(user_id))

    # The whiteboard inside a Discord Activity has no cookie session; its requests carry a token (#423).
    from app.lib.activity import load_request_user
    login_manager.request_loader(load_request_user)

    @app.before_request
    def sign_in_the_activity_board():
        """The Activity's token puts the board's CSRF secret in the session (load_request_user): load the user before
        CSRFProtect checks the request. Registered before csrf.init_app, so it runs first."""
        from app.lib.activity import BOARD_ENDPOINTS
        if request.endpoint in BOARD_ENDPOINTS and request.headers.get('Authorization', '').startswith('Bearer '):
            current_user._get_current_object()

    csrf.init_app(app)

    @app.errorhandler(CSRFError)
    def csrf_refused(error):
        # JSON callers (the whiteboard) get the refusal they act on: renew the token and try again (#399).
        if request.is_json:
            return {'reason': 'csrf', 'message': error.description}, 400, {'Cache-Control': 'no-store'}
        return error.description, 400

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

    from .socket_events import register_socket_events
    register_socket_events(socketio)
    
    from app.lib.item_description import render_item_description
    app.add_template_filter(render_item_description, 'item_description')

    from app.lib.rich_content import render_content, render_inline
    app.add_template_filter(render_content, 'markdown')
    app.add_template_filter(render_inline, 'markdown_inline')

    # Convert end of line chars into HTML <br>
    @app.template_filter("eol2br")
    def eol2br_filter(text: str) -> str:
        return text.replace("\n","<br/>")
    
    # Sanitize single quote for JS calls
    @app.template_filter("squote2js")
    def squote2js_filter(text: str) -> str:
        return text.replace("'","’")
    
    # Translate
    @app.template_filter("tr")
    def tr_filter(text: str, context=None) -> str:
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
    def urldec_filter(text: str) -> str:
        if not text:
            return None
        return urllib.parse.unquote_plus(text)
    
    # URL decode
    @app.template_filter("urlenc")
    def urlenc_filter(text: str) -> str:
        if not text:
            return None
        return urllib.parse.quote_plus(text)
    
    # Truncate text to x chars
    @app.template_filter("trunc")
    def trunc_filter(text: str, len: int) -> str:
        return text[0:len]

    # sum 2 integers
    @app.template_filter("intsum")
    def intsum_filter(text, text2) -> str:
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
            
        return str(t1+t2)
    
    # Write error about party code
    @app.template_filter("party_code_error")
    def party_code_error_filter(text: str) -> str:
        if text == None:
            return None
        if text.startswith('Invalid last party code:'):
            return text
        return None
    
    @app.context_processor
    def inject_locale():
        from app.lib.generator_labels import generator_labels
        from app.lib.dice_feedback import pending_dice
        return dict(locale=get_locale(), generator_labels=generator_labels, pending_dice=pending_dice)

    # Dice rolled while building an htmx partial or before a redirect (app/lib/dice_feedback.py).
    @app.after_request
    def send_queued_dice(response):
        from app.lib.dice_feedback import send_queued_dice as send
        return send(response, request)

    # ?lang= only covers its own request; the HTMX and fetch calls a page makes
    # afterwards read the kw_lang cookie, so keep the cookie in step with it.
    @app.after_request
    def remember_lang_param(response):
        lang = request.args.get('lang')
        # API calls choose a language per request; they must not change the site's.
        if request.path.startswith('/api/'):
            return response
        if lang in SUPPORTED_LOCALES and request.cookies.get('kw_lang') != lang:
            response.set_cookie('kw_lang', lang, expires=datetime.now() + timedelta(days=180))
        return response

    return app




application = create_app()
babel = Babel(application, locale_selector=get_locale)
