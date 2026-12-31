"""Gzip for text responses (pages, JSON, CSS, JS, SVG) when the browser accepts it.

Pages are about a tenth of their size compressed. Static files are compressed once per version (path and mtime)
and kept, so serving them again costs no more than before; pages are compressed per response (a millisecond or
two). A proxy in front that compresses too sees Content-Encoding and leaves the body alone."""

from __future__ import annotations

import gzip
import os
from typing import TYPE_CHECKING

from flask import request
from werkzeug.security import safe_join

if TYPE_CHECKING:
    from flask import Flask, Response

MIN_SIZE = 1024  # below this the headers cost more than gzip saves
LEVEL = 4  # pages: about 4% larger than with zlib's default (6), in a little over half the time
STATIC_LEVEL = 9  # static files are compressed once
TYPES = {
    'text/html',
    'text/css',
    'text/plain',
    'text/markdown',
    'text/javascript',
    'application/javascript',
    'application/json',
    'application/manifest+json',
    'image/svg+xml',
}
_STATIC: dict[tuple[str, int], bytes] = {}
_STATIC_MAX_BYTES = 16 * 1024 * 1024
_static_bytes = 0


def _static_gzip(path: str) -> bytes | None:
    global _static_bytes
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (path, stat.st_mtime_ns)
    body = _STATIC.get(key)
    if body is None:
        with open(path, 'rb') as file:
            body = gzip.compress(file.read(), STATIC_LEVEL, mtime=0)
        if _static_bytes + len(body) > _STATIC_MAX_BYTES:
            _STATIC.clear()
            _static_bytes = 0
        _STATIC[key] = body
        _static_bytes += len(body)
    return body


def compress(response: Response) -> Response:
    if (
        response.status_code != 200
        or response.mimetype not in TYPES
        or 'Content-Encoding' in response.headers
        or 'gzip' not in request.headers.get('Accept-Encoding', '').lower()
    ):
        return response
    response.vary.add('Accept-Encoding')
    if response.direct_passthrough:
        # A file sent as it is (send_file): only the app's static files, whose path we know.
        if request.endpoint != 'static' or (response.content_length or 0) < MIN_SIZE:
            return response
        from flask import current_app

        path = safe_join(str(current_app.static_folder), (request.view_args or {}).get('filename', ''))
        body = _static_gzip(path) if path else None
        if body is None:
            return response
        if close := getattr(response.response, 'close', None):  # The file send_file opened.
            close()
        response.direct_passthrough = False
    elif response.is_streamed:
        return response
    else:
        data = response.get_data()
        if len(data) < MIN_SIZE:
            return response
        body = gzip.compress(data, LEVEL, mtime=0)
    response.set_data(body)
    response.headers['Content-Encoding'] = 'gzip'
    # Another representation, so the ETag is weak; If-None-Match still matches it (304s keep working).
    etag, weak = response.get_etag()
    if etag and not weak:
        response.set_etag(etag, weak=True)
    return response


def init_compression(app: Flask) -> None:
    app.after_request(compress)
