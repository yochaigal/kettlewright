from __future__ import annotations

from collections.abc import Mapping
from kettlewright import system
import os
import json
from .paths import app_static_path
from app.models import User, Character, db
from flask import abort, g, has_request_context
from sqlalchemy import bindparam, select
from sqlalchemy.orm import object_session
import bleach
from typing import Any, TypeVar, overload

T = TypeVar('T')


def load_scars() -> dict[str, str]:
    result = {}
    scars_data = system().content.read('scars', {'Scars': []})
    for s in scars_data["Scars"]:
        desc = s['description']
        name = s["name"]
        result[name] = desc
    return result


# Copies of other portraits (#538): humanoid/humanoidN.png is portraitN.webp again (humanoid0, default-portrait.webp).
# Characters may store their paths, so the files stay valid; the picker doesn't offer them twice.
DUPLICATE_PORTRAITS = frozenset(f'humanoid/humanoid{n}.png' for n in range(70))


def load_images(include_categories: bool = False) -> list[str]:
    image_folder = os.path.join(app_static_path(), 'images', 'portraits')
    image_files = [f for f in os.listdir(image_folder) if f.endswith('.webp')]
    if include_categories:
        from pathlib import Path

        image_files.extend(
            path.relative_to(image_folder).as_posix()
            for pattern in ('*/*.png', '*/*.webp')
            for path in Path(image_folder).glob(pattern)
        )
    return sorted(image_files, key=lambda image: ('/' in image, image))


# The portrait picker's groups (#502), and the Illustrated Bestiary tokens as a fifth. The files keep their folders, because characters, companions
# and monsters store paths such as 'monster/monster2.png'; only where the picker shows them changes.
PORTRAIT_GROUPS = ('humanoids', 'animals', 'monsters', 'objects', 'bestiary')
PORTRAIT_FOLDER_GROUPS = {
    '': 'humanoids',
    'humanoid': 'humanoids',
    'human-npcs-for-itmod': 'humanoids',
    'fairy': 'humanoids',
    'brute': 'humanoids',
    'aqua': 'animals',
    'beast': 'animals',
    'coldblooded': 'animals',
    'insect': 'animals',
    'monster': 'monsters',
    'undead': 'monsters',
    'green': 'monsters',
    'demonic': 'monsters',
    'large': 'monsters',
    'other': 'objects',
    'statues': 'objects',
    # Oozejar's Illustrated Bestiary, one token per Cairn monster (CC BY-SA 4.0; see the folder's LICENSE.md).
    'oozejar': 'bestiary',
}
PORTRAIT_GROUP_OVERRIDES = {
    # Large creatures: faces and giants are humanoids, real animals are animals, the rest stay monsters.
    **{f'large/large{n}.png': 'humanoids' for n in (1, 4, 6, 8, 12, 17, 18)},
    **{f'large/large{n}.png': 'animals' for n in (19, 22, 23)},  # Giant spider, mammoth, dinosaur.
    'large/large5.png': 'objects',  # A crystal ball on its stand.
    # Things, not creatures: helmet, sword, mace, rock, whirlwind.
    **{f'monster/monster{n}.png': 'objects' for n in (1, 2, 3, 17, 18)},
}


def portrait_groups(images: list[str]) -> list[tuple[str, list[Any]]]:
    """[(group, images)] for the portrait picker, in PORTRAIT_GROUPS order, each in the order given."""
    groups: dict[str, list[str]] = {group: [] for group in PORTRAIT_GROUPS}
    for image in images:
        if image in DUPLICATE_PORTRAITS:
            continue
        folder = image.split('/')[0] if '/' in image else ''
        group = PORTRAIT_GROUP_OVERRIDES.get(image) or PORTRAIT_FOLDER_GROUPS.get(folder, 'monsters')
        groups[group].append(image)
    return [(group, items) for group, items in groups.items() if items]


def load_omens() -> list[str]:
    result = []
    omens_data = system().content.read('omens', {'Omens': []})
    for s in omens_data["Omens"]:
        desc = s['description']
        result.append(desc)
    return result


def load_market() -> list[dict[str, Any]]:
    market_data = system().content.read('marketplace', {})
    return [
        dict(item, category=category, name=name)
        for category, items in market_data.items()
        for name, item in items.items()
    ]


# Written once: every part of a sheet asks for its character, and writing the question took longer than answering it.
CHARACTER = (
    select(User, Character)
    .join(Character, Character.owner == User.id)
    .where(User.username == bindparam('username'), Character.url_name == bindparam('url_name'))
    .limit(1)
)


def get_char_data(username: str, url_name: str) -> tuple[User, Character]:
    """A character by the names in its address, and its account; 404 without one. Asked for once in each request."""
    kept = g.setdefault('characters', {}) if has_request_context() else {}
    found = kept.get((username, url_name))
    if found is None or object_session(found[1]) is None:  # None: deleted since.
        row = db.session.execute(CHARACTER, {'username': username, 'url_name': url_name}).first()
        if row is None:
            abort(404)
        found = kept[username, url_name] = (row[0], row[1])
    return found


@overload
def sanitize_data(data: str) -> str: ...
@overload
def sanitize_data(data: T) -> T: ...


def sanitize_data(data: Any) -> Any:
    if isinstance(data, str):
        sanitized_value = bleach.clean(data)  # Sanitize strings
        return sanitized_value
    elif isinstance(data, list):
        # Recursively sanitize list items
        return [sanitize_data(item) for item in data]
    else:
        return data  # Booleans and numbers are returned as is


def _sanitize_string(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    sanitized_value = bleach.clean(value, tags=['p', 'b', 'i'], attributes={'a': ['href']}, strip=True)
    # Replace backticks with single quotes, necessary since JSON read by javascript as template literals
    return sanitized_value.replace('`', "'")


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {key: _sanitize(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(item) for item in obj]
    return _sanitize_string(obj)


def sanitized_json(value: Any) -> str:
    """value as JSON text, its strings cleaned of HTML (bleach) and backticks."""
    return json.dumps(_sanitize(json.loads(json.dumps(value))))


def load_version() -> str:
    ver_file_path = os.path.join(app_static_path(), 'json', 'version.json')
    with open(ver_file_path, 'r') as file:
        ver_data = json.load(file)
    return ver_data["version"]


def load_backgrounds() -> dict[str, dict[str, Any]]:
    """The backgrounds to choose from: the official ones, or a campaign's during character creation for its party."""
    from app.lib.campaign_backgrounds import active_backgrounds

    custom = active_backgrounds()
    return custom if custom is not None else system().content.load('backgrounds', {})


def load_traits() -> dict[str, list[str]]:
    traits_data = system().content.load('traits', {})
    return traits_data


def load_bonds() -> list[dict[str, Any]]:
    bonds_data = system().content.load('bonds', {'Bonds': []})
    return bonds_data["Bonds"]


# safe dictionary value
def sdv(dict: Mapping[str, Any] | None, key: str, default: Any = "") -> Any:
    if dict is not None and key in dict:
        return dict[key]
    return default


def safeint(val: Any) -> int:
    if val != None and val != '':
        return int(val)
    return 0
