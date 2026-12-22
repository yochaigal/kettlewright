"""Server-side rolls on the Tools tables, for the public API.

Mirrors generateResult() in static/src/js/content_generators.js for the simple
tables, so a roll has the same {title, category, fields} shape in both places.
The worldbuilding generators (realm, dungeon, forest, faction, NPC) are in worldbuilding.py and the hex map in
hex_generator.py.
"""

from __future__ import annotations

import random

from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from random import Random
    from types import ModuleType
    from werkzeug.datastructures import MultiDict


def load_tables(translated: bool = True) -> dict[str, Any]:
    content = system().content  # The system's Warden tables (kettlewright).
    if not translated:
        return content.load('events', {})
    from app.lib.translations import files_key, translated_tables

    path = content.path('events') if content.has('events') else None
    return translated_tables(('events', files_key([path])), lambda: content.load('events', {}))


def _event(name: str) -> Callable[..., Any]:
    def roll(data: dict[str, Any], rng: ModuleType | Random, params: dict[Any, Any]) -> dict[str, Any]:
        return {'title': name, 'category': 'note', 'fields': rng.choice(data[name])}

    return roll


def _weather(
    data: dict[str, Any], rng: ModuleType | Random, params: dict[str, str] | MultiDict[str, Any]
) -> dict[str, Any]:
    seasons = list(data['Weather']['Types'])
    season = params.get('season') or rng.choice(seasons)
    match = next((s for s in seasons if s.casefold() == season.casefold()), None)
    if match is None:
        raise ValueError(f"Unknown season '{season}'. Use one of: {', '.join(seasons)}.")
    kind = rng.choice(data['Weather']['Types'][match])
    return {
        'title': 'Weather',
        'category': 'weather',
        'fields': {'Season': match, 'Type': kind, **data['Weather']['Difficulty'][kind]},
    }


def _reaction(data: dict[str, Any], rng: ModuleType | Random, params: dict[Any, Any]) -> dict[str, Any]:
    # 2d6 on an 11-row table (2–12), as in the Tools page.
    return {
        'title': 'Reaction Roll',
        'category': 'note',
        'fields': {'Reaction': data['Reaction Roll'][rng.randint(0, 5) + rng.randint(0, 5)]},
    }


def _random_monster(data: dict[str, Any], rng: ModuleType | Random, params: dict[Any, Any]) -> dict[str, Any]:
    monster = rng.choice(data['Random Monster'])
    return {'title': monster['Name'], 'category': 'bestiary', 'fields': monster}


def _custom_monster(data: dict[str, Any], rng: ModuleType | Random, params: dict[Any, Any]) -> dict[str, Any]:
    m = data['Custom Monster']
    return {
        'title': 'Custom Monster',
        'category': 'bestiary',
        'fields': {
            'Physique': rng.choice(m['MonsterAppearance']['Physique']),
            'Feature': rng.choice(m['MonsterAppearance']['Feature']),
            'Quirks': rng.choice(m['MonsterTraits']['Quirks']),
            'Weakness': rng.choice(m['MonsterTraits']['Weakness']),
            'Attack': rng.choice(m['MonsterAttacks']['Type']),
            'Critical Damage': rng.choice(m['MonsterAttacks']['CriticalDamage']),
            'Ability': rng.choice(m['MonsterAbilities']['Ability']),
            'Target': rng.choice(m['MonsterAbilities']['Target']),
        },
    }


def _item(source: str, category: str) -> Callable[..., Any]:
    def roll(data: dict[str, Any], rng: ModuleType | Random, params: dict[Any, Any]) -> dict[str, Any]:
        item = rng.choice(data[source])
        return {'title': item['name'], 'category': category, 'fields': dict(item)}

    return roll


def _worldbuilding(name: str) -> Callable[..., Any]:
    def roll(data: dict[str, Any], rng: ModuleType | Random, params: dict[Any, Any]) -> dict[str, Any]:
        from app.lib import worldbuilding

        return getattr(worldbuilding, f'random_{name}')(data, rng)

    return roll


def _hex_map(
    data: dict[str, Any], rng: ModuleType | Random, params: dict[str, str] | MultiDict[str, Any]
) -> dict[str, Any]:
    from app.lib.hex_generator import random_hex_map

    return random_hex_map(data, rng, params)


# API name -> (description, roller)
ROLLS = {
    'dungeon-events': ('Dungeon Events', _event('Dungeon Events')),
    'wilderness-events': ('Wilderness Events', _event('Wilderness Events')),
    'weather': ('Weather; optional ?season=Spring|Summer|Fall|Winter', _weather),
    'reaction': ('Reaction Roll (2d6)', _reaction),
    'random-monster': ('Random Monster', _random_monster),
    'custom-monster': ('Custom Monster', _custom_monster),
    'realm': ('Realm', _worldbuilding('realm')),
    'dungeon': ('Dungeon', _worldbuilding('dungeon')),
    'forest': ('Forest', _worldbuilding('forest')),
    'faction': ('Faction', _worldbuilding('faction')),
    'npc': ('NPC', _worldbuilding('npc')),
    'hex-map': ('Hex map of a realm; optional ?cols=6-40, ?rows=6-40, ?orientation=flat|pointy', _hex_map),
    'relic': ('Relics', _item('Relics', 'relic')),
    'spellbook': ('Spellbooks', _item('Spellbooks', 'spellbook')),
}


def roll(
    table: str,
    params: MultiDict[str, Any] | dict[str, str] | None = None,
    rng: Random | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Roll on one table. Raises KeyError for an unknown table, ValueError for a bad parameter."""
    _description, roller = ROLLS[table]
    return roller(data if data is not None else load_tables(), rng or random, params or {})
