"""Validate and normalize uploaded portraits into persistent instance storage."""

from __future__ import annotations

import hashlib
import re
from io import BytesIO
from pathlib import Path

from flask import current_app, url_for

from app.models import Character, Companion, db
from app.lib.aside import returning_memory, run_aside
from app.lib.translations import N_
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask import Flask
    from werkzeug.datastructures import FileStorage

MAX_PORTRAIT_BYTES = 2 * 1024 * 1024
SIDE = 256  # Of a kept portrait, a square.


def portrait_directory(app: Flask | None = None) -> Path:
    app = app or current_app
    return Path(app.config.get('PORTRAIT_UPLOAD_FOLDER', Path(app.instance_path) / 'portraits'))


def normalized(raw: bytes) -> bytes:
    """An uploaded picture as a square WebP of 256 pixels. ValueError says what is wrong with it."""
    # Serving existing uploads and cleaning up files do not need the image codec.
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(BytesIO(raw), formats=['PNG', 'JPEG', 'WEBP', 'GIF']) as file:
            image: Image.Image = file
            if image.width > 4096 or image.height > 4096:
                raise ValueError(N_('Image dimensions must not exceed 4096 × 4096 pixels.'))
            if image.mode not in ('L', 'LA', 'RGB', 'RGBA', 'CMYK'):  # Pillow shrinks a palette by dropping pixels.
                image = image.convert('RGBA')
            # Small first: each step below copies the picture, and a whole one of 4096 × 4096 took up to 330 MB. Pillow
            # unpacks a JPEG already smaller for this, and with this gap no bigger than it has to (a phone's photo: 2 MB
            # instead of 9). It is still twice the size kept, so the portrait comes out the same.
            scale = 2 * SIDE / min(image.size)
            if scale < 1:
                image.thumbnail((image.width * scale, image.height * scale), Image.Resampling.LANCZOS, reducing_gap=1.0)
            upright = ImageOps.exif_transpose(image).convert('RGBA')
            portrait = ImageOps.fit(upright, (SIDE, SIDE), method=Image.Resampling.LANCZOS)
            portrait.info.clear()
            output = BytesIO()
            # Re-encoding discards active content, metadata and animation.
            portrait.save(output, format='WEBP', quality=90)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError(N_('Choose a valid PNG, JPEG, WebP or GIF image.')) from error
    return output.getvalue()


def save_portrait(upload: FileStorage) -> str | None:
    raw = upload.stream.read(MAX_PORTRAIT_BYTES + 1)
    if len(raw) > MAX_PORTRAIT_BYTES:
        raise ValueError(N_('Choose an image smaller than 2 MB.'))
    with returning_memory():
        content = run_aside(normalized, raw)
    filename = hashlib.sha256(content).hexdigest() + '.webp'
    folder = portrait_directory()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    # Identical portraits share an immutable filename; never trust upload names.
    try:
        with path.open('xb') as file:
            file.write(content)
    except FileExistsError:
        pass
    return url_for('character_edit.uploaded_portrait', filename=filename)


def delete_unreferenced_portrait(previous_url: str | None) -> None:
    """Remove a replaced local upload only after its last character or companion reference is gone."""
    match = re.fullmatch(r'/portraits/([0-9a-f]{64}\.webp)', previous_url or '')
    if not match:
        return
    filename = match.group(1)
    # Also retain references written as absolute or URL-encoded links by imports.
    if Character.query.filter(Character.image_url.contains(filename)).first() is not None:
        return
    if Companion.query.filter(Companion.image_url.contains(filename)).first() is not None:
        return
    try:
        (portrait_directory() / filename).unlink(missing_ok=True)
    except OSError:
        # The new portrait is already committed; failed cleanup must not undo it.
        current_app.logger.warning('Could not remove replaced portrait %s', filename, exc_info=True)


def validate_portrait_reference(image_url: str, custom_image: bool) -> None:
    """Accept bundled portraits and passive HTTP links without fetching remote URLs."""
    from urllib.parse import urlsplit
    from app.lib.data import load_images

    if not isinstance(image_url, str) or len(image_url) > 512 or type(custom_image) is not bool:
        raise ValueError(N_('Choose a valid portrait.'))
    if not image_url:
        return
    if not custom_image:
        if image_url not in load_images(include_categories=True):
            raise ValueError(N_('Choose one of the predefined portraits.'))
        return
    if re.fullmatch(r'/portraits/[0-9a-f]{64}\.webp', image_url):
        return
    try:
        parsed = urlsplit(image_url)
        valid = (
            parsed.scheme in ('http', 'https')
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not any(char.isspace() or ord(char) < 32 for char in image_url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(N_('Enter an http or https image URL.'))


def uploaded_portraits_of(user_id: int) -> set[str]:
    """Uploaded portraits on a user's characters and companions, to clean up after deleting the account (#455)."""
    from app.models import Party

    characters = Character.query.filter_by(owner=user_id).all()
    character_ids = [c.id for c in characters]
    party_ids = [p.id for p in Party.query.filter_by(owner=user_id).all()]
    companions = Companion.query.filter(
        db.or_(Companion.character_id.in_(character_ids), Companion.party_id.in_(party_ids))
    ).all()
    hireling_ids = [c.id for c in companions if c.kind == 'hireling']
    companions += Companion.query.filter(Companion.hireling_id.in_(hireling_ids)).all() if hireling_ids else []
    return {item.image_url for item in [*characters, *companions] if item.image_url}
