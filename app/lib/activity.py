"""The party whiteboard as a Discord Activity (#423).

Discord shows an Activity in an iframe on <application id>.discordsays.com and forwards
requests to Kettlewright through its proxy. Cookies are unreliable there, so the Activity
signs in with the Embedded App SDK and then carries a signed token on every request:

- a *ticket* (two minutes) opens the board page for one party;
- the board page then sends a *session* token as `Authorization: Bearer …` on its requests
  and as the Socket.IO `auth`, for the rest of the game.

Tokens only work for the whiteboard of their party, never for the rest of the site, and
stop working when the player disconnects Discord or relinks another Discord account.

Discord's proxy follows redirects itself, against Kettlewright, instead of handing them to the
client. So nothing the Activity loads may be a redirect: esm.sh modules are served from here.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import tempfile
from pathlib import Path
from urllib.parse import quote

from flask import current_app, g, request, session
from itsdangerous import BadSignature, URLSafeTimedSerializer
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.user import User

SALT = 'kw-discord-activity'
TICKET_AGE = 120
SESSION_AGE = 12 * 3600

# Everything the whiteboard page asks the server for. Each is checked against the token's party. A request missing here
# works on the website and is refused in Discord (#682), so a new one on the board is added here too.
BOARD_ENDPOINTS = {
    'party.shared_map_scene',
    'party.shared_map_tokens',
    'party.shared_map_portraits',
    'party.shared_map_stats',
    'party.shared_map_monster_visibility',
    'party.shared_map_actor',
    'party.shared_map_character',
    'party.shared_map_roll_actors',
    'party.shared_map_actors',
    'party.shared_map_roll',
    'party.shared_map_sources',
    'party.shared_map_preview',
    'party.shared_map_import',
    'party.shared_map_fog',
    'party.warden_roll',
    'party.shared_map_sheets',
    'party.shared_map_sheet_action',
    # The selected token's HP, attributes and conditions (#682): a character's, and a monster's.
    'party.update_member_stat',
    'companions.stat',
    'party.shared_map_dungeon_drawing',
    'party.shared_map_articles',
    'party.shared_map_article',
    'party.shared_map_article_reveal',
}
BOARD_PAGE = 'activity.board'

# esm.sh modules import each other by root-relative paths ("/react@18.3.1/…"). Behind the
# Activity proxy those reach Kettlewright, which serves them from esm.sh (esm_module).
# esm.sh also serves Node polyfills such as /node/process.mjs.
ESM_PATH = re.compile(r'^((@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*@[^/]+(/|$)|node/[\w.-]+\.mjs$)', re.I)
ESM_ORIGIN = 'https://esm.sh'
ESM_TYPES = {'application/javascript', 'text/javascript', 'text/css', 'application/json', 'application/wasm'}
MAX_ESM_BYTES = 16 * 1024 * 1024


class EsmUnavailable(Exception):
    """esm.sh could not be reached or sent something that is not a module."""


# The whiteboard's bare imports, as root-relative esm.sh paths. `deps` pins React so that
# Excalidraw and the board share one React and one ReactDOM, as the import map does on the site.
ESM_IMPORTS = {
    'react': '/react@18.3.1',
    'react/jsx-runtime': '/react@18.3.1/jsx-runtime',
    'react-dom': '/react-dom@18.3.1?deps=react@18.3.1',
    'react-dom/client': '/react-dom@18.3.1/client?deps=react@18.3.1',
    'excalidraw': '/@excalidraw/excalidraw@0.18.0/dist/prod/index.js?deps=react@18.3.1,react-dom@18.3.1',
}
# The game-system engine's browser half (kettlewright.web), served by Kettlewright itself.
ENGINE_SPECIFIER = '#kettlewright'
_BARE = re.compile(
    r'''((?:\bfrom|\bimport)\s*\(?\s*)(['"])(%s)\2''' % '|'.join(map(re.escape, (*ESM_IMPORTS, ENGINE_SPECIFIER)))
)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt=SALT)


def issue(kind: str, user_id: int, party_id: int, discord_id: str, csrf: str | None = None) -> str:
    """A signed ticket or session token. Each carries its own CSRF secret (there is no cookie session)."""
    return _serializer().dumps(
        {'k': kind, 'u': user_id, 'p': party_id, 'd': discord_id, 'c': csrf or secrets.token_hex(20)}
    )


def read(token: str | None, kind: str) -> dict[str, Any] | None:
    """The token's claims, or None if it is invalid, expired, of another kind, or its Discord link is gone."""
    from app.models import DiscordAccount, db

    if not isinstance(token, str) or not token or len(token) > 1000:
        return None
    try:
        claims = _serializer().loads(token, max_age=TICKET_AGE if kind == 'ticket' else SESSION_AGE)
    except BadSignature:
        return None
    if not isinstance(claims, dict) or claims.get('k') != kind:
        return None
    account = db.session.get(DiscordAccount, claims.get('u'))
    if account is None or account.discord_id != claims.get('d'):
        return None
    return claims


def _request_party() -> int | None:
    party = (request.view_args or {}).get('party_id')
    if party is None and request.endpoint == 'party.warden_roll':
        party = request.form.get('party_id', type=int)
    elif party is None and request.endpoint == 'companions.stat':
        from app.models import Companion, db

        companion = db.session.get(Companion, (request.view_args or {}).get('companion_id'))
        party = companion.party_id if companion is not None else None  # A monster's party.
    return party


def load_request_user(req: Any) -> User | None:
    """Flask-Login request loader: a whiteboard request from the Activity, signed in by its token."""
    from app.models import User, db

    if req.endpoint == BOARD_PAGE:
        claims = read(req.args.get('ticket'), 'ticket')
    elif req.endpoint in BOARD_ENDPOINTS:
        header = req.headers.get('Authorization', '')
        claims = read(header[7:], 'session') if header.startswith('Bearer ') else None
    else:
        return None
    if claims is None or _request_party() != claims['p']:
        return None
    user = db.session.get(User, claims['u'])
    if user is None:
        return None
    # The page's CSRF tokens are made from, and checked against, the secret in its token.
    session['csrf_token'] = claims['c']
    g.activity = claims
    return user


def rewrite_imports(source: str) -> str:
    """Point the whiteboard's bare imports at esm.sh paths: Discord's CSP allows no inline import map."""
    from kettlewright.web import imports

    mapping = {**ESM_IMPORTS, **imports()}
    return _BARE.sub(lambda m: m.group(1) + m.group(2) + mapping[m.group(3)] + m.group(2), source)


def esm_directory() -> Path:
    return Path(current_app.config.get('ESM_CACHE_FOLDER', Path(current_app.instance_path) / 'esm'))


def esm_module(path: str, query: str = '') -> tuple[bytes, str] | None:
    """The esm.sh module at this path, as (body, content type), or None if esm.sh has none.

    The Activity cannot be redirected to Discord's /esm mapping (see above), so Kettlewright
    fetches the module once and keeps it on disk. The paths are versioned and esm.sh serves
    them as immutable, so a kept module stays valid. Raises EsmUnavailable when esm.sh fails
    or sends something else.
    """
    import requests

    url = ESM_ORIGIN + '/' + quote(path, safe='/@.,=-_~+') + ('?' + query if query else '')
    cached = esm_directory() / hashlib.sha256(url.encode()).hexdigest()
    try:
        kept_type, _, kept = cached.read_bytes().partition(b'\n')
        return kept, kept_type.decode()
    except OSError:
        pass
    try:
        # Redirects esm.sh makes are followed here, on the server, but must stay on esm.sh.
        with requests.get(url, timeout=10, stream=True) as response:
            if response.status_code == 404:
                return None
            content_type = response.headers.get('Content-Type', '')
            if (
                response.status_code != 200
                or not response.url.startswith(ESM_ORIGIN + '/')
                or content_type.split(';')[0].strip().lower() not in ESM_TYPES
            ):
                raise EsmUnavailable(f'esm.sh answered {response.status_code} {content_type!r}')
            received = bytearray()
            for chunk in response.iter_content(65536):
                received += chunk
                if len(received) > MAX_ESM_BYTES:
                    raise EsmUnavailable('esm.sh module too large')
    except requests.RequestException as error:
        raise EsmUnavailable(str(error)) from error
    body = bytes(received)
    temporary = None
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cached.parent, delete=False) as file:
            temporary = file.name
            file.write(content_type.encode() + b'\n' + body)
        os.replace(temporary, cached)
    except OSError:
        # Still serve it; the next request fetches it again.
        current_app.logger.warning('Unable to cache esm.sh module %s', path, exc_info=True)
        if temporary:
            Path(temporary).unlink(missing_ok=True)
    return body, content_type
