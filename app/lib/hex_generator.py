"""A random hex map, for the public API: a realm (Setting Seeds) rolled and laid out on a grid of hexes.

The Tools page makes its own in the browser (app/static/src/js/maps/hex_generator.js). This does the same, roll for
roll: with the same dice both draw the same map, which tests/hex_map.json checks. Keep them in step.
"""

from __future__ import annotations

import math
import re

from app.lib.hexes import MAX_SIDE, ORIENTATIONS, center, default_grid, distance, hex_at, hex_label, inside
from app.lib.worldbuilding import pick, realm_texts, roll_realm
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from app.lib.worldbuilding import Dice

    Hex = tuple[int, int]

MIN_SIDE = 6  # Room for a river, a Heart, seven more points of interest and six landmarks.

# The terrains of the tables as the map's eight (app/lib/hexes.py).
TERRAIN_WORDS = (
    (r'forest|wood|taiga|thicket|jungle', 'forest'),
    (
        r'mountain|alpine|cliff|crag|crater|crevasse|gorge|ravine|boulder|cavern|hollow|lava|geyser',
        'mountains',
    ),
    (r'bog|swamp|quagmire|peat|fen|marsh|mangrove', 'swamp'),
    (r'glacier|ice|tundra', 'tundra'),
    (r'desert|dune|barren|waste', 'desert'),
    (r'reef|estuar', 'water'),
    (r'hill|canyon|chaparral|scrub|heathland|moorland', 'hills'),
)
BY_DIFFICULTY = {'Easy': 'plains', 'Tough': 'hills', 'Perilous': 'mountains'}
HEIGHT = {'Perilous': 2, 'Tough': 1, 'Easy': 0}


def hex_terrain(name: str, difficulty: str) -> str:
    if difficulty == 'Easy':
        return 'plains'  # Easy ground is open: the map's only Easy terrain.
    found = (terrain for words, terrain in TERRAIN_WORDS if re.search(words, name, re.IGNORECASE))
    return next(found, BY_DIFFICULTY[difficulty])


def _spread(grid: dict[str, Any], hexes: list[Hex], taken: list[Hex], rng: Dice) -> Hex:
    """Of a dozen tries, the hex farthest from those already taken."""
    best, most = hexes[0], -1.0
    for _ in range(12):
        place = pick(hexes, rng)
        room = min((distance(grid, place, other) for other in taken), default=math.inf)
        if room > most:
            best, most = place, room
    return best


def _along(grid: dict[str, Any], a: tuple[float, float], b: tuple[float, float]) -> list[Hex]:
    """The hexes a straight line crosses, in order."""
    steps = min(400, max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / (grid['size'] / 4))))
    places = (
        hex_at(grid, a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps) for i in range(steps + 1)
    )
    return [place for place in dict.fromkeys(places) if inside(grid, *place)]


def _river(grid: dict[str, Any], start: Hex, end: Hex, rng: Dice) -> list[Hex]:
    """From one hex to another, bending through a point beside the straight line, then on to the map's edge."""
    a, b = center(grid, *start), center(grid, *end)
    dx, dy = b[0] - a[0], b[1] - a[1]
    bend = (rng.random() - 0.5) * math.hypot(dx, dy) * 0.5
    length = math.hypot(dx, dy) or 1
    middle = ((a[0] + b[0]) / 2 - dy / length * bend, (a[1] + b[1]) / 2 + dx / length * bend)
    places = _along(grid, a, middle) + _along(grid, middle, b)
    step, at = (dx / length * grid['size'], dy / length * grid['size']), b
    for _ in range(grid['cols'] + grid['rows']):
        at, before = (at[0] + step[0], at[1] + step[1]), at
        crossed = _along(grid, before, at)
        if not crossed:
            break
        places += crossed
    return list(dict.fromkeys(places))


def _seeds(data: dict[str, Any], dice: list[dict[str, str]]) -> list[dict[str, str]]:
    """The realm's terrain dice with the map terrain each paints. In another language the terrain's name is translated:
    its English source (TerrainKeys) says which one it is."""
    sources = data['Realm']['Topography'].get('TerrainKeys', {})
    return [{**die, 'terrain': hex_terrain(sources.get(die['name'], die['name']), die['difficulty'])} for die in dice]


def lay_out(
    grid: dict[str, Any], dice: list[dict[str, Any]], count: int, rng: Dice
) -> tuple[dict[Hex, dict[str, str]], list[Hex], list[Hex]]:
    """The grid's cells, the hex of each die's landmark and the hex of each of `count` points of interest."""
    hexes = [(col, row) for col in range(grid['cols']) for row in range(grid['rows'])]
    # 1. The terrain dice land, and each grows into a zone: every hex goes to the nearest die, give or take a hex.
    seeds: list[Hex] = []
    for _ in dice:
        seeds.append(_spread(grid, hexes, seeds, rng))
    jitter = {place: [rng.random() * 1.6 for _ in dice] for place in hexes}
    cells: dict[Hex, dict[str, str]] = {}
    for place in hexes:
        scores = [distance(grid, place, seed) + extra for seed, extra in zip(seeds, jitter[place])]
        cells[place] = {'terrain': dice[scores.index(min(scores))]['terrain']}
    # 2. Each die's landmark names the hex where it landed.
    for seed, die in zip(seeds, dice):
        cells[seed]['name'] = die['landmark'][:80]
    # 3. The river: from the highest ground down past the lowest, and off the map.
    ordered = sorted(zip(seeds, dice), key=lambda pair: -HEIGHT[pair[1]['difficulty']])
    source = ordered[0][0]
    low = ordered[-1][0] if len(ordered) > 1 else max(hexes, key=lambda place: distance(grid, place, source))
    for place in _river(grid, source, low, rng):
        if 'name' not in cells[place]:
            cells[place]['terrain'] = 'water'
    # 4. The Heart beside the water, the other points spread over the land.
    # Reefs and estuaries are water: when every die is one there is no land, and each point is on an island of its own.
    dry = [place for place in hexes if cells[place]['terrain'] != 'water']
    land = dry or hexes
    water = {place for place in hexes if cells[place]['terrain'] == 'water'}
    shore = [
        (col, row)
        for col, row in land
        if any(
            (c, r) in water and distance(grid, (col, row), (c, r)) == 1
            for c in range(col - 1, col + 2)
            for r in range(row - 1, row + 2)
        )
    ]
    places: list[Hex] = []
    for i in range(count):
        choices = shore if i == 0 and shore else land
        choices = [place for place in choices if place not in places and 'name' not in cells[place]] or land
        places.append(_spread(grid, choices, places, rng) if i else pick(choices, rng))
    if not dry:
        for place in places:
            cells[place]['terrain'] = 'plains'
    return cells, seeds, places


def _side(params: Mapping[str, Any], name: str, default: int) -> int:
    value = params.get(name) or default
    try:
        number = int(value)
    except ValueError:
        number = 0
    if not MIN_SIDE <= number <= MAX_SIDE:
        raise ValueError(f"Invalid {name} '{value}'. Use a whole number from {MIN_SIDE} to {MAX_SIDE}.")
    return number


def random_hex_map(data: dict[str, Any], rng: Dice, params: Mapping[str, Any]) -> dict[str, Any]:
    """The API's hex-map roll: the realm, as the Tools page shows it, and its map. ValueError for a bad parameter."""
    grid = default_grid()
    grid['cols'], grid['rows'] = _side(params, 'cols', grid['cols']), _side(params, 'rows', grid['rows'])
    grid['orientation'] = params.get('orientation') or grid['orientation']
    if grid['orientation'] not in ORIENTATIONS:
        raise ValueError(f"Unknown orientation '{grid['orientation']}'. Use one of: {', '.join(ORIENTATIONS)}.")
    realm = roll_realm(data, rng)
    cells, landmarks, places = lay_out(grid, _seeds(data, realm['dice']), len(realm['points']), rng)

    def label(place: Hex) -> str:
        return hex_label(f'{place[0]},{place[1]}')

    points = [
        {
            'number': i + 1,
            'hex': label(place),
            'name': point['name'],
            'kind': point['kind'].lower(),
            'heart': i == 0,
            'description': point['text'],
        }
        for i, (point, place) in enumerate(zip(realm['points'], places))
    ]
    terrain, texts = realm_texts(realm)
    fields = {
        **realm['fields'],
        'Terrain': [f'{label(place)} · {text}' for text, place in zip(terrain, landmarks)],
        'POIs': [f'{p["number"]} · {p["hex"]} · {p["name"]}. {text}' for p, text in zip(points, texts)],
    }
    return {
        'title': realm['title'],
        'category': 'realm',
        'fields': fields,
        'map': {
            'orientation': grid['orientation'],
            'cols': grid['cols'],
            'rows': grid['rows'],
            'hexes': {label(place): cell for place, cell in cells.items()},
            'points': points,
        },
    }
