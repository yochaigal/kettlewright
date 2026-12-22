"""The realm, dungeon, forest, faction and NPC generators, for the public API.

The Tools page rolls its own in the browser (app/static/src/js/worldbuilding.js, named by naming.js). These do the
same, roll for roll: with the same dice both give the same result, which tests/worldbuilding.json checks. Keep them in
step.
"""

from __future__ import annotations

import re

from app.lib.generator_labels import TERMS
from app.lib.translations import translate_term
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from random import Random
    from types import ModuleType

    Dice = ModuleType | Random  # Whatever has random(), as the browser's Math.random.

# The agents of a faction rolled alone, as worldbuilding.js lists them.
AGENTS = (
    'Leader',
    'Champion',
    'Envoy',
    'Spy',
    'Fixer',
    'Priest',
    'Scholar',
    'Assassin',
    'Magician',
    'Quartermaster',
    'Captain',
    'Herald',
)


def pick(items: Sequence[Any], rng: Dice) -> Any:
    return items[int(rng.random() * len(items))]


def _rolls(tables: dict[str, Any], rng: Dice, **fields: str) -> dict[str, Any]:
    """One roll for each field, in order: the field's label (its _ as a space) and its table."""
    return {label.replace('_', ' '): pick(tables[table], rng) for label, table in fields.items()}


def _name(names: dict[str, Any], group: str, base: str, rng: Dice) -> str:
    """Cairn's naming procedures: a formula, its nouns and adjectives."""
    values = {'POI': base, 'Group': base, 'Rulers': base}

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            values[key] = pick(names['Nouns' if key == 'Noun' else 'Adjectives'], rng)
        return values[key]

    formula = re.sub(r'\((The|the)\)', r'\1', pick(names['NameFormulas'][group], rng))
    return re.sub(r'\[(\w+)\]', fill, formula)[:200]


def _times(repeat: dict[str, int], rng: Dice) -> int:
    return int(rng.random() * (repeat['Max'] - repeat['Min'] + 1)) + repeat['Min']


def roll_realm(data: dict[str, Any], rng: Dice) -> dict[str, Any]:
    """The realm: its people, faction and weather (fields), its terrain dice and its points of interest."""
    realm, names = data['Realm'], data['Names']
    theme, land, sites = realm['Theme'], realm['Topography'], realm['PointsOfInterest']
    culture = _rolls(theme['People']['Culture'], rng, Character='Character', Ambition='Ambition')
    resources = _rolls(theme['People']['Resources'], rng, Abundance='Abundance', Scarcity='Scarcity')
    tables = theme['Factions']
    number = pick(tables['FactionAdvantages']['NumberOfAdvantages'], rng)
    available = list(tables['FactionAdvantages']['Advantage'])
    advantages = [available.pop(int(rng.random() * len(available))) for _ in range(number)]
    faction = {
        **_rolls(tables['FactionTypes'], rng, Type='Type', Agent='Agent'),
        **_rolls(tables['FactionTraits'], rng, Trait_1='Trait1', Trait_2='Trait2'),
        'Advantages': ', '.join(advantages),
        **_rolls(tables['FactionAgendas'], rng, Agenda='Agenda', Obstacle='Obstacle'),
    }
    dice = []
    for _ in range(int(rng.random() * 6) + 1):
        difficulty = pick(land['Difficulty'], rng)
        rolled = _rolls(land['Terrain'][difficulty], rng, name='Terrain', landmark='Landmark')
        dice.append({'difficulty': difficulty, **rolled})
    seasons = {season: season for season in ('Spring', 'Summer', 'Fall', 'Winter')}
    weather = {
        **_rolls(realm['Weather']['SeasonalWeather'], rng, **seasons),
        'Unusual Weather (optional)': pick(realm['Weather']['UnusualWeather'], rng),
    }
    kinds = {
        'Waypoint': (sites['Waypoints']['Waypoint'], sites['Waypoints']['Feature']),
        'Settlement': (sites['Settlements']['Settlement'], sites['Settlements']['Feature']),
        'Curiosity': (sites['Curiosities']['Curiosity'], sites['Curiosities']['Feature']),
        'Lair': (sites['Lairs']['Lair'], sites['Lairs']['Feature']),
        'Dungeon': (sites['Dungeons']['Type'], sites['Dungeons']['Feature']),
    }
    points = []
    for i in range(int(rng.random() * 6) + 3):
        kind = pick(sites['POI'], rng) if i else 'Settlement'  # The first is the realm's Heart.
        what, feature = (pick(rows, rng) for rows in kinds[kind])
        points.append({'kind': kind, 'what': what, 'text': f'{what}, {feature}'})
    title = _name(names, 'Realm', pick(names['RulerTypes'], rng), rng)
    for point in points:
        # A dungeon's name says Dungeon, not what it was: that is for the party to find out.
        base = translate_term('Dungeon') if point['kind'] == 'Dungeon' else point['what'].split(',')[0]
        point['name'] = _name(names, 'POI', base, rng)
    fields = {
        'Culture': culture,
        'Resources': resources,
        'Factions': faction,
        'Terrain': [],  # Written in by realm_texts' callers, in this place.
        'Weather': weather,
    }
    return {'title': title, 'fields': fields, 'dice': dice, 'points': points}


def realm_texts(realm: dict[str, Any]) -> tuple[list[str], list[str]]:
    """A realm's terrain dice and its points of interest, each as a line."""
    return (
        [f'{die["name"]}. Difficulty: {die["difficulty"]}. Landmark: {die["landmark"]}.' for die in realm['dice']],
        [f'{"" if i else "Heart · "}{point["kind"]}: {point["text"]}' for i, point in enumerate(realm['points'])],
    )


def random_realm(data: dict[str, Any], rng: Dice) -> dict[str, Any]:
    realm = roll_realm(data, rng)
    terrain, points = realm_texts(realm)
    fields = {**realm['fields'], 'Terrain': terrain, 'POIs': points}
    return {'title': realm['title'], 'category': 'realm', 'fields': fields}


def random_dungeon(data: dict[str, Any], rng: Dice) -> dict[str, Any]:
    dungeon = data['Dungeon']
    about, sites = dungeon['Properties'], dungeon['POIs']
    fields: dict[str, Any] = {
        'Purpose': _rolls(about['Purpose'], rng, Original_Use='OriginalUse', Built_By='BuiltBy'),
        'Construction': _rolls(about['Construction'], rng, Entrance='Entrance', Composition='Composition'),
        'Ruination': _rolls(about['Ruination'], rng, Condition='Condition', Cause='Cause'),
        'Factions': {
            **_rolls(about['Factions']['Traits'], rng, Virtue='Virtue', Vice='Vice'),
            **_rolls(about['Factions']['Agendas'], rng, Goal='Goal', Obstacle='Obstacle'),
        },
        'POIs': [],
    }
    for _ in range(_times(sites['Repeat'], rng)):
        kind = pick(sites['DungeonDieDropTable'], rng)
        if kind == 'Monster':
            monster = pick(pick(list(sites['Monster']['Group'].values()), rng), rng)
            text = f'{pick(sites["Monster"]["Activity"], rng)}, {monster}'
        else:
            tables = {'Lore': ('RoomType', 'Clue'), 'Special': ('Special', 'Feature'), 'Trap': ('Trap', 'Trigger')}
            text = ', '.join(pick(sites[kind][table], rng) for table in tables[kind])
        fields['POIs'].append(f'{kind}: {text}')
    title = _name(data['Names'], 'POI', fields['Purpose']['Original Use'], rng)
    return {'title': title, 'category': 'dungeon', 'fields': fields}


def random_forest(data: dict[str, Any], rng: Dice) -> dict[str, Any]:
    forest, names = data['Forest'], data['Names']['ForestNames']
    about, sites, trails = forest['Properties'], forest['ForestPOIs'], forest['Trails']
    traits = _rolls(about['Traits'], rng, first='Description1', second='Description2')
    fields: dict[str, Any] = {
        'Traits': {'Traits': f'{traits["first"]}, {traits["second"].lower()}'},
        'Virtue': _rolls(about['SpiritTraits'], rng, Virtue='Virtue'),
        'Vice': _rolls(about['SpiritTraits'], rng, Vice='Vice'),
        'Goal': _rolls(about['ForestAgenda'], rng, Goal='Goal'),
        'Obstacle': _rolls(about['ForestAgenda'], rng, Obstacle='Obstacle'),
        'POIs': [],
    }
    times = _times(sites['Repeat'], rng)
    for _ in range(times):
        kind = pick(sites['ForestDieDropTable'], rng)
        if kind == 'Monster':
            monster = pick(sites['Monster']['Monster'], rng)
            text = f'{pick(sites["Monster"]["Activity"], rng)}, {monster}'
        else:
            what = 'Ruin' if kind == 'Ruins' else kind
            text = ', '.join(pick(sites[kind][table], rng) for table in (what, 'Feature'))
        fields['POIs'].append(f'{kind}: {text}')
    fields['trails'] = [', '.join(pick(trails[key], rng) for key in ('Path', 'Type', 'Marker')) for _ in range(times)]
    title = f'{pick(names["Adjectives"], rng)} {pick(names["Nouns"], rng)}'
    return {'title': title, 'category': 'forest', 'fields': fields}


def random_faction(data: dict[str, Any], rng: Dice) -> dict[str, Any]:
    tables, names = data['FactionGenerator'], data['Names']
    advantages = [pick(tables['FactionAdvantages'], rng) for _ in range(int(rng.random() * 3) + 1)]
    kind, agent = pick(tables['FactionTypes'], rng), pick(AGENTS, rng)
    fields = {
        'Type': kind,
        'Agent': translate_term(agent, TERMS[agent][0]),
        **_rolls(tables['FactionTraits'], rng, Trait_1='Virtues', Trait_2='Vices'),
        'Advantages': ', '.join(advantages),
        **_rolls(tables['FactionAgendas'], rng, Agenda='Goals', Obstacle='Obstacles'),
    }
    title = _name(names, 'Faction', pick(names['GroupTypes'], rng), rng)
    return {'title': title, 'category': 'faction', 'fields': fields}


def random_npc(data: dict[str, Any], rng: Dice) -> dict[str, Any]:
    tables = data['NPCGenerator']
    fields = {
        'Background': pick(tables['NPCBackgrounds'], rng),
        **_rolls(tables['NPCTraits'], rng, Virtue='Virtues', Vice='Vices'),
        'Quirk': pick(tables['NPCQuirks'], rng),
        'Goal': pick(tables['NPCGoals']['Goals'], rng),
    }
    name = pick(tables['NPCNames']['Names'], rng)
    return {'title': name, 'category': 'npc', 'fields': {'Name': name, **fields}}
