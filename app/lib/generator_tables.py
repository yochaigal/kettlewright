"""The generator tables, translated: everything for articles, or the subset maps need."""

from __future__ import annotations

import json

from kettlewright import system
from typing import Any

FOLDER = system().content.subfolder('generators')  # The system's generators (kettlewright).
TABLE_FILES = (
    'dungeons',
    'forests',
    'realm',
    'factions',
    'npcs',
    'names',
    'bestiary',
    'custom-monster',
    'reliquary',
    'spellbooks',
    'dungeon-events',
    'wilderness-events',
)
MAP_TABLES = ('Dungeon', 'Forest', 'Realm', 'NPCGenerator', 'Names')


def generator_tables(maps_only: bool = False) -> dict[str, dict[str, Any]]:
    from app.lib.translations import files_key, translated_tables

    marketplace = system().content.path('marketplace')
    files = [FOLDER / f'{name}.json' for name in TABLE_FILES] + [marketplace]

    def load() -> dict[str, Any]:
        data = {}
        for path in files[:-1]:
            data.update(json.loads(path.read_text()))
        data['Equipment'] = json.loads(marketplace.read_text())
        return {key: data[key] for key in MAP_TABLES} if maps_only else data

    return translated_tables(('generators', maps_only, files_key(files)), load)
