"""Authorization and explicit player projections for warden content."""

from __future__ import annotations

import math
import random
from flask import abort, current_app
from flask_login import current_user

from app.models import (
    db,
    Campaign,
    ContentEntry,
    Party,
    PartyPresentation,
    PointcrawlMap,
    MapNode,
    MapEdge,
)
from app.socket_events import party_recipient_ids
from app.lib.map_drawing import EMPTY_DRAWING, validate_drawing, validate_node_geometry
from app.lib.rich_content import normalize_content, render_content, RICH_PREFIX
from app.lib.article_references import private_reference_urls, reference_urls
from app.lib.hexes import default_grid, remap, validate_grid
from app.lib.content_types import (
    CATEGORIES,
    HEX_ARTICLE_TYPES,
    POINT_TYPES,
    ARTICLE_MAP_KINDS,
    legacy_point_type,
    accepts_article_parent,
)
from sqlalchemy import select
from sqlalchemy.orm import contains_eager, joinedload, selectinload
from typing import Any, TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Iterable

    from flask_sqlalchemy.query import Query

PATH_TYPES = ('standard', 'hidden', 'conditional')
# An image map (#506) is a picture with pins: its drawing is one locked image (maps/editor.js).
# A hex map (#520) is a drawing over a grid of hexes painted with terrain (app/lib/hexes.py).
MAP_KINDS = ('realm', 'dungeon', 'forest', 'freeform', 'image', 'hex')


def article_map_kind(kind: str) -> str:
    """The map kind an article's type gives: image and hex maps are freeform maps with a picture or a grid."""
    return 'freeform' if kind in ('image', 'hex') else kind


OwnedT = TypeVar('OwnedT', Campaign, PointcrawlMap, ContentEntry)


def owned(model: type[OwnedT], object_id: int) -> OwnedT:
    obj = db.get_or_404(model, object_id)
    owner_id = obj.entry.owner_id if isinstance(obj, PointcrawlMap) else obj.owner_id
    if owner_id != current_user.id:
        abort(403)
    return obj


def delete_party_notes(party_id: int) -> None:
    """Party notes exist only for their party: delete them with it. The caller commits."""
    from app.lib.content_types import PARTY_NOTE

    for entry in (
        ContentEntry.query.join(PartyPresentation)
        .filter(PartyPresentation.party_id == party_id, ContentEntry.category == PARTY_NOTE)
        .all()
    ):
        db.session.delete(entry)


def party_access(party_id: int, editing: bool = False) -> Party:
    party = db.get_or_404(Party, party_id)
    if party.owner != current_user.id if editing else current_user.id not in party_recipient_ids(party):
        abort(403)
    return party


def text_value(value: str | None, limit: int = 50000, required: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        abort(400, 'Invalid or missing text.')
    return value.strip()


def integer(value: Any) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError()
        return int(str(value))
    except (TypeError, ValueError):
        abort(400, 'Invalid integer.')


# A party pin's colours (#533), the first the default; static/src/js/maps/scene.js draws them.
PIN_COLORS = ('red', 'orange', 'yellow', 'green', 'blue', 'purple')


def pin_color(value: str | None) -> str:
    """A colour a pin may have, or the default one."""
    return value if value in PIN_COLORS else PIN_COLORS[0]


def coordinate(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        abort(400, 'Invalid coordinate.')
    if not math.isfinite(number) or abs(number) > 100000:
        abort(400, 'Invalid coordinate.')
    return number


def check_version(obj: Any, supplied: Any) -> None:
    if integer(supplied) != (obj.version if obj else 0):
        abort(409, 'This content changed in another tab. Reload before saving.')


def campaign_for(value: str | None) -> Campaign | None:
    return owned(Campaign, integer(value)) if value not in (None, '') else None


def publishable_party(entry: ContentEntry, party_id: int) -> Party:
    """A party I run that may be shown this article: one of the article's campaign's parties.

    Unfiled articles can be shown to any of my parties, and a party already shown the article
    (from another campaign, before parties lived in campaigns) can still be updated."""
    party = party_access(party_id, editing=True)
    if (
        entry.campaign_id is not None
        and party.campaign_id not in (None, entry.campaign_id)
        and not any(p.party_id == party.id for p in entry.presentations)
    ):
        abort(403)
    return party


def content_value(value: str) -> str:
    return normalize_content(text_value(value, 5 * 1024 * 1024))


def map_related_ids(entry: ContentEntry) -> set[int]:
    """Structural links follow geometry, including maps created before this feature."""
    targets = set()
    if entry.pointcrawl:
        for node in entry.pointcrawl.nodes:
            targets.add(node.entry_id)
            if node.nested_map:
                targets.add(node.nested_map.entry_id)
    for node in entry.map_nodes:
        if node.nested_map:
            targets.add(node.nested_map.entry_id)
    return targets - {entry.id}


def preload_entries(entries: Iterable[ContentEntry]) -> None:
    """Load what map_only() and map_related_ids() read (an entry's map and its points, the entry's own points
    on other maps, its links and its paths) for all these entries at once: a few queries instead of a few per
    entry. Entries already loaded keep what they have."""
    ids = [entry.id for entry in entries if entry.id is not None]
    if not ids:
        return
    db.session.scalars(
        select(ContentEntry)
        .where(ContentEntry.id.in_(ids))
        .options(
            selectinload(ContentEntry.pointcrawl).selectinload(PointcrawlMap.nodes).selectinload(MapNode.nested_map),
            selectinload(ContentEntry.map_nodes).selectinload(MapNode.nested_map),
            selectinload(ContentEntry.links),
            selectinload(ContentEntry.map_edges),
        )
    ).all()


def preload_map(pointcrawl: PointcrawlMap, contents: bool) -> None:
    """Load what map_projection() reads of a map's points and paths at once, instead of a few queries for each.
    contents: also what tells whether a point holds anything (its children, its own map's points and paths)."""
    points = selectinload(PointcrawlMap.nodes)
    entries = points.selectinload(MapNode.entry)
    options = [
        entries.selectinload(ContentEntry.pointcrawl),
        points.selectinload(MapNode.nested_map),
        selectinload(PointcrawlMap.edges).selectinload(MapEdge.entry),
    ]
    if contents:
        options.append(entries.selectinload(ContentEntry.children))
        for nested in (entries.selectinload(ContentEntry.pointcrawl), points.selectinload(MapNode.nested_map)):
            options += [nested.selectinload(PointcrawlMap.nodes), nested.selectinload(PointcrawlMap.edges)]
    db.session.scalars(select(PointcrawlMap).where(PointcrawlMap.id == pointcrawl.id).options(*options)).all()


def map_only(entry: ContentEntry) -> bool:
    """A map and nothing else: no text of its own, and not a point on another map (a dungeon point with its
    rooms' map is an article with a map). Maps are listed and opened apart from articles."""
    return entry.pointcrawl is not None and not entry.map_nodes and not (entry.body or '').strip()


def article_entries(entries: list[ContentEntry]) -> list[ContentEntry]:
    """The articles among these entries: maps (and their pins' notes) are listed apart."""
    return [entry for entry in entries if not map_only(entry) and entry.category != 'map_note']


def reveal_entry(entry: ContentEntry, party: Party) -> PartyPresentation:
    """Show one article (or map) to a party: it reads the original. Returns its row. The caller commits."""
    # A row added earlier in this request is not in the database yet (autoflush is off): reuse it, or the
    # same article revealed twice in one save (a pin marked Reveal with the map, and Also reveal its pins)
    # would add a second row for the party (#500).
    row = next(
        (
            pending
            for pending in db.session.new
            if isinstance(pending, PartyPresentation) and pending.entry is entry and pending.party is party
        ),
        None,
    )
    if row is None:
        row = PartyPresentation.query.filter_by(entry_id=entry.id, party_id=party.id).first()
    if row is None:
        row = PartyPresentation(entry=entry, party=party)
        db.session.add(row)
    row.title = (entry.title or '').strip()[:200] or 'Untitled'
    row.body, row.path_type, row.published = entry.body, entry.path_type, True
    row.references = dict(entry.references or {})
    return row


def reveal_with_map(entry: ContentEntry, party: Party) -> None:
    """A map was shown to a party: show it the pins marked Reveal with the map too (#482). The caller commits."""
    if entry.pointcrawl is not None:
        for node in entry.pointcrawl.nodes:
            if node.reveal:
                reveal_entry(node.entry, party)


# ----- World Map (#482, #488): the campaign's main map, opened by a party's World Map button -----

PIN_SIZES = {'small': 16, 'medium': 24, 'large': 34}  # Pin size (#482, #494): the map draws markers 18, 26 or 38 wide.


def campaign_maps(campaign: Campaign | None) -> list[PointcrawlMap]:
    """The campaign's maps (map articles and articles with a map), by title."""
    if campaign is None:
        return []
    return (
        PointcrawlMap.query.join(ContentEntry, PointcrawlMap.entry_id == ContentEntry.id)
        .filter(ContentEntry.campaign_id == campaign.id)
        .order_by(ContentEntry.title, PointcrawlMap.id)
        .all()
    )


def world_map(campaign: Campaign | None) -> PointcrawlMap | None:
    """The campaign's World Map, or None (no campaign, or none chosen yet)."""
    return next((item for item in campaign_maps(campaign) if item.world_map), None)


def set_world_map(campaign: Campaign, pointcrawl: PointcrawlMap | None) -> None:
    """Make pointcrawl (one of the campaign's maps) its World Map; None: it has none. The caller commits."""
    for item in campaign_maps(campaign):
        if item.world_map and item is not pointcrawl:
            item.world_map = False
    if pointcrawl is not None:
        pointcrawl.world_map = True


def material_hierarchy(entries: list[ContentEntry]) -> list[dict[str, Any]]:
    """Project existing map containment, without turning POIs into root cards.

    Locations may be reused and legacy maps may contain cycles. Expand each
    original once, keeping subsequent occurrences as navigable references.
    Only entries in the requested owner/workspace scope can enter the tree.
    """
    by_id = {entry.id: entry for entry in entries}
    maps = {
        pointcrawl.id: pointcrawl.entry_id
        for pointcrawl in PointcrawlMap.query.filter(PointcrawlMap.entry_id.in_(by_id)).all()
    }
    children: dict[int | None, dict[int, None]] = {entry_id: {} for entry_id in by_id}  # Ordered sets of child ids.
    contained = set()
    for entry in by_id.values():
        if entry.parent_id in by_id:
            children[entry.parent_id][entry.id] = None
            contained.add(entry.id)
    for node in MapNode.query.filter(MapNode.map_id.in_(maps)).order_by(MapNode.number, MapNode.id):
        if node.entry_id not in by_id:
            continue
        parent_id = by_id[node.entry_id].parent_id
        ancestor, seen = parent_id, set()
        while ancestor in by_id and ancestor not in seen and ancestor != maps[node.map_id]:
            seen.add(ancestor)
            ancestor = by_id[ancestor].parent_id
        grouped = parent_id in by_id and ancestor == maps[node.map_id]
        children[parent_id if grouped else maps[node.map_id]][node.entry_id] = node.number
        contained.add(node.entry_id)
        if node.nested_map_id in maps and maps[node.nested_map_id] != node.entry_id:
            nested_id = maps[node.nested_map_id]
            children[node.entry_id][nested_id] = None
            contained.add(nested_id)
    for edge in MapEdge.query.filter(MapEdge.map_id.in_(maps)):
        if edge.entry_id in by_id:
            parent_id = by_id[edge.entry_id].parent_id
            children[parent_id if parent_id in by_id else maps[edge.map_id]][edge.entry_id] = None
            contained.add(edge.entry_id)
    expanded = set()

    def branch(entry_id: int, number: int | None = None, depth: int = 0) -> dict[str, Any]:
        item: dict[str, Any] = {'entry': by_id[entry_id], 'number': number, 'children': []}
        if entry_id in expanded or depth >= 20:
            return item
        expanded.add(entry_id)
        item['children'] = [
            branch(child_id, child_number, depth + 1) for child_id, child_number in children[entry_id].items()
        ]
        return item

    roots = [branch(entry_id) for entry_id in by_id if entry_id not in contained]
    # Keep rootless legacy cycles accessible instead of silently hiding them.
    for entry_id in by_id:
        if entry_id not in expanded:
            roots.append(branch(entry_id))
    return roots


def material_deletion_plan(
    selected: list[ContentEntry], owner_id: int, campaign_id: int | None
) -> tuple[dict[int, ContentEntry], dict[int, PointcrawlMap]]:
    """Follow containment, never arbitrary related-material links; tolerate cycles."""
    entries, maps = {}, {}
    pending = list(selected)
    while pending:
        entry = pending.pop()
        if entry.id in entries:
            continue
        if entry.owner_id != owner_id or entry.campaign_id != campaign_id:
            abort(409, 'Linked content belongs to another workspace. Move it before deleting.')
        entries[entry.id] = entry
        pending.extend(entry.children)
        if entry.pointcrawl:
            pointcrawl = entry.pointcrawl
            maps[pointcrawl.id] = pointcrawl
            pending.extend(node.entry for node in pointcrawl.nodes)
            pending.extend(edge.entry for edge in pointcrawl.edges)
            for entrance in pointcrawl.entrances:
                maps[entrance.map_id] = entrance.map
        for node in entry.map_nodes:
            maps[node.map_id] = node.map
            if node.nested_map:
                pending.append(node.nested_map.entry)
            pending.extend(edge.entry for edge in list(node.outgoing) + list(node.incoming))
        for edge in entry.map_edges:
            maps[edge.map_id] = edge.map
    # Even indirect changes to geometry must remain in the authorized workspace.
    if any(m.entry.owner_id != owner_id or m.entry.campaign_id != campaign_id for m in maps.values()):
        abort(409, 'Linked content belongs to another workspace. Move it before deleting.')
    return entries, maps


def map_deletion_plan(
    pointcrawl: PointcrawlMap, owner_id: int, campaign_id: int | None
) -> tuple[dict[int, ContentEntry], dict[int, PointcrawlMap]]:
    """Delete a map and keep its articles (#613): its places, paths and the maps inside them stay, as articles.

    Only the map goes, with its pins' own notes; an article that also has text keeps its text and loses its map.
    Returns (entries, maps) as material_deletion_plan does: the entries deleted, and the maps changed or deleted."""
    entry = pointcrawl.entry
    if entry.owner_id != owner_id or entry.campaign_id != campaign_id:
        abort(409, 'Linked content belongs to another workspace. Move it before deleting.')
    entries = {entry.id: entry} if map_only(entry) else {}
    for node in pointcrawl.nodes:  # A pin's note belongs to its pin, unless it is on another map too.
        if node.entry.category == 'map_note' and all(other.map_id == pointcrawl.id for other in node.entry.map_nodes):
            entries[node.entry.id] = node.entry
    maps = {pointcrawl.id: pointcrawl}
    for node in pointcrawl.entrances:  # Points of other maps that open this one: they no longer do.
        maps[node.map_id] = node.map
    return entries, maps


def delete_material_plan(
    entries: dict[int, ContentEntry], maps: dict[int, PointcrawlMap], drop_maps: tuple[Any, ...] | set[int] = ()
) -> None:
    """Delete the planned entries; drop_maps are maps deleted on their own, their article kept (#613)."""
    audiences = set()
    for pointcrawl in maps.values():
        audiences.update(entry_audiences(pointcrawl.entry))
        if pointcrawl.entry_id not in entries and pointcrawl.id not in drop_maps:
            pointcrawl.version += 1
    for map_id in drop_maps:
        if maps[map_id].entry_id not in entries:
            maps[map_id].entry.version += 1
            db.session.delete(maps[map_id])
    for entry in entries.values():
        audiences.update(entry_audiences(entry))
        db.session.delete(entry)
    db.session.commit()
    notify_parties(audiences)


def known_entries(party_id: int) -> dict[int, dict[str, Any]]:
    """Only independently published fields; never serialize an ORM original."""
    from app.lib.campaign_wiki import first_image

    rows = (
        PartyPresentation.query.filter_by(party_id=party_id, published=True)
        .options(joinedload(PartyPresentation.entry))
        .all()
    )
    preload_entries(row.entry for row in rows)
    known = {
        row.entry_id: {
            'id': row.entry_id,
            'category': row.entry.category,
            'reference_key': row.entry.reference_key,
            'title': row.title,
            'body': row.body,
            'path_type': row.path_type,
            'version': row.version,
            # Its own image (#476) is shown with what was revealed; it mirrors the original.
            'image': row.entry.image,
            'has_image': bool(row.entry.image) or first_image(row.body) is not None,
            'links': [],
            'map_id': row.entry.pointcrawl.id if row.entry.pointcrawl else None,
            'map_kind': row.entry.pointcrawl.kind if row.entry.pointcrawl else None,
            'map_only': map_only(row.entry),
        }
        for row in rows
    }
    # A path cannot be read indirectly while its map or either endpoint is hidden.
    for row in rows:
        if row.entry.category == 'path':
            edges = row.entry.map_edges
            if edges and not any(
                edge.map.entry_id in known
                and db.session.get_one(MapNode, edge.source_id).entry_id in known
                and db.session.get_one(MapNode, edge.target_id).entry_id in known
                for edge in edges
            ):
                known.pop(row.entry_id, None)
    for row in rows:
        if row.entry_id in known:
            known[row.entry_id]['references'] = reference_urls(row.body, row.references, known, party_id)
            known[row.entry_id]['links'] = [
                {'id': target_id, 'title': known[target_id]['title']}
                for target_id in sorted({link.target_id for link in row.entry.links} | map_related_ids(row.entry))
                if target_id in known
            ]
    for entry in known.values():
        entry.pop('reference_key', None)
    return known


def party_knowledge_tree(
    party_id: int, known: dict[int, dict[str, Any]] | None = None
) -> tuple[list[dict[Any, Any]], list[dict[Any, Any]]]:
    """The party's articles, flat and as a tree. known: its known_entries(), when the caller has them."""
    # Maps are listed apart (the party opens them from its Map button); paths live on their maps.
    entries = {
        entry_id: entry
        for entry_id, entry in (known_entries(party_id) if known is None else known).items()
        if not entry['map_only']
        and entry['category'] != 'map_note'
        and (entry['category'] != 'path' or not db.session.get_one(ContentEntry, entry_id).map_edges)
    }
    hierarchy = material_hierarchy(ContentEntry.query.filter(ContentEntry.id.in_(entries)).all())

    def published_items(items: list[dict[str, Any]]) -> None:
        for item in items:
            item['entry'] = entries[item['entry'].id]
            published_items(item['children'])

    published_items(hierarchy)
    return list(entries.values()), hierarchy


def map_projection(
    pointcrawl: PointcrawlMap, party_id: int | None = None, known: dict[int, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A map with its points and paths: all of it for the Warden, or what a party was shown (party_id, and its
    known_entries() when the caller has them)."""
    if party_id is None:
        known = None
    elif known is None:
        known = known_entries(party_id)
    if known is not None and pointcrawl.entry_id not in known:
        abort(404)
    preload_map(pointcrawl, contents=known is None)
    articles: dict[tuple[int, int | None], list[ContentEntry]] = {}

    def content(entry: ContentEntry) -> dict[str, Any] | None:
        if known is not None:
            return known.get(entry.id)
        return {
            'id': entry.id,
            'title': entry.title,
            'body': entry.body,
            'path_type': entry.path_type,
            'references': private_reference_urls(entry, articles),
        }

    root = content(pointcrawl.entry)
    assert root is not None  # A party only gets here for a map it was shown (checked above).
    result = {
        'id': pointcrawl.id,
        'kind': pointcrawl.kind,
        'title': root['title'],
        'body': root['body'],
        'nodes': [],
        'edges': [],
    }
    # A party that was shown the map sees its current drawing (there are no drawing snapshots).
    result['drawing'] = pointcrawl.drawing or EMPTY_DRAWING
    result['pin_size'] = PIN_SIZES.get(pointcrawl.pin_size, PIN_SIZES['medium'])  # Everyone sees the Warden's choice.
    if pointcrawl.kind == 'hex':  # Its grid and terrain (#520), like its drawing: what the fog covers is only hidden.
        result['hex_grid'] = pointcrawl.hex_grid or default_grid()
    if known is None:
        result.update(version=pointcrawl.version, kind=pointcrawl.kind)
        result['has_contents'] = bool(
            pointcrawl.entry.children
            or pointcrawl.nodes
            or pointcrawl.edges
            or (pointcrawl.drawing or {}).get('elements')
        )
        if pointcrawl.kind == 'realm':
            result['article_version'] = pointcrawl.entry.version
            result['realm_sections'] = [
                child.category
                for child in pointcrawl.entry.children
                if child.category in ('topography', 'pois', 'paths')
            ]
    for node in sorted(pointcrawl.nodes, key=lambda n: (n.number, n.id)):
        item = content(node.entry)
        if item is None:
            continue
        nested = node.nested_map or node.entry.pointcrawl
        result['nodes'].append(
            {
                'id': node.id,
                'entry_id': node.entry_id,
                **({'entry_version': node.entry.version} if known is None else {}),
                **(
                    {
                        'has_contents': bool(
                            node.entry.children
                            or (nested and (nested.nodes or nested.edges or (nested.drawing or {}).get('elements')))
                        )
                    }
                    if known is None
                    else {}
                ),
                'number': node.number,
                'x': node.x,
                'y': node.y,
                'geometry': node.geometry,
                'category': node.entry.category if known is None else item['category'],
                **({'is_heart': node.entry.is_heart, 'reveal': node.reveal} if known is None else {}),
                'title': item['title'],
                'body': item['body'],
                'references': item.get('references', {}),
                'nested_map_id': nested.id if nested and (known is None or nested.entry_id in known) else None,
                'nested_entry_id': nested.entry_id if nested and (known is None or nested.entry_id in known) else None,
            }
        )
    visible = {node['id'] for node in result['nodes']}
    # Expose the seed relationship only when both articles are visible.
    terrain_nodes: dict[int | None, int] = {
        node.entry_id: node.id for node in pointcrawl.nodes if node.id in visible and node.entry.category == 'terrain'
    }
    parents = {node.id: node.entry.parent_id for node in pointcrawl.nodes}
    for node in result['nodes']:
        if node['category'] == 'landmark' and parents[node['id']] in terrain_nodes:
            node['terrain_id'] = terrain_nodes[parents[node['id']]]
    for edge in pointcrawl.edges:
        item = content(edge.entry)
        if item is not None and edge.source_id in visible and edge.target_id in visible:
            result['edges'].append(
                {
                    'id': edge.id,
                    'entry_id': edge.entry_id,
                    **({'entry_version': edge.entry.version} if known is None else {}),
                    'source': edge.source_id,
                    'target': edge.target_id,
                    'title': item['title'],
                    'body': item['body'],
                    'path_type': item['path_type'],
                    'references': item.get('references', {}),
                }
            )
    return result


def notify_parties(party_ids: set[int] | list[int]) -> None:
    from app import socketio

    for party_id in set(party_ids):
        party = db.session.get(Party, party_id)
        if party is None:
            continue
        for user_id in party_recipient_ids(party):
            try:
                socketio.emit('campaign_content_changed', {'party_id': party.id}, room=f'user_{user_id}')
            except Exception:
                current_app.logger.exception('Unable to notify party about published content')


def entry_audiences(entry: ContentEntry) -> set[int]:
    return {p.party_id for p in entry.presentations if p.published}


def save_geometry(pointcrawl: PointcrawlMap, data: dict[str, Any], *, nested_draft: bool = False) -> None:
    """Save geometry and explicitly edited private cards with separate version checks."""
    check_version(pointcrawl, data.get('version'))
    if 'drawing' in data:
        pointcrawl.drawing = validate_drawing(data['drawing'])
    if pointcrawl.kind == 'hex' and 'hex_grid' in data:
        save_hex_grid(pointcrawl, data['hex_grid'])
    nodes, edges = data.get('nodes'), data.get('edges')
    if not isinstance(nodes, list) or not isinstance(edges, list) or len(nodes) > 200 or len(edges) > 800:
        abort(400, 'A map supports up to 200 locations and 800 paths.')
    if sum(isinstance(node, dict) and node.get('nested_draft') is not None for node in nodes) > 20:
        abort(400, 'Generate at most 20 linked maps in one save.')
    groups = {child.category: child for child in pointcrawl.entry.children if child.category in ('pois', 'paths')}
    existing_nodes = {n.id: n for n in pointcrawl.nodes}
    existing_edges = {e.id: e for e in pointcrawl.edges}

    def edit_card(entry: ContentEntry, item: dict[str, Any]) -> None:
        if not item.get('content_changed'):
            return
        check_version(entry, item.get('entry_version'))
        entry.title = text_value(item.get('title', ''), 200, True)
        entry.body = content_value(item.get('body', ''))
        if entry.category != 'path' and entry.category in POINT_TYPES:  # A hex's NPC or rumour keeps its type (#520).
            category = point_category(item, entry.category)
            if entry.pointcrawl and ARTICLE_MAP_KINDS.get(category) != article_map_kind(entry.pointcrawl.kind):
                abort(400, 'Keep the map type for this article.')
            entry.category = category
            entry.is_heart = heart_value(item, entry.category, entry.is_heart)
        if entry.category == 'path':
            if item.get('path_type') not in PATH_TYPES:
                abort(400, 'Invalid path type.')
            entry.path_type = item['path_type']
        entry.version += 1

    resolved, used_entries, numbers = {}, set(), set()
    for item in nodes:
        if not isinstance(item, dict):
            abort(400)
        key = str(item.get('id', ''))
        if not key or key in resolved:
            abort(400, 'Duplicate location.')
        if key.startswith('new-'):
            if item.get('entry_id'):
                entry = owned(ContentEntry, integer(item['entry_id']))
                # A pin or a hex holds any article of the campaign (#520, #614): a place, an encounter, a rumour.
                linkable = POINT_TYPES | {'location'} | HEX_ARTICLE_TYPES
                if entry.category not in linkable or entry.campaign_id != pointcrawl.entry.campaign_id:
                    abort(400, 'Choose a location from this campaign.')
            else:
                entry = ContentEntry(
                    owner_id=current_user.id,
                    campaign_id=pointcrawl.entry.campaign_id,
                    module_id=pointcrawl.entry.module_id,
                    category=point_category(item),
                    is_heart=heart_value(item, point_category(item)),
                    title=text_value(item.get('title', ''), 200, True),
                    body=content_value(item.get('body', '')),
                )
                db.session.add(entry)
                db.session.flush()
            if not entry.parent and 'pois' in groups and entry.category != 'map_note':
                entry.parent = groups['pois']
            node = MapNode(map=pointcrawl, entry=entry)
            db.session.add(node)
        else:
            found_node = existing_nodes.get(integer(key))
            if found_node is None:
                abort(400, 'Location does not belong to this map.')
            node = found_node
            edit_card(node.entry, item)
        if node.entry.id in used_entries:
            abort(400, 'A location can appear only once on a map.')
        used_entries.add(node.entry.id)
        node.number = integer(item.get('number'))
        if node.number < 1 or node.number in numbers:
            abort(400, 'Location numbers must be positive and unique.')
        numbers.add(node.number)
        node.x, node.y = coordinate(item.get('x')), coordinate(item.get('y'))
        if 'reveal' in item:  # Reveal with the map (#482).
            node.reveal = item['reveal'] is True
        if 'geometry' in item:
            node.geometry = validate_node_geometry(item['geometry'], node.entry.category)
        nested_id = item.get('nested_map_id')
        draft = item.get('nested_draft')
        if draft is not None:
            # Only one generated level per request; never overwrite a linked map's contents.
            if nested_draft or nested_id not in (None, '') or not isinstance(draft, dict):
                abort(400, 'Invalid nested map draft.')
            if draft.get('kind') not in ('dungeon', 'forest'):
                abort(400, 'Choose a dungeon or forest.')
            nested_entry = node.entry
            nested = nested_entry.pointcrawl
            if nested and (nested.nodes or nested.edges or (nested.drawing and nested.drawing != EMPTY_DRAWING)):
                abort(409, 'This article already has a map. Open it to edit its contents.')
            if not key.startswith('new-') or item.get('entry_id'):
                check_version(
                    nested_entry, integer(item.get('entry_version')) + (1 if item.get('content_changed') else 0)
                )
                if not item.get('content_changed'):
                    nested_entry.version += 1
            nested_entry.category = draft['kind']
            nested_entry.is_heart = False
            generated_body = content_value(draft.get('body', ''))
            if nested_entry.body.startswith(RICH_PREFIX):
                nested_entry.body = content_value(nested_entry.body + str(render_content(generated_body)))
            else:
                nested_entry.body = content_value('\n\n'.join(filter(None, [nested_entry.body, generated_body])))
            if nested is None:
                nested = PointcrawlMap(entry=nested_entry, kind=draft['kind'])
            else:
                nested.kind = draft['kind']
            db.session.add(nested)
            # Flush only once the parent node has all required geometry fields.
            db.session.flush()
            save_geometry(nested, {**draft, 'version': nested.version}, nested_draft=True)
            save_article_children(nested_entry, draft.get('children', []))
            nested_id = nested.id
        nested = owned(PointcrawlMap, integer(nested_id)) if nested_id not in (None, '') else None
        if nested and (nested.id == pointcrawl.id or nested.entry.campaign_id != pointcrawl.entry.campaign_id):
            abort(400, 'Choose another map from this campaign.')
        node.nested_map = nested or node.entry.pointcrawl
        resolved[key] = node
    # Populate IDs only after all required geometry fields have been assigned.
    db.session.flush()
    used_edges, pairs = set(), set()
    for item in edges:
        if not isinstance(item, dict):
            abort(400)
        source, target = resolved.get(str(item.get('source'))), resolved.get(str(item.get('target')))
        if source is None or target is None or source == target:
            abort(400, 'Paths must connect two locations on this map.')
        pair = tuple(sorted((source.id, target.id)))
        if pair in pairs:
            abort(400, 'Duplicate path.')
        pairs.add(pair)
        key = str(item.get('id', ''))
        if key.startswith('new-'):
            kind = item.get('path_type', 'standard')
            if kind not in PATH_TYPES:
                abort(400)
            entry = ContentEntry(
                owner_id=current_user.id,
                campaign_id=pointcrawl.entry.campaign_id,
                module_id=pointcrawl.entry.module_id,
                category='path',
                title=text_value(item.get('title', 'Path'), 200, True),
                body=content_value(item.get('body', '')),
                path_type=kind,
            )
            if 'paths' in groups:
                entry.parent = groups['paths']
            edge = MapEdge(map=pointcrawl, entry=entry)
            db.session.add(edge)
        else:
            found_edge = existing_edges.get(integer(key))
            if found_edge is None or found_edge.id in used_edges:
                abort(400, 'Invalid path.')
            edge = found_edge
            edit_card(edge.entry, item)
        edge.source_id, edge.target_id = source.id, target.id
        used_edges.add(edge.id)
    # Explicitly remove path originals, including their party presentations.
    for edge in existing_edges.values():
        if edge.id not in used_edges:
            db.session.delete(edge.entry)
    retained = {node.id for node in resolved.values()}
    for node in existing_nodes.values():
        if node.id not in retained:
            parent = node.entry.parent
            if parent and parent.category == 'pois' and parent.parent_id == pointcrawl.entry_id:
                node.entry.parent = None
            if node.entry.category == 'map_note' and len(node.entry.map_nodes) == 1:
                db.session.delete(node.entry)  # A pin's note is part of the pin: removing the pin removes it.
            db.session.delete(node)
    for node in resolved.values():
        if node.nested_map and node.nested_map.entry is not node.entry:
            continue  # Preserve legacy linked originals and their saved contents.
        own_map = node.entry.pointcrawl
        if own_map and not node.nested_map:
            node.nested_map = own_map
    pointcrawl.version += 1


def save_hex_grid(pointcrawl: PointcrawlMap, value: dict[str, Any]) -> None:
    """A hex map's grid (#520). When its hexes change size or orientation, the parties' pins stay in their hexes.

    The map's own pins come in the saved graph, already moved by the editor. The caller saves the rest."""
    grid = validate_grid(value)
    old = pointcrawl.hex_grid or default_grid()
    if (old['size'], old['orientation']) != (grid['size'], grid['orientation']):
        for pin in pointcrawl.pins:
            pin.x, pin.y = remap(old, grid, pin.x, pin.y)
    pointcrawl.hex_grid = grid


def point_category(item: dict[str, Any], fallback: str = 'custom') -> str:
    category = item.get('category') or item.get('poi_kind') or fallback
    if category == 'location':
        category = legacy_point_type(item.get('title'))
    if category not in POINT_TYPES:
        abort(400, 'Choose a point of interest type.')
    return category


def heart_value(item: dict[str, Any], category: str, fallback: bool = False) -> bool:
    value = item.get('is_heart', fallback)
    if not isinstance(value, bool) or (value and category != 'settlement'):
        abort(400, 'Only a settlement can be the Heart.')
    return value


def save_article_children(
    parent: ContentEntry, children: list[dict[str, Any]], *, body: str | None = None
) -> str | None:
    """Persist a reviewed draft with server-owned ancestry and a bounded size."""
    remaining = 1000
    drafts, created = {}, []

    def create(owner: ContentEntry, rows: list[dict[str, Any]] | dict[Any, Any], depth: int) -> None:
        nonlocal remaining
        if not isinstance(rows, list) or depth > 10:
            abort(400, 'Invalid article hierarchy.')
        for row in rows:
            remaining -= 1
            if remaining < 0 or not isinstance(row, dict):
                abort(400, 'An article draft supports up to 1000 descendants.')
            category = row.get('category')
            if category not in CATEGORIES or category == 'map':
                abort(400, 'Invalid article type.')
            path_type = row.get('path_type', 'standard')
            if path_type not in PATH_TYPES:
                abort(400, 'Invalid path type.')
            child = ContentEntry(
                owner_id=parent.owner_id,
                campaign=parent.campaign,
                module=parent.module,
                parent=owner,
                category=category,
                title=text_value(row.get('title'), 200, True),
                body=content_value(row.get('body', '')),
                path_type=path_type,
                is_heart=heart_value(row, category),
            )
            db.session.add(child)
            created.append(child)
            key = row.get('draft_key')
            if key is not None:
                if not isinstance(key, str) or len(key) > 200 or key in drafts:
                    abort(400, 'Invalid generated article target.')
                drafts[key] = child
            create(child, row.get('children', []), depth + 1)

    create(parent, children, 0)
    if not drafts:
        return body
    # Flush once to obtain stable reference keys and unique article paths. All
    # replacements still belong to the caller's transaction.
    db.session.flush()
    from urllib.parse import quote

    def resolve(text: str, entry: ContentEntry) -> str:
        references = dict(entry.references or {})
        for key, child in drafts.items():
            placeholder = f'](kw-generated/{key})'
            if placeholder in text:
                target = child.source_path
                text = text.replace(placeholder, f']({quote(target, safe="/")})')
                references[target] = child.reference_key
        entry.references = references
        return text

    for entry in [parent, *created]:
        entry.body = resolve(entry.body, entry)
    return resolve(body, parent) if body is not None else None


def article_descendant_ids(entry: ContentEntry) -> set[int]:
    pending, descendants = [entry], set()
    while pending:
        child = pending.pop()
        if child.id in descendants:
            continue
        descendants.add(child.id)
        pending.extend(child.children)
        if child.pointcrawl:
            pending.extend(node.entry for node in child.pointcrawl.nodes)
            pending.extend(edge.entry for edge in child.pointcrawl.edges)
        pending.extend(node.nested_map.entry for node in child.map_nodes if node.nested_map)
    return descendants


def article_parent_choices(entries: Query, entry: ContentEntry | None = None) -> list[dict[str, str]]:
    excluded = article_descendant_ids(entry) if entry else set()
    choices = []
    for item in entries:
        if item.id in excluded:
            continue
        titles: list[str] = []
        seen, cursor = set(), item
        while (
            cursor
            and cursor.owner_id == item.owner_id
            and cursor.campaign_id == item.campaign_id
            and cursor.id not in seen
            and len(titles) < 20
        ):
            seen.add(cursor.id)
            titles.append(cursor.title)
            cursor = cursor.parent
        choices.append(
            {
                'id': str(item.id),
                'campaign_id': str(item.campaign_id or ''),
                'category': item.category,
                'parent_category': item.parent.category if item.parent else '',
                'label': ' / '.join(reversed(titles)),
            }
        )
    return choices


def set_article_parent(entry: ContentEntry, value: str | int | None, *, previous_category: str | None = None) -> None:
    parent = owned(ContentEntry, integer(value)) if value not in (None, '') else None
    if parent and (parent.campaign.id if parent.campaign else None) != (entry.campaign.id if entry.campaign else None):
        abort(400, 'Choose a parent in the same campaign.')
    if parent and entry.id:
        if parent.id in article_descendant_ids(entry):
            abort(400, 'An article cannot contain itself.')
    seen = {entry.id} if entry.id else set()
    cursor = parent
    while cursor:
        if cursor.id in seen:
            abort(400, 'An article cannot contain itself.')
        seen.add(cursor.id)
        cursor = cursor.parent
    unchanged = entry.parent is parent and previous_category == entry.category
    if parent and not unchanged and not accepts_article_parent(entry.category, parent):
        abort(400, 'Choose a parent compatible with this article type.')
    if entry.parent is not parent:
        entry.parent = parent


def ensure_article_map(entry: ContentEntry) -> PointcrawlMap | None:
    """A realm is a map: give it its canvas. Other articles stay text until someone makes them a map."""
    if entry.category != 'realm' or entry.pointcrawl:
        return entry.pointcrawl
    return attach_map(entry)


def attach_map(entry: ContentEntry) -> PointcrawlMap:
    """Make an article a map (on purpose): a canvas that places its existing child articles as points.

    Where the article is a point on other maps, its point leads into the new map."""
    if entry.pointcrawl:
        return entry.pointcrawl
    kind = ARTICLE_MAP_KINDS.get(entry.category, 'freeform')
    canvas = PointcrawlMap(entry=entry, kind=kind)
    for node in entry.map_nodes:
        if node.nested_map is None:
            node.nested_map = canvas
    db.session.add(canvas)
    if kind == 'realm':
        populate_realm_map(canvas)
        return canvas
    points: list[ContentEntry] = []
    for child in entry.children:
        if child.category == 'pois':
            points.extend(row for row in child.children if row.category in POINT_TYPES)
        elif child.category in POINT_TYPES:
            points.append(child)
    for index, point in enumerate(points[:200]):
        db.session.add(
            MapNode(
                map=canvas,
                entry=point,
                number=index + 1,
                x=150 + (index % 5) * 220,
                y=150 + (index // 5) * 180,
                nested_map=point.pointcrawl,
            )
        )
    return canvas


def ensure_article_tree_maps(entry: ContentEntry) -> None:
    for child in entry.children:
        ensure_article_tree_maps(child)
    ensure_article_map(entry)


def place_new_realm_poi(entry: ContentEntry) -> None:
    """Place a newly attached POI without restoring deliberately removed points."""
    parent = entry.parent
    realm = parent.parent if parent and parent.category == 'pois' else None
    if not realm or realm.category != 'realm' or entry.category not in POINT_TYPES:
        return
    if entry.owner_id != realm.owner_id or entry.campaign is not realm.campaign:
        abort(409, 'The point of interest must belong to the same campaign and owner.')
    # Populate a missing realm canvas from persisted IDs and campaign keys.
    db.session.flush()
    canvas = ensure_article_map(realm)
    assert canvas is not None  # A realm always gets its canvas.
    if any(node.entry is entry for node in canvas.nodes):
        return
    if len(canvas.nodes) >= 200:
        abort(400, 'A map supports up to 200 points of interest.')
    number = max((node.number for node in canvas.nodes), default=0) + 1
    x = max((node.x for node in canvas.nodes), default=100) + 220
    db.session.add(MapNode(map=canvas, entry=entry, number=number, x=x, y=220, nested_map=entry.pointcrawl))
    canvas.version += 1


def populate_realm_map(canvas: PointcrawlMap, beside: bool = True) -> bool:
    """Place existing setting articles without duplicating or moving saved points.

    beside: put the terrains to the right of points already on the map (an upgrade, which never moves them).
    A map just generated passes False: its locations are scattered over the realm area (realmSpots in
    content_generators.js), and its terrains are spread over that same area, around them (#494)."""
    root = canvas.entry
    # Landmarks, waters and forests are kept with the terrain they lie in (None: none).
    terrains: list[ContentEntry] = []
    landmarks: list[tuple[ContentEntry, ContentEntry | None]] = []
    waters: list[tuple[ContentEntry, ContentEntry | None]] = []
    forests: list[tuple[ContentEntry, ContentEntry | None]] = []
    pois: list[ContentEntry] = []
    paths: list[ContentEntry] = []

    def geography(entry: ContentEntry, terrain: ContentEntry | None = None) -> None:
        if entry.category == 'terrain':
            terrains.append(entry)
            terrain = entry
        elif entry.category == 'water':
            waters.append((entry, terrain))
        elif entry.category == 'landmark':
            landmarks.append((entry, terrain))
        elif entry.category == 'forest':
            forests.append((entry, terrain))
            return  # Forest interiors have their own map.
        for child in entry.children:
            if child.category in ('topography', 'terrain', 'landmark', 'water', 'forest'):
                geography(child, terrain)

    for child in root.children:
        if child.category in ('topography', 'terrain', 'water'):
            geography(child)
        elif child.category == 'pois':
            pois.extend(point for point in child.children if point.category in POINT_TYPES)
        elif child.category == 'paths':
            paths.extend(path for path in child.children if path.category == 'path')
        elif child.category in POINT_TYPES:
            pois.append(child)
        elif child.category == 'path':
            paths.append(child)
    existing: dict[ContentEntry | None, MapNode] = {node.entry: node for node in canvas.nodes}
    new_points = set(terrains + [entry for entry, _ in landmarks + waters + forests] + pois) - set(existing)
    if len(existing) + len(new_points) > 200:
        abort(400, 'A map supports up to 200 points of interest.')
    # An upgrade goes beside an existing layout; existing coordinates stay intact.
    offset = max((node.x for node in canvas.nodes), default=-500) + 900 if canvas.nodes and beside else 350
    number = max((node.number for node in canvas.nodes), default=0)
    changed = False

    def place(entry: ContentEntry, x: float, y: float) -> MapNode:
        nonlocal number, changed
        if entry.owner_id != root.owner_id or entry.campaign_id != root.campaign_id:
            abort(409, 'Geography must belong to the same campaign and owner.')
        if entry not in existing:
            number += 1
            node = MapNode(map=canvas, entry=entry, number=number, x=x, y=y, nested_map=entry.pointcrawl)
            db.session.add(node)
            existing[entry] = node
            changed = True
        return existing[entry]

    # A digital die drop: spaced, scattered seeds instead of a row of boxes.
    # Persist their positions once; upgrades never move existing map objects.
    rng = random.Random(root.id)
    regions: list[MapNode] = []
    for entry in terrains:
        candidates = [(offset + rng.randrange(1600), 350 + rng.randrange(1200)) for _ in range(40)]
        x, y = max(
            candidates, key=lambda p: min((math.hypot(p[0] - node.x, p[1] - node.y) for node in regions), default=0)
        )
        regions.append(place(entry, x, y))
    for i, (entry, terrain) in enumerate(landmarks):
        region = existing.get(terrain)
        place(entry, region.x if region else offset + i * 220, region.y if region else 350)
    for i, (entry, terrain) in enumerate(waters):
        region = existing.get(terrain)
        place(entry, region.x + 110 if region else offset + i * 220, region.y + 270 if region else 160)
    for i, entry in enumerate(pois):
        region = regions[i % len(regions)] if regions else None
        slot = i // len(regions) if regions else i
        place(
            entry,
            region.x - 200 + (slot % 3) * 200 if region else offset + (i % 5) * 220,
            region.y - 230 + (slot // 3) * 170 if region else 350 + (i // 5) * 200,
        )
    for i, (entry, terrain) in enumerate(forests):
        region = existing.get(terrain)
        place(entry, region.x - 180 if region else offset + i * 220, region.y + 270 if region else 600)
    # Paths use their existing articles; the initial layout is schematic.
    route = list(dict.fromkeys(existing[entry] for entry in pois))
    used_paths = {edge.entry for edge in canvas.edges}
    pairs = {frozenset((edge.source_id, edge.target_id)) for edge in canvas.edges}
    if paths:
        db.session.flush()
    for path, (source, target) in zip(paths, zip(route, route[1:])):
        pair = frozenset((source.id, target.id))
        if path in used_paths or path.map_edges or pair in pairs:
            continue
        if path.owner_id != root.owner_id or path.campaign_id != root.campaign_id:
            abort(409, 'Paths must belong to the same campaign and owner.')
        db.session.add(MapEdge(map=canvas, entry=path, source_id=source.id, target_id=target.id))
        pairs.add(pair)
        changed = True
    return changed


def revealed_maps(party_id: int) -> list[tuple[PointcrawlMap, PartyPresentation]]:
    """The maps a party was shown (published copies of map articles), by title."""
    rows = (
        PartyPresentation.query.join(ContentEntry)
        .filter(PartyPresentation.party_id == party_id, PartyPresentation.published.is_(True))
        .options(contains_eager(PartyPresentation.entry))
        .all()
    )
    preload_entries(row.entry for row in rows)
    return sorted(
        ((row.entry.pointcrawl, row) for row in rows if row.entry.pointcrawl),
        key=lambda item: (item[1].title.casefold(), item[0].id),
    )
