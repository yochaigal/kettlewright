"""Hex maps (#520): a grid of hexes the Warden sizes and paints with terrain.

A hex is named by its column and row ("c,r", from 0), shown as the usual four digits (column, row, from 01:
"0304"). Flat-top grids shift odd columns down half a hex; pointy-top grids shift odd rows right. The first hex's
corner is at (0, 0) of the map's drawing, so pins, the party's fog and the drawing share one set of coordinates.
The same maths is in app/static/src/js/maps/hexes.js; keep the two in step.
"""

from __future__ import annotations

import math
import re

from flask import abort

from app.lib.translations import N_
from typing import Any

TERRAINS = ('plains', 'forest', 'hills', 'mountains', 'swamp', 'water', 'desert', 'tundra')
ORIENTATIONS = ('flat', 'pointy')
HEX_SIZES = (30, 200)  # A hex's radius (centre to corner) in drawing units.
MAX_SIDE = 40  # Columns and rows, each.
NAME_LIMIT = 80
KEY = re.compile(r'^(\d{1,2}),(\d{1,2})$')
LOG_LIMIT = 200  # A party's travel log keeps its most recent moves.

# Fill of each terrain on the whiteboard (snapshot_shapes), the same as on the map (TERRAIN_PAPER in hexes.js).
TERRAIN_COLORS = {
    'plains': '#e9f2c9',
    'forest': '#b7d9a8',
    'hills': '#e6d3a3',
    'mountains': '#cfc6bd',
    'swamp': '#bfd3b8',
    'water': '#b9dcf2',
    'desert': '#f4e3b5',
    'tundra': '#e6eef2',
}


def default_grid() -> dict[str, Any]:
    return {'orientation': 'flat', 'size': 60, 'cols': 12, 'rows': 10, 'cells': {}}


def parse_key(key: object) -> tuple[int, int] | None:
    match = KEY.match(key) if isinstance(key, str) else None
    return (int(match.group(1)), int(match.group(2))) if match else None


def cell_of(key: str) -> tuple[int, int]:
    """A stored hex key's (col, row): ValueError when it isn't one."""
    place = parse_key(key)
    if place is None:
        raise ValueError(f'Not a hex key: {key!r}')
    return place


def hex_label(key: str) -> str:
    col, row = cell_of(key)
    return f'{col + 1:02d}{row + 1:02d}'


def center(grid: dict[str, Any], col: int, row: int) -> tuple[float, float]:
    size, root3 = grid['size'], math.sqrt(3)
    if grid['orientation'] == 'flat':
        return size + col * 1.5 * size, root3 * size / 2 + row * root3 * size + (root3 * size / 2 if col % 2 else 0)
    return root3 * size / 2 + col * root3 * size + (root3 * size / 2 if row % 2 else 0), size + row * 1.5 * size


def corners(grid: dict[str, Any], col: int, row: int) -> list[tuple[float, float]]:
    x, y = center(grid, col, row)
    start = 0 if grid['orientation'] == 'flat' else 30
    return [
        (
            x + grid['size'] * math.cos(math.radians(start + 60 * i)),
            y + grid['size'] * math.sin(math.radians(start + 60 * i)),
        )
        for i in range(6)
    ]


def _axial(grid: dict[str, Any], col: int, row: int) -> tuple[int, int]:
    if grid['orientation'] == 'flat':
        return col, row - (col - (col & 1)) // 2
    return col - (row - (row & 1)) // 2, row


def _offset(grid: dict[str, Any], q: int, r: int) -> tuple[int, int]:
    if grid['orientation'] == 'flat':
        return q, r + (q - (q & 1)) // 2
    return q + (r - (r & 1)) // 2, r


def hex_at(grid: dict[str, Any], x: float, y: float) -> tuple[int, int]:
    """The hex (column, row) under a point of the drawing, inside the grid or not."""
    size, root3 = grid['size'], math.sqrt(3)
    x0, y0 = center(grid, 0, 0)
    dx, dy = x - x0, y - y0
    if grid['orientation'] == 'flat':
        q, r = (2 / 3 * dx) / size, (-1 / 3 * dx + root3 / 3 * dy) / size
    else:
        q, r = (root3 / 3 * dx - 1 / 3 * dy) / size, (2 / 3 * dy) / size
    s = -q - r
    rq, rr, rs = round(q), round(r), round(s)
    dq, dr, ds = abs(rq - q), abs(rr - r), abs(rs - s)
    if dq > dr and dq > ds:
        rq = -rr - rs
    elif dr > ds:
        rr = -rq - rs
    return _offset(grid, rq, rr)


def inside(grid: dict[str, Any], col: int, row: int) -> bool:
    return 0 <= col < grid['cols'] and 0 <= row < grid['rows']


def distance(grid: dict[str, Any], a: tuple[int, int], b: tuple[int, int]) -> int:
    aq, ar = _axial(grid, *a)
    bq, br = _axial(grid, *b)
    return (abs(aq - bq) + abs(ar - br) + abs((aq + ar) - (bq + br))) // 2


def remap(old: dict[str, Any], new: dict[str, Any], x: float, y: float) -> tuple[float, float]:
    """A point's place after the grid changed size or orientation: the same spot of the same hex."""
    col, row = hex_at(old, x, y)
    ox, oy = center(old, col, row)
    nx, ny = center(new, col, row)
    scale = new['size'] / old['size']
    return round(nx + (x - ox) * scale, 2), round(ny + (y - oy) * scale, 2)


def validate_grid(value: dict[str, Any]) -> dict[str, Any]:
    """The Warden's grid, as the map editor saves it. Cells outside the grid are dropped."""
    if not isinstance(value, dict):
        abort(400, 'Invalid hex grid.')
    orientation, size, cols, rows, cells = (value.get(key) for key in ('orientation', 'size', 'cols', 'rows', 'cells'))
    if orientation not in ORIENTATIONS:
        abort(400, 'Invalid hex orientation.')
    for number, low, high in ((size, *HEX_SIZES), (cols, 1, MAX_SIDE), (rows, 1, MAX_SIDE)):
        if type(number) is not int or not low <= number <= high:
            abort(400, 'Invalid hex grid size.')
    if not isinstance(cells, dict) or len(cells) > MAX_SIDE * MAX_SIDE:
        abort(400, 'Invalid hex cells.')
    grid = {'orientation': orientation, 'size': size, 'cols': cols, 'rows': rows, 'cells': {}}
    for key, cell in cells.items():
        place = parse_key(key)
        if place is None or not isinstance(cell, dict):
            abort(400, 'Invalid hex cell.')
        terrain, name = cell.get('terrain'), cell.get('name', '')
        if terrain is not None and terrain not in TERRAINS:
            abort(400, 'Invalid terrain.')
        if not isinstance(name, str) or len(name) > NAME_LIMIT:
            abort(400, 'Invalid hex name.')
        name = ' '.join(name.split())
        if not inside(grid, *place) or not (terrain or name):
            continue
        grid['cells'][f'{place[0]},{place[1]}'] = {
            **({'terrain': terrain} if terrain else {}),
            **({'name': name} if name else {}),
        }
    return grid


def fog_hexes(value: object) -> list[str]:
    """The hexes of a fog operation (reveal_hex or cover_hex): a list of keys, each once."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SIDE * MAX_SIDE:
        abort(400, 'Invalid hexes.')
    if any(parse_key(key) is None for key in value) or len(set(value)) != len(value):
        abort(400, 'Invalid hexes.')
    return value


def snapshot_shapes(grid: dict[str, Any], room: int) -> list[dict[str, Any]]:
    """The grid as locked whiteboard shapes under the map's drawing: each hex a closed line, filled with its terrain.

    room is how many elements the drawing still has space for: painted hexes come first, then the bare grid."""
    keys = [f'{col},{row}' for row in range(grid['rows']) for col in range(grid['cols'])]
    keys.sort(key=lambda key: key not in grid['cells'])
    shapes = []
    for key in keys[: max(0, room)]:
        col, row = cell_of(key)
        points = corners(grid, col, row)
        x0, y0 = points[0]
        terrain = grid['cells'].get(key, {}).get('terrain')
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        shapes.append(
            {
                'id': f'hex-{col}-{row}',
                'type': 'line',
                'x': x0,
                'y': y0,
                'width': max(xs) - min(xs),
                'height': max(ys) - min(ys),
                'points': [[px - x0, py - y0] for px, py in points] + [[0, 0]],
                'strokeColor': '#8a8577',
                'backgroundColor': TERRAIN_COLORS.get(terrain, 'transparent'),
                'fillStyle': 'solid',
                'strokeWidth': 1,
                'roughness': 0,
                'locked': True,
            }
        )
    return shapes


def empty() -> dict[str, Any]:
    """A party not yet on the hex map: no hex, an empty log."""
    return {'hex': None, 'log': []}


def travel_move(
    grid: dict[str, Any], travel: dict[str, Any] | None, fog: dict[str, Any], key: str | None, *, warden: bool, by: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Move a party's marker to a hex (#520). Returns its travel and its fog (the same fog when unchanged).

    The Warden places it anywhere in the grid; a member moves it to a neighbouring hex, once the Warden placed it.
    The hex it enters is uncovered when the fog is on: the party explored it."""
    from datetime import datetime, timezone
    from uuid import uuid4
    from app.lib.whiteboard import fog_operation

    place = parse_key(key)
    if place is None or not inside(grid, *place):
        abort(400, 'Choose a hex of the map.')
    travel = {**empty(), **(travel or {})}
    current = parse_key(travel['hex']) if travel['hex'] else None
    if not warden and (current is None or distance(grid, current, place) != 1):
        abort(403, 'The party moves one hex at a time.')
    key = f'{place[0]},{place[1]}'
    if key == travel['hex']:
        return travel, fog
    at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    # Its destination (#604) stays; partial progress toward a hex does not, from a new hex.
    travel = {
        **{k: v for k, v in travel.items() if k != 'progress'},
        'hex': key,
        'log': ([{'hex': key, 'at': at, 'by': by or ''}] + list(travel['log']))[:LOG_LIMIT],
    }
    if travel.get('goal') == key:
        travel.pop('goal')
    if fog.get('enabled'):
        fog, _changed = fog_operation(fog, {'id': uuid4().hex, 'type': 'reveal_hex', 'hexes': [key], 'travel': True})
    return travel, fog


def travel_clear(travel: dict[str, Any] | None) -> dict[str, Any]:
    """The Warden clears the log; the party stays where it is, and keeps its destination."""
    travel = travel or {}
    return {'hex': travel.get('hex'), 'log': [], **({'goal': travel['goal']} if travel.get('goal') else {})}


def set_goal(grid: dict[str, Any], travel: dict[str, Any] | None, key: str | None) -> dict[str, Any]:
    """The Warden marks where the party is headed (#604), or clears it (an empty key). Travel then goes there."""
    travel = {**empty(), **(travel or {})}
    travel.pop('progress', None)
    travel.pop('goal', None)
    if not key:
        return travel
    place = parse_key(key)
    if place is None or not inside(grid, *place):
        abort(400, 'Choose a hex of the map.')
    key = f'{place[0]},{place[1]}'
    if key != travel['hex']:
        travel['goal'] = key
    return travel


# Hexcrawl travel (#604): a Travel action spends one watch. The hex entered sets the difficulty: Easy crosses 2 hexes
# in a watch, Tough 1, Perilous half (a second watch reaches it). Tough and Perilous risk getting lost: 2 or 3 in 6.
DIFFICULTIES = ('easy', 'tough', 'perilous')
TERRAIN_DIFFICULTY = {
    'plains': 'easy',
    'forest': 'tough',
    'hills': 'tough',
    'desert': 'tough',
    'tundra': 'tough',
    'water': 'tough',
    'mountains': 'perilous',
    'swamp': 'perilous',
}
UNPAINTED = 'tough'  # A hex the Warden has not painted: wilderness of no particular kind.
COST = {'easy': 1, 'tough': 2, 'perilous': 4}  # In half hexes; a watch moves 2.
WATCH_PROGRESS = 2
LOST_ON = {'easy': 0, 'tough': 2, 'perilous': 3}
# The neighbour a lost party wanders into, by d6 (axial steps). Flat-top: N, NE, SE, S, SW, NW. Pointy-top has no
# north or south: the same steps are NW, NE, E, SE, SW, W.
DIRECTIONS = ((0, -1), (1, -1), (1, 0), (0, 1), (-1, 1), (-1, 0))
DIRECTION_NAMES = {'flat': ('N', 'NE', 'SE', 'S', 'SW', 'NW'), 'pointy': ('NW', 'NE', 'E', 'SE', 'SW', 'W')}


def terrain_difficulty(grid: dict[str, Any], key: str, night: bool = False) -> str:
    """A hex's difficulty from its terrain; at night one step harder (Perilous stays Perilous)."""
    level = TERRAIN_DIFFICULTY.get(grid['cells'].get(key, {}).get('terrain'), UNPAINTED)
    return DIFFICULTIES[min(DIFFICULTIES.index(level) + 1, len(DIFFICULTIES) - 1)] if night else level


def route(grid: dict[str, Any], a: tuple[int, int], b: tuple[int, int]) -> list[tuple[int, int]]:
    """The hexes from a to b along a straight line, a excluded, b included."""
    aq, ar = _axial(grid, *a)
    bq, br = _axial(grid, *b)
    steps = distance(grid, a, b)
    path = []
    for i in range(1, steps + 1):
        t = i / steps
        # A nudge off the corners keeps the line on one side of a tie, the same way every time.
        q, r = aq + (bq - aq) * t + 1e-6, ar + (br - ar) * t + 2e-6
        s = -q - r
        rq, rr, rs = round(q), round(r), round(s)
        dq, dr, ds = abs(rq - q), abs(rr - r), abs(rs - s)
        if dq > dr and dq > ds:
            rq = -rr - rs
        elif dr > ds:
            rr = -rq - rs
        path.append(_offset(grid, rq, rr))
    return path


def neighbour(grid: dict[str, Any], place: tuple[int, int], face: int) -> tuple[int, int] | None:
    """The hex next to place in direction face (1 to 6), or None outside the grid."""
    q, r = _axial(grid, *place)
    dq, dr = DIRECTIONS[face - 1]
    col, row = _offset(grid, q + dq, r + dr)
    return (col, row) if inside(grid, col, row) else None


def direction_name(grid: dict[str, Any], face: int) -> str:
    return DIRECTION_NAMES[grid['orientation']][face - 1]


def hex_travel(
    grid: dict[str, Any],
    travel: dict[str, Any] | None,
    fog: dict[str, Any],
    *,
    difficulty: str | None = None,
    night: bool = False,
    by: str = '',
    rng: Any = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """One watch of travel toward the party's destination. difficulty None reads each hex's terrain, one step
    harder at night (night travel is slower and more treacherous); the Warden may set one for the watch instead. Returns travel, fog and what happened:
    {'difficulty', 'roll' (None when it can't get lost), 'lost', 'face', 'entered' [keys], 'partial', 'arrived'}."""
    import secrets

    rng = rng or secrets.SystemRandom()
    travel = {**empty(), **(travel or {})}
    if not travel['hex']:
        raise ValueError(N_('Place the party on the map first, then travel.'))
    if not travel.get('goal'):
        raise ValueError(N_('Choose where the party is headed.'))
    current, goal = cell_of(travel['hex']), cell_of(travel['goal'])
    path = [f'{c},{r}' for c, r in route(grid, current, goal)]
    first = difficulty or terrain_difficulty(grid, path[0], night)
    report = {
        'difficulty': first,
        'roll': None,
        'lost': False,
        'face': None,
        'entered': [],
        'partial': False,
        'arrived': False,
        'goal': travel['goal'],
        'next': path[0],
        'night': night and not difficulty,
    }
    if LOST_ON[first]:
        report['roll'] = rng.randint(1, 6)
        report['lost'] = report['roll'] <= LOST_ON[first]
    if report['lost']:
        report['face'] = rng.randint(1, 6)
        place = neighbour(grid, current, report['face'])
        if place is not None:
            key = f'{place[0]},{place[1]}'
            travel, fog = travel_move(grid, travel, fog, key, warden=True, by=by)
            report['entered'].append(key)
        travel.pop('progress', None)
        return travel, fog, report
    progress = WATCH_PROGRESS + (travel.get('progress') or 0)
    for key in path:
        cost = COST[difficulty or terrain_difficulty(grid, key, night)]
        if progress < cost:
            break
        progress -= cost
        travel, fog = travel_move(grid, travel, fog, key, warden=True, by=by)
        report['entered'].append(key)
    if report['entered']:
        travel.pop('progress', None)
    else:  # Perilous: half way there; the next watch reaches it.
        travel['progress'] = progress
        report['partial'] = True
    report['arrived'] = travel['hex'] == f'{goal[0]},{goal[1]}'
    return travel, fog, report
