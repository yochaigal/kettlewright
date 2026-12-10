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
    from app.lib.translations import translate_events_data

    data = {}
    for name in TABLE_FILES:
        data.update(json.loads((FOLDER / f'{name}.json').read_text()))
    data['Equipment'] = json.loads(system().content.path('marketplace').read_text())
    if maps_only:
        data = {key: data[key] for key in MAP_TABLES}
    return translate_events_data(data)
