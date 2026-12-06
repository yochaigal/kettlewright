"""Hex maps (#520): a grid of hexes the Warden sizes and paints with terrain.

A hex is named by its column and row ("c,r", from 0), shown as the usual four digits (column, row, from 01:
"0304"). Flat-top grids shift odd columns down half a hex; pointy-top grids shift odd rows right. The first hex's
corner is at (0, 0) of the map's drawing, so pins, the party's fog and the drawing share one set of coordinates.
The same maths is in app/static/src/js/maps/hexes.js; keep the two in step.
"""
import math
import re

from flask import abort

TERRAINS = ('plains', 'forest', 'hills', 'mountains', 'swamp', 'water', 'desert', 'tundra')
ORIENTATIONS = ('flat', 'pointy')
HEX_SIZES = (30, 200)  # A hex's radius (centre to corner) in drawing units.
MAX_SIDE = 40  # Columns and rows, each.
NAME_LIMIT = 80
KEY = re.compile(r'^(\d{1,2}),(\d{1,2})$')
LOG_LIMIT = 200  # A party's travel log keeps its most recent moves.

# Fill and outline of each terrain on the whiteboard (whiteboard_snapshot); the map draws them in hexes.js.
TERRAIN_COLORS = {'plains': '#e9f2c9', 'forest': '#b7d9a8', 'hills': '#e6d3a3', 'mountains': '#cfc6bd',
                  'swamp': '#bfd3b8', 'water': '#b9dcf2', 'desert': '#f4e3b5', 'tundra': '#e6eef2'}


def default_grid():
    return {'orientation': 'flat', 'size': 60, 'cols': 12, 'rows': 10, 'cells': {}}


def parse_key(key):
    match = KEY.match(key) if isinstance(key, str) else None
    return (int(match.group(1)), int(match.group(2))) if match else None


def hex_label(key):
    col, row = parse_key(key)
    return f'{col + 1:02d}{row + 1:02d}'


def center(grid, col, row):
    size, root3 = grid['size'], math.sqrt(3)
    if grid['orientation'] == 'flat':
        return size + col * 1.5 * size, root3 * size / 2 + row * root3 * size + (root3 * size / 2 if col % 2 else 0)
    return root3 * size / 2 + col * root3 * size + (root3 * size / 2 if row % 2 else 0), size + row * 1.5 * size


def corners(grid, col, row):
    x, y = center(grid, col, row)
    start = 0 if grid['orientation'] == 'flat' else 30
    return [(x + grid['size'] * math.cos(math.radians(start + 60 * i)),
             y + grid['size'] * math.sin(math.radians(start + 60 * i))) for i in range(6)]


def _axial(grid, col, row):
    if grid['orientation'] == 'flat':
        return col, row - (col - (col & 1)) // 2
    return col - (row - (row & 1)) // 2, row


def _offset(grid, q, r):
    if grid['orientation'] == 'flat':
        return q, r + (q - (q & 1)) // 2
    return q + (r - (r & 1)) // 2, r


def hex_at(grid, x, y):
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


def inside(grid, col, row):
    return 0 <= col < grid['cols'] and 0 <= row < grid['rows']


def distance(grid, a, b):
    aq, ar = _axial(grid, *a)
    bq, br = _axial(grid, *b)
    return (abs(aq - bq) + abs(ar - br) + abs((aq + ar) - (bq + br))) // 2


def remap(old, new, x, y):
    """A point's place after the grid changed size or orientation: the same spot of the same hex."""
    col, row = hex_at(old, x, y)
    ox, oy = center(old, col, row)
    nx, ny = center(new, col, row)
    scale = new['size'] / old['size']
    return round(nx + (x - ox) * scale, 2), round(ny + (y - oy) * scale, 2)


def validate_grid(value):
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
        grid['cells'][f'{place[0]},{place[1]}'] = {**({'terrain': terrain} if terrain else {}), **({'name': name} if name else {})}
    return grid


def fog_hexes(value):
    """The hexes of a fog operation (reveal_hex or cover_hex): a list of keys, each once."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SIDE * MAX_SIDE:
        abort(400, 'Invalid hexes.')
    if any(parse_key(key) is None for key in value) or len(set(value)) != len(value):
        abort(400, 'Invalid hexes.')
    return value


def snapshot_shapes(grid, room):
    """The grid as locked whiteboard shapes under the map's drawing: each hex a closed line, filled with its terrain.

    room is how many elements the drawing still has space for: painted hexes come first, then the bare grid."""
    keys = [f'{col},{row}' for row in range(grid['rows']) for col in range(grid['cols'])]
    keys.sort(key=lambda key: key not in grid['cells'])
    shapes = []
    for key in keys[:max(0, room)]:
        col, row = parse_key(key)
        points = corners(grid, col, row)
        x0, y0 = points[0]
        terrain = grid['cells'].get(key, {}).get('terrain')
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        shapes.append({'id': f'hex-{col}-{row}', 'type': 'line', 'x': x0, 'y': y0,
                       'width': max(xs) - min(xs), 'height': max(ys) - min(ys),
                       'points': [[px - x0, py - y0] for px, py in points] + [[0, 0]],
                       'strokeColor': '#8a8577', 'backgroundColor': TERRAIN_COLORS.get(terrain, 'transparent'),
                       'fillStyle': 'solid', 'strokeWidth': 1, 'roughness': 0, 'locked': True})
    return shapes


def travel_move(grid, travel, fog, key, *, warden, by):
    """Move a party's marker to a hex (#520). Returns its travel and its fog (the same fog when unchanged).

    The Warden places it anywhere in the grid; a member moves it to a neighbouring hex, once the Warden placed it.
    The hex it enters is uncovered when the fog is on: the party explored it."""
    from datetime import datetime, timezone
    from uuid import uuid4
    from app.lib.whiteboard import fog_operation
    place = parse_key(key)
    if place is None or not inside(grid, *place):
        abort(400, 'Choose a hex of the map.')
    travel = {'hex': None, 'log': [], **(travel or {})}
    current = parse_key(travel['hex']) if travel['hex'] else None
    if not warden and (current is None or distance(grid, current, place) != 1):
        abort(403, 'The party moves one hex at a time.')
    key = f'{place[0]},{place[1]}'
    if key == travel['hex']:
        return travel, fog
    at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    travel = {'hex': key, 'log': ([{'hex': key, 'at': at, 'by': by or ''}] + list(travel['log']))[:LOG_LIMIT]}
    if fog.get('enabled'):
        fog, _changed = fog_operation(fog, {'id': uuid4().hex, 'type': 'reveal_hex', 'hexes': [key], 'travel': True})
    return travel, fog


def travel_clear(travel):
    """The Warden clears the log; the party stays where it is."""
    return {'hex': (travel or {}).get('hex'), 'log': []}
