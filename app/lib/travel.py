"""The Travel dialog's choices (#604): the maps a party was shown that it can travel on."""

from __future__ import annotations

from flask import url_for
from flask_babel import _
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.party import Party


def travel_choices(target: Party, known: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The party's maps for the Travel dialog (#604): where it is, where it's headed, and where it can go. A hex map
    offers its named hexes; a pointcrawl, drawn or image map the points the party was shown. known: its known_entries(), when the caller has them."""
    from app.lib.campaigns import known_entries, revealed_maps
    from app.lib import hexes, journeys
    from app.lib.campaigns import map_projection

    choices = []
    for pointcrawl, row in revealed_maps(target.id):
        if pointcrawl.kind not in ('hex', *journeys.KINDS):
            continue
        travel = row.travel or {}
        choice = {
            'id': pointcrawl.id,
            'title': row.title,
            'hex': pointcrawl.kind == 'hex',
            'goal': travel.get('goal'),
            'url': url_for('campaigns.party_map_view', party_id=target.id, map_id=pointcrawl.id),
        }
        if pointcrawl.kind == 'hex':
            grid = pointcrawl.hex_grid or hexes.default_grid()

            def label(key: str, grid: dict[str, Any] = grid) -> str:
                name = grid['cells'].get(key, {}).get('name')
                return f'{hexes.hex_label(key)} · {name}' if name else hexes.hex_label(key)

            named = sorted(
                (key for key, cell in grid['cells'].items() if cell.get('name') and key != travel.get('hex')),
                key=lambda key: hexes.cell_of(key)[::-1],
            )
            choice.update(
                at=label(travel['hex']) if travel.get('hex') else None,
                goal_label=label(travel['goal']) if travel.get('goal') else None,
                places=[(key, _('Hex %(hex)s', hex=label(key))) for key in named],
            )
        else:
            if known is None:
                known = known_entries(target.id)  # Once for all its maps.
            points = {node['id']: node['title'] for node in map_projection(pointcrawl, target.id, known)['nodes']}
            goal = travel.get('goal')
            choice.update(
                at=points.get(travel.get('node')) if travel.get('node') is not None else None,
                goal_label=points.get(goal, '?') if goal is not None else None,
                journey=travel.get('journey'),
                places=[(node_id, title) for node_id, title in points.items() if node_id != travel.get('node')],
            )
        choices.append(choice)
    return choices
