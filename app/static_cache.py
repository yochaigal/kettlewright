"""Static files linked from templates carry their content's version (?v=), and browsers keep those for a year.

Without it every page view revalidates every image, stylesheet and icon it shows (one request each, if only for a
304). A changed file gets a new version, so a new URL; an old URL still answers, with the current file, uncached.

JavaScript modules stay unversioned: a page's modules import each other by relative path, and a browser runs a
module once per URL, so `x.js?v=1` from a template and `./x.js` from an import would run it twice. They keep
revalidating. The stylesheet bundles carry Flask-Assets' own version, and revalidate too."""

from __future__ import annotations

import hashlib
import os
from typing import TYPE_CHECKING, Any

from flask import request
from werkzeug.security import safe_join

if TYPE_CHECKING:
    from flask import Flask, Response

UNVERSIONED = ('.js', '.mjs')
CACHE_CONTROL = 'public, max-age=31536000, immutable'
_VERSIONS: dict[str, tuple[int, int, str]] = {}


def static_version(folder: str, filename: str) -> str | None:
    """A short hash of the file's content, kept until the file changes (mtime or size); None if it isn't a file."""
    path = safe_join(folder, filename)
    if path is None:
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    known = _VERSIONS.get(path)
    if known and known[:2] == (stat.st_mtime_ns, stat.st_size):
        return known[2]
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as file:
        version = hashlib.blake2b(file.read(), digest_size=5).hexdigest()
    _VERSIONS[path] = (stat.st_mtime_ns, stat.st_size, version)
    return version


def init_static_cache(app: Flask) -> None:
    folder = str(app.static_folder)
    # Outside debug the static files don't change while the app runs (uploads live in instance/), so each plain
    # url_for('static', filename=...) is built once: a page like the bestiary has hundreds.
    remember = not app.debug
    built: dict[tuple[str, str], str] = {}

    def url_for(endpoint: str, **values: Any) -> str:
        if endpoint != 'static' or 'v' in values:
            return app.url_for(endpoint, **values)
        filename = values.get('filename') or ''
        key = (request.script_root, filename) if remember and len(values) == 1 and request else None
        if key and (url := built.get(key)):
            return url
        if not filename.endswith(UNVERSIONED) and (version := static_version(folder, filename)):
            values['v'] = version
        url = app.url_for(endpoint, **values)
        if key:
            built[key] = url
        return url

    # Templates only: Flask-Assets calls flask.url_for and appends its own version.
    app.jinja_env.globals['url_for'] = url_for

    @app.after_request
    def cache_versioned_static(response: Response) -> Response:
        if (
            request.endpoint == 'static'
            and response.status_code in (200, 206, 304)
            and (asked := request.args.get('v'))
        ):
            filename = (request.view_args or {}).get('filename', '')
            if not filename.endswith(UNVERSIONED) and asked == static_version(folder, filename):
                response.headers['Cache-Control'] = CACHE_CONTROL
        return response
