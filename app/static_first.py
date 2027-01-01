"""The app's own files (static/) and uploaded pictures, answered before Flask: a file needs no session, account or CSRF
check, and those took four times as long as the file itself.

Text is compressed once and kept in memory; pictures and fonts are read from the disk, which the system keeps at hand
by itself. An address with the file's version (?v=, app/static_cache.py), or named after what is in it (an upload's), is
kept by browsers and proxies for a year; any other is checked again by its ETag. The rest goes on to Flask: part of a
file, a page of another site that asks to read one (CORS), a file that isn't there."""

from __future__ import annotations

import gzip
import mimetypes
import os
import re
import stat
from collections.abc import Callable, Collection, Iterable, Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from werkzeug.security import safe_join
from werkzeug.utils import get_content_type
from werkzeug.wsgi import wrap_file

from app.compression import MIN_SIZE, TYPES
from app.static_cache import static_version

if TYPE_CHECKING:
    from flask import Flask

YEAR = 'public, max-age=31536000, immutable'
# What every browser is told about what the site sends (pages too: security_headers in app/__init__.py).
SECURITY_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    # Another site can't show a page in a frame and lead someone to click in it.
    'X-Frame-Options': 'SAMEORIGIN',
}
MAX_KEPT = 8 * 1024 * 1024  # The app's own text files take 2 MB compressed.
RECORD = 512  # About what a File takes, apart from its text.
mimetypes.add_type('application/vnd.excalidrawlib+json', '.excalidrawlib')  # The whiteboard's libraries.
UPLOAD = re.compile(r'([0-9a-f]{64})\.(?:png|jpeg|webp|gif)')  # An upload's name: the SHA-256 of what is in it.


class File(NamedTuple):
    changed: tuple[int, int]  # Its date and size: when they are others, so is the file.
    path: str
    version: str
    content_type: str
    packed: bytes | None  # Its text, compressed.
    lasting: bool  # Its address never has another file: it is named after what is in it.


class StaticFirst:
    """The WSGI app that answers for these folders, and passes everything else on."""

    def __init__(
        self,
        app: Callable[..., Iterable[bytes]],
        folders: dict[str, str],
        origins: Collection[str] = (),
        uploads: Mapping[str, Callable[[], Path]] | None = None,
    ) -> None:
        self.app = app
        self.folders = folders  # Each address's beginning and its folder.
        self.uploads = uploads or {}  # The same for uploaded pictures, whose folders are settings.
        self.origins = origins  # The site's own. Browsers say where a module is asked from, on its own pages too.
        self.kept: dict[str, File] = {}
        self.size = 0

    def find(self, address: str) -> File | None:
        for prefix, folder in self.folders.items():
            if address.startswith(prefix):
                return self.file(address, folder, address[len(prefix) :])
        for prefix, uploads in self.uploads.items():
            name = UPLOAD.fullmatch(address, len(prefix)) if address.startswith(prefix) else None
            if name:
                return self.file(address, str(uploads()), name[0], version=name[1])
        return None

    def file(self, address: str, folder: str, name: str, version: str | None = None) -> File | None:
        path = safe_join(folder, name)
        try:
            found = os.stat(path) if path else None
        except (OSError, ValueError):  # Not there, or not a file's name.
            return None
        if path is None or found is None or not stat.S_ISREG(found.st_mode):
            return None
        changed = (found.st_mtime_ns, found.st_size)
        file = self.kept.get(address)
        if file is None or file.changed != changed:
            lasting, version = version is not None, version or static_version(folder, name) or ''
            file = self.read(address, path, changed, version, lasting)
        return file

    def read(self, address: str, path: str, changed: tuple[int, int], version: str, lasting: bool) -> File:
        kind = mimetypes.guess_type(path)[0] or 'application/octet-stream'
        packed = None
        if kind in TYPES and changed[1] >= MIN_SIZE:
            with open(path, 'rb') as opened:
                packed = gzip.compress(opened.read(), mtime=0)
        size = RECORD + len(packed or b'')
        if self.size + size > MAX_KEPT:
            self.kept.clear()
            self.size = 0
        self.size += size
        file = self.kept[address] = File(changed, path, version, get_content_type(kind, 'utf-8'), packed, lasting)
        return file

    def __call__(self, environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        file = None
        origin = environ.get('HTTP_ORIGIN')
        ours = origin is None or origin in self.origins
        if environ['REQUEST_METHOD'] in ('GET', 'HEAD') and 'HTTP_RANGE' not in environ and ours:
            file = self.find(environ.get('PATH_INFO', ''))
        if file is None:
            return self.app(environ, start_response)
        etag = f'"{file.version}"'
        versioned = file.lasting or environ.get('QUERY_STRING') == f'v={file.version}'
        headers = [
            ('ETag', 'W/' + etag),  # Weak: the same for the file and its compressed form.
            ('Cache-Control', YEAR if versioned else 'no-cache'),
            *SECURITY_HEADERS.items(),
        ]
        differs = ['Accept-Encoding'] if file.packed is not None else []
        if origin is not None:
            headers.append(('Access-Control-Allow-Origin', origin))
            differs.append('Origin')
        if differs:
            headers.append(('Vary', ', '.join(differs)))
        if etag in environ.get('HTTP_IF_NONE_MATCH', ''):
            start_response('304 NOT MODIFIED', headers)
            return []
        packed = file.packed if 'gzip' in environ.get('HTTP_ACCEPT_ENCODING', '').lower() else None
        if packed is not None:
            headers.append(('Content-Encoding', 'gzip'))
        size = file.changed[1] if packed is None else len(packed)
        start_response('200 OK', [('Content-Type', file.content_type), ('Content-Length', str(size)), *headers])
        if environ['REQUEST_METHOD'] == 'HEAD':
            return []
        return wrap_file(environ, open(file.path, 'rb')) if packed is None else [packed]


def init_static_first(app: Flask) -> None:
    """Every static folder, the app's and its blueprints', and the uploads. Called last: once the blueprints are
    registered, and outside what Socket.IO put around the app."""
    from app.lib import drawing_files
    from app.lib.portraits import portrait_directory

    folders = {}
    for rule in app.url_map.iter_rules():
        blueprint, _, endpoint = rule.endpoint.rpartition('.')
        folder = app.blueprints[blueprint].static_folder if blueprint else app.static_folder
        if endpoint == 'static' and folder:  # Not the Activity's, which rewrites what it sends (activity.py).
            folders[rule.rule.partition('<')[0]] = str(folder)
    uploads = {
        '/portraits/': partial(portrait_directory, app),
        drawing_files.PREFIX: partial(drawing_files.picture_folder, app),
    }
    app.wsgi_app = StaticFirst(app.wsgi_app, folders, app.config['ALLOWED_ORIGINS'], uploads)  # type: ignore[method-assign]
