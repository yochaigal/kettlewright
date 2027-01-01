"""The campaigns blueprint, its request hooks, and helpers the route modules share."""

from __future__ import annotations

from flask import (
    Blueprint,
    abort,
    redirect,
    request,
    url_for,
)
from flask_babel import _
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.orm import selectinload


from app.lib.token_form import TokenForm
from app.models import (
    db,
    Campaign,
    Module,
    ContentEntry,
    MapEdge,
    MapNode,
    Party,
    PointcrawlMap,
)
from app.lib.campaign_import import (
    MAX_ARCHIVE,
)
from app.lib.campaigns import (
    CATEGORIES,
    PATH_TYPES,
    campaign_for,
    integer,
    owned,
    render_content,
    save_geometry,
    text_value,
    content_value,
    save_article_children,
    POINT_TYPES,
)
from app.lib.rich_content import content_excerpt
from app.lib.article_references import private_reference_urls
from app.lib.content_types import CATEGORY_GROUPS, CATEGORY_ROOTS, ARTICLE_MAP_KINDS, ARTICLE_PARENT_TYPES, PARTY_NOTE
from app.lib.campaigns import (
    map_only,
    ensure_article_tree_maps,
    populate_realm_map,
)
from app.lib.material_images import cleanup_images
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.campaign import PartyPresentation
    from flask_sqlalchemy.query import Query
    from werkzeug.datastructures import MultiDict
    from werkzeug.wrappers import Response as WerkzeugResponse


campaigns = Blueprint('campaigns', __name__)


@campaigns.before_request
@login_required
def authorize() -> None:
    # Validate the whole operation before flushing partial edits or advancing versions.
    db.session.autoflush = False
    if request.endpoint in (
        'campaigns.new_map',
        'campaigns.map_data',
        'campaigns.new_entry',
        'campaigns.edit_entry',
        'campaigns.reveal',
    ):
        request.max_content_length = 32 * 1024 * 1024
        request.max_form_memory_size = 32 * 1024 * 1024
    if request.endpoint == 'campaigns.import_archive':
        request.max_content_length = MAX_ARCHIVE + 1024 * 1024
    if request.method == 'POST' and not TokenForm().validate_on_submit():
        abort(400, 'Invalid CSRF token.')


@campaigns.after_request
def private_response(response: WerkzeugResponse) -> WerkzeugResponse:
    if request.method == 'POST':
        if response.status_code >= 400:
            db.session.rollback()
        cleanup_images()
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@campaigns.errorhandler(StaleDataError)
@campaigns.errorhandler(IntegrityError)
def conflict(error: Exception) -> tuple[str, int]:
    db.session.rollback()
    return _('This content changed in another tab. Reload before saving.'), 409


@campaigns.app_template_global('csrf_token')
def csrf_token() -> str:
    """A CSRF token for small forms on any page (the star button, #476)."""
    from flask_wtf.csrf import generate_csrf

    return generate_csrf()


@campaigns.context_processor
def common_context() -> dict[str, Any]:
    return {
        'content_categories': CATEGORIES,
        'category_groups': CATEGORY_GROUPS,
        'category_roots': CATEGORY_ROOTS,
        'article_map_kinds': ARTICLE_MAP_KINDS,
        'article_parent_types': ARTICLE_PARENT_TYPES,
        'point_categories': {k: CATEGORIES[k] for k in CATEGORIES if k in POINT_TYPES},
        'path_types': PATH_TYPES,
        'content_form': TokenForm(),
        'render_content': render_content,
        'content_excerpt': content_excerpt,
        'private_reference_urls': private_reference_urls,
        'module_parts': _module_parts(),
        'part_badges': _part_badges,
        'is_starred': _is_starred,
        'background_anchor': _background_anchor,
        'item_anchor': _item_anchor,
        'monster_anchor': _monster_anchor,
        'monster_line': _monster_line,
    }


def _is_starred(kind: str, target_id: int, name: str = '') -> bool:
    """Whether this person starred it (#476); their stars are read once per request."""
    from flask import g
    from app.lib.stars import star_keys

    if 'star_keys' not in g:
        g.star_keys = star_keys(current_user.id)
    return (kind, target_id, name) in g.star_keys


def _background_anchor(name: str) -> str:
    from app.lib.stars import background_anchor

    return background_anchor(name)


def _item_anchor(name: str) -> str:
    from app.lib.module_items import item_anchor

    return item_anchor(name)


def _monster_anchor(name: str) -> str:
    from app.lib.module_monsters import monster_anchor

    return monster_anchor(name)


def _monster_line(monster: dict[str, Any]) -> str:
    from app.lib.module_monsters import monster_line

    return monster_line(monster)


def _module_parts() -> tuple[dict[str, Any], ...]:
    from app.lib.modules import MODULE_PARTS

    return MODULE_PARTS


def _part_badges(counts: dict[str, int]) -> list[str]:
    from app.lib.modules import part_badges

    return part_badges(counts)


def my_parties() -> list[Party]:
    return Party.query.filter_by(owner=current_user.id).order_by(Party.name).all()


def my_campaigns() -> list[Campaign]:
    return (
        Campaign.query.filter_by(owner_id=current_user.id)
        .options(selectinload(Campaign.entries))
        .order_by(Campaign.name)
        .all()
    )


def article(entry_id: int) -> ContentEntry:
    """One of my campaign articles; party notes are only reachable from their party."""
    entry = owned(ContentEntry, entry_id)
    if entry.category == PARTY_NOTE:
        abort(404)
    return entry


def library_entries() -> Query:
    return (
        ContentEntry.query.filter_by(owner_id=current_user.id)
        .filter(ContentEntry.category != PARTY_NOTE)
        .options(selectinload(ContentEntry.pointcrawl), selectinload(ContentEntry.presentations))
    )


def available_parties(entry: ContentEntry) -> list[Party]:
    """The parties an article can be revealed to: its campaign's party.

    Parties of other campaigns that were already shown it stay listed, so the Warden can still change or hide that."""
    shown = {p.party_id for p in entry.presentations}
    return sorted(
        (party for party in my_parties() if party.campaign_id == entry.campaign_id or party.id in shown),
        key=lambda party: (party.campaign_id != entry.campaign_id, party.name.casefold()),
    )


def entry_redirect(entry: ContentEntry) -> WerkzeugResponse:
    """After saving: a map goes back to its map editor, an article to the article editor."""
    if map_only(entry) and entry.pointcrawl:
        return redirect(url_for('campaigns.map_edit', map_id=entry.pointcrawl.id))
    return redirect(url_for('campaigns.edit_entry', entry_id=entry.id))


def campaign_module(campaign_id: int, module_id: int) -> tuple[Campaign, Module]:
    """One of my campaigns and one of its modules."""
    campaign = owned(Campaign, campaign_id)
    module = db.get_or_404(Module, module_id)
    if module.campaign_id != campaign.id:
        abort(404)
    return campaign, module


def module_page(module: Module) -> str:
    return url_for('campaigns.module_view', campaign_id=module.campaign_id, module_id=module.id)


def chosen_module(values: MultiDict[str, Any] | dict[str, Any]) -> Module | None:
    """The module an article goes to: module_id ("c<id>" for a campaign without modules yet), else campaign_id's
    first module. None when neither is given."""
    from app.lib.modules import default_module

    value = values.get('module_id') or ''
    if value.startswith('c'):
        return default_module(owned(Campaign, integer(value[1:])))
    if value:
        module = db.get_or_404(Module, integer(value))
        if module.campaign.owner_id != current_user.id:
            abort(403)
        return module
    campaign = campaign_for(values.get('campaign_id'))
    return default_module(campaign) if campaign else None


def module_choices() -> list[tuple[Campaign, list[Any]]]:
    """The article form's Module select: my campaigns, each with its modules."""
    return [(campaign, campaign.modules) for campaign in my_campaigns()]


def move_to_campaign(entry: ContentEntry, campaign: Campaign) -> None:
    """File an article (with its sub-articles and map contents) under another campaign, or None for unfiled.

    What parties were shown stays as it is."""
    campaign_id = campaign.id if campaign else None
    moved = [entry]
    if entry.pointcrawl:
        moved += [n.entry for n in entry.pointcrawl.nodes] + [e.entry for e in entry.pointcrawl.edges]
    if campaign_id != entry.campaign_id:
        # Imported descendants move with their parent, just like map contents.
        pending = list(moved)
        moved_by_id = {}
        while pending:
            item = pending.pop()
            if item.id in moved_by_id:
                continue
            moved_by_id[item.id] = item
            pending.extend(item.children)
            if item.pointcrawl:
                pending.extend(n.entry for n in item.pointcrawl.nodes)
                pending.extend(e.entry for e in item.pointcrawl.edges)
                pending.extend(n.nested_map.entry for n in item.pointcrawl.nodes if n.nested_map)
        moved = list(moved_by_id.values())
        if any(item.owner_id != current_user.id for item in moved):
            abort(403)
        if any(item.campaign_id != entry.campaign_id for item in moved):
            abort(409, 'Linked content belongs to another workspace. Unlink it before moving.')
        moved_ids = {item.id for item in moved}
        if entry.parent_id and entry.parent_id not in moved_ids:
            entry.parent = None
        for item in moved:
            if any(
                node.map.entry_id not in moved_ids and node.map.entry.campaign_id != campaign_id
                for node in item.map_nodes
            ):
                abort(400, 'Move this location together with its map.')
            if item.category == 'path' and any(edge.map.entry_id not in moved_ids for edge in item.map_edges):
                abort(400, 'Move this path together with its map.')
            if item.pointcrawl and any(
                n.map.entry_id not in moved_ids and n.map.entry.campaign_id != campaign_id
                for n in item.pointcrawl.entrances
            ):
                abort(400, 'Unlink entrances from other maps before moving this map.')
        for item in moved:
            item.campaign = campaign


def move_to_module(entry: ContentEntry, module: Module) -> None:
    """Move an article, its sub-articles and its map's contents to another module (of any of my campaigns)."""
    if module.campaign_id != entry.campaign_id:
        move_to_campaign(entry, module.campaign)
    moved, pending = {}, [entry]
    while pending:
        item = pending.pop()
        if item.id in moved or (item.campaign is not module.campaign and item is not entry):
            continue
        moved[item.id] = item
        pending.extend(item.children)
        if item.pointcrawl:
            pending.extend(n.entry for n in item.pointcrawl.nodes)
            pending.extend(e.entry for e in item.pointcrawl.edges)
            pending.extend(n.nested_map.entry for n in item.pointcrawl.nodes if n.nested_map)
    for item in moved.values():
        item.module = module


def preload_maps_showing(entries: list[ContentEntry]) -> None:
    """Load what maps_showing() reads for all these articles at once, instead of a few queries for each."""
    if entries:
        shown = selectinload(MapNode.map).selectinload(PointcrawlMap.entry)
        db.session.scalars(
            select(ContentEntry)
            .where(ContentEntry.id.in_([entry.id for entry in entries]))
            .options(
                selectinload(ContentEntry.map_nodes).options(shown),
                selectinload(ContentEntry.pointcrawl).selectinload(PointcrawlMap.entrances).options(shown),
            )
        ).all()


def maps_showing(entry: ContentEntry) -> list[ContentEntry]:
    """The maps this article is a point on (for a map: the maps whose points lead into it)."""
    nodes = list(entry.map_nodes) + (list(entry.pointcrawl.entrances) if entry.pointcrawl else [])
    maps = {
        node.map.entry_id: node.map.entry
        for node in nodes
        if node.map.entry_id != entry.id and node.map.entry.owner_id == entry.owner_id
    }
    return [maps[key] for key in sorted(maps)]


def revealed_version(
    entry: ContentEntry, form: MultiDict[str, Any] | None = None, mode: str | None = None
) -> tuple[str, str, str]:
    """(title, body, path_type): a party sees the original. There are no party versions."""
    return text_value(entry.title, 200, True), entry.body, entry.path_type


def reveal_status(entry: ContentEntry, row: PartyPresentation | None) -> str:
    """none (not revealed) or same (sees the original: a party's copy always mirrors it)."""
    return 'none' if row is None or not row.published else 'same'


def reveal_choices(entry: ContentEntry) -> list[dict[str, Any]]:
    """The Reveal popup's parties: what each sees now, its version (to edit), and map progress."""
    presentations = {p.party_id: p for p in entry.presentations}
    if entry.pointcrawl:  # Whom each point and path was shown to, read at once.
        for shown in (MapNode, MapEdge):
            db.session.scalars(
                select(shown)
                .where(shown.map_id == entry.pointcrawl.id)
                .options(selectinload(shown.entry).selectinload(ContentEntry.presentations))
            ).all()
    points = [node.entry for node in entry.pointcrawl.nodes] if entry.pointcrawl else []
    paths = [edge.entry for edge in entry.pointcrawl.edges] if entry.pointcrawl else []

    def revealed(items: list[ContentEntry], party_id: int) -> int:
        return sum(any(p.party_id == party_id and p.published for p in item.presentations) for item in items)

    choices = []
    for party in available_parties(entry):
        row = presentations.get(party.id)
        choices.append(
            {
                'id': party.id,
                'name': party.name,
                'status': reveal_status(entry, row),
                'version': row.version if row else 0,
                'title': row.title if row else '',
                'body': row.body if row else '',
                'path_type': row.path_type if row else entry.path_type,
                'points': revealed(points, party.id),
                'paths': revealed(paths, party.id),
                'own': entry.campaign_id is None or party.campaign_id == entry.campaign_id,
            }
        )
    return choices


def create_map_entry(
    campaign: Campaign, kind: str, title: str | None, body: str, draft: str | None, module: Module | None = None
) -> PointcrawlMap:
    """Create a private spatial article and its canvas in a module, optionally from a generated draft.

    The caller validates kind and commits. Reveal it to parties afterwards, like any article.
    """
    entry = ContentEntry(
        owner_id=current_user.id,
        campaign=campaign,
        module=module,
        category=kind if kind in ('realm', 'dungeon', 'forest') else 'topography',
        title=text_value(title, 200, True),
        body=content_value(body or ''),
    )
    pointcrawl = PointcrawlMap(entry=entry, kind=kind)
    if kind == 'hex':
        from app.lib.hexes import default_grid

        pointcrawl.hex_grid = default_grid()
    db.session.add(pointcrawl)
    db.session.flush()
    if draft:
        import json

        try:
            data = json.loads(draft)
        except (ValueError, TypeError):
            abort(400)
        if not isinstance(data, dict):
            abort(400)
        data['version'] = pointcrawl.version
        with db.session.no_autoflush:
            save_geometry(pointcrawl, data)
        save_article_children(entry, data.get('children', []))
        groups = {child.category: child for child in entry.children if child.category in ('pois', 'paths')}
        for node in pointcrawl.nodes:
            if 'pois' in groups:
                node.entry.parent = groups['pois']
        for edge in pointcrawl.edges:
            if 'paths' in groups:
                edge.entry.parent = groups['paths']
        if kind == 'realm':
            db.session.flush()
            ensure_article_tree_maps(entry)
            populate_realm_map(pointcrawl, beside=False)
    return pointcrawl
