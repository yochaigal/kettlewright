"""Travel between the points of a map (#604): Cairn 2e's Wilderness Exploration, for pointcrawls, drawn and image maps.

The party is at one of the map's points and the Warden marks the point it heads for. A journey there takes the sum of
its penalties, in watches: the path (Road none, Trail +1, Wilderness +2), its distance (Short +1, Medium +2, Long +3),
the terrain (Easy none, Tough +1, Perilous +2), and up to +2 for vast terrain. Each Travel action spends one watch and
rolls to stay on course (Trail 2 in 6, Wilderness 3 in 6); a lost party makes no progress that watch. When the watches
are done the party reaches the point. Hex maps use the hexcrawl rules instead (app/lib/hexes.py).

A party's place on such a map is its presentation's travel: {'node': id, 'goal': id, 'journey': {...}, 'log': [...]}.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.lib.hexes import LOG_LIMIT
from app.lib.translations import N_
from app.lib.wilderness import LOST_ON
from typing import Any

PATHS = {'road': 0, 'trail': 1, 'wilderness': 2}
DISTANCES = {'short': 1, 'medium': 2, 'long': 3}
TERRAINS = {'easy': 0, 'tough': 1, 'perilous': 2}
VAST = (0, 1, 2)
# Maps a party travels across: not a dungeon's rooms.
KINDS = ('realm', 'forest', 'freeform', 'image')


def empty() -> dict[str, Any]:
    return {'node': None, 'log': []}


def watches(path: str, distance: str, terrain: str, vast: int = 0) -> int:
    """A journey's length in watches, from the Warden's choices. ValueError for one that isn't."""
    if path not in PATHS or distance not in DISTANCES or terrain not in TERRAINS or vast not in VAST:
        raise ValueError(N_('Choose the path, distance and terrain of the journey.'))
    return PATHS[path] + DISTANCES[distance] + TERRAINS[terrain] + vast


def place(travel: dict[str, Any] | None, node: int, *, by: str) -> dict[str, Any]:
    """The Warden puts the party at a point. A journey under way ends; its destination stays unless it is here."""
    travel = {**empty(), **(travel or {})}
    if node == travel['node']:
        return travel
    at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    travel = {
        **{k: v for k, v in travel.items() if k != 'journey'},
        'node': node,
        'log': ([{'node': node, 'at': at, 'by': by or ''}] + list(travel['log']))[:LOG_LIMIT],
    }
    if travel.get('goal') == node:
        travel.pop('goal')
    return travel


def set_goal(travel: dict[str, Any] | None, node: int | None) -> dict[str, Any]:
    """The Warden marks the point the party heads for, or clears it (None). A new destination is a new journey."""
    travel = {**empty(), **(travel or {})}
    if node == travel.get('goal'):
        return travel
    travel.pop('journey', None)
    travel.pop('goal', None)
    if node is not None and node != travel['node']:
        travel['goal'] = node
    return travel


def travel_watch(
    travel: dict[str, Any], *, path: str, distance: str, terrain: str, vast: int = 0, by: str = '', rng: Any = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """One watch of the journey to the party's destination. The first watch sets the journey from the Warden's
    choices; later ones keep it. Returns travel and what happened:
    {'path', 'roll' (None on a road), 'lost', 'done', 'watches', 'arrived', 'goal'}."""
    import secrets

    rng = rng or secrets.SystemRandom()
    travel = {**empty(), **(travel or {})}
    if travel['node'] is None:
        raise ValueError(N_('Place the party on the map first, then travel.'))
    if travel.get('goal') is None:
        raise ValueError(N_('Choose where the party is headed.'))
    journey: dict[str, Any] | None = travel.get('journey')
    if not journey:
        journey = {
            'path': path,
            'distance': distance,
            'terrain': terrain,
            'vast': vast,
            'watches': watches(path, distance, terrain, vast),
            'done': 0,
        }
    report: dict[str, Any] = {
        'path': journey['path'],
        'roll': None,
        'lost': False,
        'watches': journey['watches'],
        'arrived': False,
        'goal': travel['goal'],
    }
    if LOST_ON[journey['path']]:
        report['roll'] = rng.randint(1, 6)
        report['lost'] = report['roll'] <= LOST_ON[journey['path']]
    if not report['lost']:
        journey = {**journey, 'done': journey['done'] + 1}
    report['done'] = journey['done']
    if journey['done'] >= journey['watches']:
        report['arrived'] = True
        return place(travel, travel['goal'], by=by), report
    return {**travel, 'journey': journey}, report
