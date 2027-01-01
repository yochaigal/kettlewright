"""The pictures of maps, whiteboards and party notes' drawings: each a file of its own, named after its contents.

They used to be written into the drawing (data URLs in its JSON). So every page with a map sent them again, every stroke
on a whiteboard read and wrote them all again, and each campaign that added a module had its own copy. Now a drawing says
where each picture is, browsers keep it for good (another picture has another address), and one used many times is
stored once.

Like a portrait's, an address shows its picture to whoever has it, without signing in. Nobody can guess one: it is the
SHA-256 of the picture."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flask import abort, current_app, g
from werkzeug.exceptions import BadRequest

from app.lib.aside import run_aside
from app.lib.files import write_whole
from app.lib.portraits import portrait_directory

if TYPE_CHECKING:
    from collections.abc import Generator

    from flask import Flask

PREFIX = '/drawing-images/'
ADDRESS = re.compile(PREFIX + r'([0-9a-f]{64}\.(png|jpeg|webp|gif))')
FORMATS = {'image/png': 'PNG', 'image/jpeg': 'JPEG', 'image/webp': 'WEBP', 'image/gif': 'GIF'}
MAX_PIXELS = 25_000_000
DAY = 24 * 3600


def picture_folder(app: Flask | None = None) -> Path:
    if app is None:
        if 'pictures_apart' in g:
            return g.pictures_apart
        app = current_app
    return Path(app.config.get('DRAWING_IMAGE_FOLDER', portrait_directory(app).parent / 'drawing-images'))


def keep_picture(data_url: Any, mime: Any) -> dict[str, Any]:
    """Check a picture that was sent whole and keep it: its type, address and size."""
    prefix = f'data:{mime};base64,'
    if str(mime) not in FORMATS or not isinstance(data_url, str) or not data_url.startswith(prefix):
        abort(400, 'Use PNG, JPEG, WebP or GIF images.')

    from PIL import Image

    try:
        content = base64.b64decode(data_url[len(prefix) :], validate=True)
        with Image.open(io.BytesIO(content)) as image:
            if image.format != FORMATS[mime] or image.width * image.height > MAX_PIXELS:
                abort(400, 'Invalid or oversized drawing image.')
            image.verify()
    except (ValueError, OSError, binascii.Error, Image.DecompressionBombError):
        abort(400, 'Invalid drawing image.')
    name = f'{hashlib.sha256(content).hexdigest()}.{mime.removeprefix("image/")}'
    path = picture_folder() / name
    try:
        os.utime(path)  # Kept already, for another drawing or an earlier one: remove_unused() goes by this date too.
    except FileNotFoundError:
        # On the disk before the drawing that names it is saved: this is its only copy.
        run_aside(partial(write_whole, path, content, synced=True))
        if 'pictures_apart' not in g:
            remove_unused()
    return {'mimeType': mime, 'dataURL': PREFIX + name, 'size': len(content)}


def picture_entry(file_id: str, file: Any, stored: dict[str, Any] | None = None) -> dict[str, Any]:
    """A picture as a drawing has it: where it is, not the picture. `stored` is what the drawing had under this id."""
    if not isinstance(file, dict):
        abort(400, 'Invalid drawing image.')
    url = file.get('dataURL')
    if stored is not None and stored.get('dataURL') == url:
        return stored  # As it was, even if its file got lost: the rest of the drawing can still be saved.
    address = ADDRESS.fullmatch(url) if isinstance(url, str) else None
    if address is None:
        kept = keep_picture(url, file.get('mimeType'))
    else:
        path = picture_folder() / address[1]
        try:
            os.utime(path)
            kept = {'mimeType': f'image/{address[2]}', 'dataURL': url, 'size': path.stat().st_size}
        except OSError:
            abort(400, 'Missing drawing image.')
    return {'id': file_id, 'created': 0, **kept}


@contextmanager
def pictures_apart() -> Generator[None]:
    """Inside, pictures are kept only until the end: files are being checked, not added."""
    with tempfile.TemporaryDirectory() as folder:
        g.pictures_apart = Path(folder)
        try:
            yield
        finally:
            del g.pictures_apart


WRITTEN = re.compile(r'"dataURL"\s*:\s*"(data:(image/(?:png|jpeg|webp|gif));base64,[A-Za-z0-9+/=]+)"')


def pictures_out(text: str) -> str:
    """A map file's text with its pictures kept and only their addresses in it, so the pictures of a whole archive are
    never in memory at once. One that isn't right stays, for validate_drawing() to say so."""

    def address(match: re.Match[str]) -> str:
        try:
            return f'"dataURL": "{keep_picture(match[1], match[2])["dataURL"]}"'
        except BadRequest:
            return match[0]

    return WRITTEN.sub(address, text)


def with_pictures(drawing: dict[str, Any] | None) -> dict[str, Any] | None:
    """The drawing with its pictures written into it, for an archive: no other server has them. One whose file was lost
    is left out, and so is what showed it."""
    if not drawing or not drawing.get('files'):
        return drawing
    files = {}
    for key, file in drawing['files'].items():
        url = file['dataURL']
        if address := ADDRESS.fullmatch(url):
            try:
                content = (picture_folder() / address[1]).read_bytes()
            except OSError:
                continue
            url = f'data:{file["mimeType"]};base64,{base64.b64encode(content).decode()}'
        files[key] = {**{name: value for name, value in file.items() if name != 'size'}, 'dataURL': url}
    elements = [item for item in drawing['elements'] if item['type'] != 'image' or item.get('fileId') in files]
    return {**drawing, 'elements': elements, 'files': files}


def shown_pictures() -> set[str]:
    """The names of the files that drawings show."""
    from sqlalchemy import String, cast, select

    from app.models import ContentEntry, PartyMap, PointcrawlMap, db

    names: set[str] = set()
    with db.session.no_autoflush:
        for column in (PointcrawlMap.drawing, PartyMap.drawing, ContentEntry.drawing):
            text = cast(column, String)
            query = select(text).where(text.contains(PREFIX)).execution_options(yield_per=20)
            for drawing in db.session.scalars(query):
                names.update(match[1] for match in ADDRESS.finditer(str(drawing)))
    return names


def remove_pictures(names: set[str]) -> None:
    for name in names:
        try:
            (picture_folder() / name).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning('Could not remove picture %s', name, exc_info=True)


def remove_unused() -> None:
    """Remove the pictures that no drawing has shown for a month. Until then undo, or a copy of the database that is put
    back, still finds them. This runs when a new picture is kept, once a week at most."""
    folder, now = picture_folder(), time.time()
    # When each was first seen unused. It isn't in the folder: what is there can be opened by its address.
    record = folder.with_name(folder.name + '-unused.json')
    try:
        if now - record.stat().st_mtime < 7 * DAY:
            return
        since = json.loads(record.read_text())
    except (OSError, ValueError):
        since = {}
    shown, unused, old = shown_pictures(), {}, set()
    for path in folder.iterdir():
        try:
            kept = path.stat().st_mtime
        except OSError:  # Another request's, that isn't ready yet.
            continue
        if path.name in shown or now - kept < DAY:  # The drawing of one kept just now may not be saved yet.
            continue
        unused[path.name] = first = max(since.get(path.name, now), kept)
        if now - first > 30 * DAY:
            old.add(path.name)
    write_whole(record, json.dumps({name: first for name, first in unused.items() if name not in old}).encode())
    remove_pictures(old)
