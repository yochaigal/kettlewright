"""Gzip for text responses (pages, JSON) when the browser accepts it.

Pages are about a third of their size compressed, or less. Each response is compressed as it is sent, in a tenth of a
millisecond with Intel's library; the app's own files, once and smaller (app/static_first.py). A proxy in front that
compresses too sees Content-Encoding and leaves the body alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

from flask import request
from isal import igzip

if TYPE_CHECKING:
    from flask import Flask, Response

MIN_SIZE = 1024  # below this the headers cost more than gzip saves
LEVEL = 2  # Of 3: pages 6% larger than with zlib's level 4, in a tenth of its time.
TYPES = {
    'text/html',
    'text/css',
    'text/plain',
    'text/markdown',
    'text/javascript',
    'application/javascript',
    'application/json',
    'application/manifest+json',
    'application/vnd.excalidrawlib+json',
    'image/svg+xml',
}


def compress(response: Response) -> Response:
    if (
        response.status_code != 200
        or response.mimetype not in TYPES
        or response.direct_passthrough
        or response.is_streamed
        or 'Content-Encoding' in response.headers
        or 'gzip' not in request.headers.get('Accept-Encoding', '').lower()
    ):
        return response
    response.vary.add('Accept-Encoding')
    data = response.get_data()
    if len(data) < MIN_SIZE:
        return response
    response.set_data(igzip.compress(data, LEVEL, mtime=0))
    response.headers['Content-Encoding'] = 'gzip'
    # Another representation, so the ETag is weak; If-None-Match still matches it (304s keep working).
    etag, weak = response.get_etag()
    if etag and not weak:
        response.set_etag(etag, weak=True)
    return response


def init_compression(app: Flask) -> None:
    app.after_request(compress)
