"""Pointcrawl and realm maps: editing, party views, fog, travel and pins."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from typing import Any, TYPE_CHECKING, cast

from flask import (
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import _
from flask_login import current_user


from app.models import (
    db,
    Campaign,
    Module,
    MapPin,
    ContentEntry,
    PartyPresentation,
    PointcrawlMap,
)
from app.lib.campaigns import (
    revealed_maps,
    MAP_KINDS,
    check_version,
    pin_color,
    entry_audiences,
    integer,
    known_entries,
    map_projection,
    notify_parties,
    owned,
    party_access,
    render_content,
    save_geometry,
    text_value,
    content_value,
    save_article_children,
    POINT_TYPES,
    PIN_SIZES,
    campaign_maps,
    reveal_with_map,
    set_world_map,
    world_map,
)
from app.lib.content_types import PARTY_NOTE
from app.lib.campaigns import (
    attach_map,
    map_only,
    ensure_article_tree_maps,
    populate_realm_map,
)

from .common import (
    article,
    campaigns,
    chosen_module,
    create_map_entry,
    entry_redirect,
    maps_showing,
    module_choices,
    move_to_module,
    my_campaigns,
    reveal_choices,
)

if TYPE_CHECKING:
    from app.models.party import Party
    from werkzeug.wrappers import Response as WerkzeugResponse


@campaigns.route('/materials/<int:entry_id>/map', methods=['POST'])
def article_map(entry_id: int) -> ResponseReturnValue:
    """Make a point (or any article) a map of its own, from the map editor: its sub-articles become its points."""
    entry = article(entry_id)
    check_version(entry, request.form.get('version'))
    if entry.category in ('path', 'paths', PARTY_NOTE):
        abort(400, 'This article cannot be a map.')
    pointcrawl = attach_map(entry)
    entry.version += 1
    db.session.commit()
    return redirect(url_for('campaigns.map_edit', map_id=pointcrawl.id))


@campaigns.route('/maps/new', methods=['GET', 'POST'])
@campaigns.route('/materials/generate', methods=['GET', 'POST'])
def new_map() -> ResponseReturnValue:
    if request.method == 'GET' and request.path == '/maps/new':
        return redirect(url_for('campaigns.new_map', **cast(dict[str, Any], request.args.to_dict())))
    module = chosen_module(request.form if request.method == 'POST' else request.args)
    if request.method == 'POST':
        kind = request.form.get('kind')
        if kind not in MAP_KINDS:
            abort(400)
        if module is None:
            abort(400, 'Choose an adventure.')
        pointcrawl = create_map_entry(
            module.campaign, kind, request.form.get('title'), '', request.form.get('draft'), module=module
        )
        # A generated setting (#488), or Create World Map on a party's World Map page (#482).
        if request.form.get('world') == '1' and world_map(module.campaign) is None:
            set_world_map(module.campaign, pointcrawl)
        db.session.commit()
        return entry_redirect(pointcrawl.entry)
    if module is not None and module.id is None:
        db.session.rollback()
        module = None
    if module is None and not my_campaigns():
        flash(_('Create a campaign first: maps are made in its adventures.'), 'error')
        return redirect(url_for('campaigns.index'))
    kind = request.args.get('kind', 'freeform')
    if kind not in MAP_KINDS:
        abort(400)
    # Becomes the campaign's World Map when it has none (#482, #488): a generated setting, or Create World Map.
    becomes_world = request.args.get('world') == '1' and module is not None and world_map(module.campaign) is None
    return render_template(
        'campaigns/new_map.html',
        module=module,
        module_groups=module_choices(),
        kind=kind,
        campaign=module.campaign if module else None,
        becomes_world=becomes_world,
    )


@campaigns.route('/maps/<int:map_id>/edit', methods=['GET', 'POST'])
def map_edit(map_id: int) -> ResponseReturnValue:
    """A map's editor: its title, its drawing, its points and paths. A map has no text of its own.

    POST saves the title, the module and (when it changed) the drawing with its points and paths."""
    import json

    pointcrawl = owned(PointcrawlMap, map_id)
    entry = pointcrawl.entry
    if request.method == 'POST':
        check_version(entry, request.form.get('version'))
        if 'graph' in request.form:
            try:
                graph = json.loads(request.form['graph'])
            except (ValueError, TypeError):
                abort(400, 'Invalid map drawing.')
            if not isinstance(graph, dict):
                abort(400, 'Invalid map drawing.')
            with db.session.no_autoflush:
                save_geometry(pointcrawl, graph)
        entry.title = text_value(request.form.get('title', ''), 200, True)
        if request.form.get('module_id'):
            target = chosen_module(request.form)
            if target is not None and target is not entry.module:
                was = entry.campaign
                move_to_module(entry, target)
                if entry.campaign is not was:
                    pointcrawl.world_map = False  # The World Map of the campaign it left.
        if request.form.get('pin_size') in PIN_SIZES:
            pointcrawl.pin_size = request.form['pin_size']
        if 'world_map_field' in request.form and entry.campaign is not None:
            if request.form.get('world_map') == '1':
                set_world_map(entry.campaign, pointcrawl)
            elif pointcrawl.world_map:
                set_world_map(entry.campaign, None)
        reveal_flagged_pins(entry)
        entry.version += 1
        audiences = entry_audiences(entry)
        db.session.commit()
        notify_parties(audiences)
        return redirect(url_for('campaigns.map_edit', map_id=pointcrawl.id))
    # The players' pins of every party shown this map (#482), read only: the Warden sees them while editing.
    player_pins = [
        {
            'id': f'p{pin.id}',
            'x': pin.x,
            'y': pin.y,
            'title': f'{pin.party.name}: {pin.entry.title}',
            'party': pin.party.name,
            'note': pin.entry.title,
            'html': str(render_content(pin.entry.body)),
            'url': url_for('campaigns.party_map_view', party_id=pin.party_id, map_id=pointcrawl.id),
        }
        for pin in sorted(pointcrawl.pins, key=lambda pin: pin.id)
    ]
    # Fog is per party, on each party's own map (#514): the parties shown this map, to open there.
    fog_parties = sorted(
        (
            row.party
            for row in PartyPresentation.query.filter_by(entry_id=entry.id, published=True)
            if row.party.owner == current_user.id
        ),
        key=lambda party: party.name.casefold(),
    )
    # The campaign's articles to pin on the map (#614), or put in a hex (#520): places, encounters, people and notes.
    hex_articles = []
    if entry.campaign_id is not None:
        from app.lib.content_types import HEX_ARTICLE_TYPES

        types = (POINT_TYPES - {'map_note'}) | HEX_ARTICLE_TYPES
        hex_articles = [
            {'id': item.id, 'title': item.title, 'category': item.category}
            for item in ContentEntry.query.filter_by(owner_id=current_user.id, campaign_id=entry.campaign_id)
            .filter(ContentEntry.category.in_(types), ContentEntry.id != entry.id)
            .order_by(ContentEntry.title)
            .all()
        ]
    return render_template(
        'campaigns/map.html',
        entry=entry,
        pointcrawl=pointcrawl,
        campaign=entry.campaign,
        player_pins=player_pins,
        pin_sizes=PIN_SIZES,
        fog_parties=fog_parties,
        hex_articles=hex_articles,
        module=entry.module,
        party=None,
        graph=map_projection(pointcrawl),
        editing=True,
        embedded=True,
        module_groups=module_choices(),
        inside=maps_showing(entry),
        article_url=None if map_only(entry) else url_for('campaigns.edit_entry', entry_id=entry.id),
        reveal_parties=reveal_choices(entry),
        nested_maps=PointcrawlMap.query.join(ContentEntry)
        .filter(
            ContentEntry.owner_id == current_user.id,
            ContentEntry.campaign_id == entry.campaign_id,
            PointcrawlMap.id != pointcrawl.id,
        )
        .all(),
        locations=ContentEntry.query.filter_by(owner_id=current_user.id, campaign_id=entry.campaign_id)
        .filter(ContentEntry.category.in_(POINT_TYPES))
        .all(),
    )


@campaigns.route('/maps/<int:map_id>/geography', methods=['POST'])
def realm_geography(map_id: int) -> ResponseReturnValue:
    import json

    pointcrawl = owned(PointcrawlMap, map_id)
    if pointcrawl.kind != 'realm':
        abort(400)
    check_version(pointcrawl, request.form.get('version'))
    check_version(pointcrawl.entry, request.form.get('article_version'))
    try:
        children = json.loads(request.form.get('children', '[]'))
    except (ValueError, TypeError):
        abort(400)
    existing = {child.category for child in pointcrawl.entry.children}
    if not isinstance(children, list):
        abort(400)
    for child in children:
        if not isinstance(child, dict) or child.get('category') not in ('topography', 'pois', 'paths'):
            abort(400, 'Choose setting geography.')
        if child['category'] in existing:
            abort(409, 'This section already exists. Reload to use its saved articles.')
        existing.add(child['category'])
    save_article_children(pointcrawl.entry, children)
    db.session.flush()
    ensure_article_tree_maps(pointcrawl.entry)
    changed = populate_realm_map(pointcrawl)
    if changed or children:
        pointcrawl.version += 1
    db.session.commit()
    return jsonify(map_projection(pointcrawl))


@campaigns.route('/maps/<int:map_id>/data', methods=['GET', 'POST'])
def map_data(map_id: int) -> ResponseReturnValue:
    pointcrawl = owned(PointcrawlMap, map_id)
    if request.method == 'POST':
        import json

        try:
            data = json.loads(request.form.get('graph', ''))
        except (ValueError, TypeError):
            abort(400)
        if not isinstance(data, dict):
            abort(400)
        # Delay autoflush until every graph object has complete required fields.
        with db.session.no_autoflush:
            save_geometry(pointcrawl, data)
        reveal_flagged_pins(pointcrawl.entry)
        audiences = entry_audiences(pointcrawl.entry)
        db.session.commit()
        notify_parties(audiences)
    return jsonify(map_projection(pointcrawl))


def reveal_flagged_pins(entry: ContentEntry) -> None:
    """Pins marked Reveal with the map reach the parties already shown it (#482). The caller commits."""
    db.session.flush()
    for row in list(entry.presentations):
        if row.published:
            reveal_with_map(entry, row.party)


@campaigns.route('/party/<int:party_id>/maps/<int:map_id>/')
def party_map(party_id: int, map_id: int) -> ResponseReturnValue:
    party = party_access(party_id)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    map_projection(pointcrawl, party.id)  # Authorize the legacy URL before redirecting.
    return redirect(url_for('campaigns.party_entry', party_id=party.id, entry_id=pointcrawl.entry_id))


# ----- Party map: a revealed map with the party's fog and pins -----


def map_presentation(party: Party, pointcrawl: PointcrawlMap) -> PartyPresentation:
    """This party's copy of the map article: holds its fog. 404 when the map was not revealed to it."""
    row = PartyPresentation.query.filter_by(entry_id=pointcrawl.entry_id, party_id=party.id, published=True).first()
    if row is None:
        abort(404)
    return row


def map_state(party: Party, pointcrawl: PointcrawlMap, row: PartyPresentation) -> dict[str, Any]:
    """Fog and pins of a party map, for its page and its refreshes."""
    from app.lib.whiteboard import empty_fog

    pins = MapPin.query.filter_by(map_id=pointcrawl.id, party_id=party.id).order_by(MapPin.id).all()
    from app.lib import journeys

    extra = (
        {'travel': row.travel or {'hex': None, 'log': []}}
        if pointcrawl.kind == 'hex'
        else {'travel': row.travel or journeys.empty()}
        if pointcrawl.kind in journeys.KINDS
        else {}
    )
    return {
        **extra,
        'fog': row.fog or empty_fog(),
        'fog_version': row.fog_version,
        'pins': [
            {
                'id': pin.id,
                'x': pin.x,
                'y': pin.y,
                'title': pin.entry.title,
                'note_id': pin.entry_id,
                'color': pin_color(pin.color),
                'movable': can_move_pin(party, pin),  # Its maker or the Warden drags it (#482).
                'html': str(render_content(pin.entry.body)),
                'edit_url': url_for('campaigns.edit_party_note', party_id=party.id, entry_id=pin.entry_id),
            }
            for pin in pins
        ],
    }


@campaigns.route('/party/<int:party_id>/map/')
def party_maps(party_id: int) -> ResponseReturnValue:
    """The party page's World Map button (#482): its campaign's World Map once revealed to it.

    Otherwise the maps it was shown; the Warden also gets to create, choose or reveal the World Map here."""
    party = party_access(party_id)
    warden = party.owner == current_user.id
    maps = revealed_maps(party.id)
    world = world_map(party.campaign)
    if world is not None and any(pointcrawl.id == world.id for pointcrawl, _ in maps):
        return redirect(url_for('campaigns.party_map_view', party_id=party.id, map_id=world.id))
    # Maps entered from a point of another revealed map open from that map: the button opens the region.
    shown = {pointcrawl.id for pointcrawl, _ in maps}
    top = [item for item in maps if not any(node.map_id in shown for node in item[0].entrances)] or maps
    if len(top) == 1:
        return redirect(url_for('campaigns.party_map_view', party_id=party.id, map_id=top[0][0].id))
    hidden = PartyPresentation.query.filter_by(entry_id=world.entry_id, party_id=party.id).first() if world else None
    return render_template(
        'campaigns/party_maps.html',
        party=party,
        maps=maps,
        warden=warden,
        world=world,
        world_version=hidden.version if hidden else 0,
        choices=campaign_maps(party.campaign) if warden else [],
        modules=party.campaign.modules if warden and party.campaign else [],
    )


@campaigns.route('/party/<int:party_id>/world-map', methods=['POST'])
def party_world_map(party_id: int) -> ResponseReturnValue:
    """The Warden makes one of the campaign's maps its World Map (#482), or starts a new one (create=draw|realm)."""
    party = party_access(party_id, editing=True)
    campaign = party.campaign
    if campaign is None:
        abort(400, 'Add the party to a campaign first.')
    return choose_world_map(campaign, url_for('campaigns.party_maps', party_id=party.id))


def choose_world_map(campaign: Campaign, back_url: str) -> WerkzeugResponse:
    """Start a new World Map (create=draw|hex|random-hex|realm) or make one of the campaign's maps its World Map
    (#482, #608, #609)."""
    create = request.form.get('create')
    if create in ('draw', 'hex', 'random-hex', 'realm'):
        # A new map in a module of the campaign (its first; a new one when it has none); saving it makes it the World Map.
        from app.lib.modules import default_module

        module = (
            db.session.get(Module, integer(request.form.get('module_id'))) if request.form.get('module_id') else None
        )
        if module is None or module.campaign_id != campaign.id:
            module = default_module(campaign)
        db.session.commit()
        choices: dict[str, dict[str, Any]] = {
            'realm': {'kind': 'realm', 'random': 1},
            'hex': {'kind': 'hex'},
            'random-hex': {'kind': 'hex', 'random': 1},
        }
        args = choices.get(create, {'kind': 'freeform'})
        return redirect(url_for('campaigns.new_map', module_id=module.id, world=1, **args))
    pointcrawl = db.get_or_404(PointcrawlMap, integer(request.form.get('map_id')))
    if pointcrawl.entry.campaign_id != campaign.id:
        abort(404)
    set_world_map(campaign, pointcrawl)
    db.session.commit()
    flash(_('%(map)s is the World Map of %(campaign)s.', map=pointcrawl.entry.title, campaign=campaign.name), 'success')
    return redirect(back_url)


@campaigns.route('/campaigns/<int:campaign_id>/world-map', methods=['GET', 'POST'])
def campaign_world_map(campaign_id: int) -> ResponseReturnValue:
    """The campaign's World Map button (#609): its World Map, or how to get one when it has none yet."""
    campaign = owned(Campaign, campaign_id)
    if request.method == 'POST':
        return choose_world_map(campaign, url_for('campaigns.campaign_world_map', campaign_id=campaign.id))
    world = world_map(campaign)
    if world is not None:
        return redirect(url_for('campaigns.wiki', campaign_id=campaign.id, entry_id=world.entry_id))
    return render_template('campaigns/world_map.html', campaign=campaign, choices=campaign_maps(campaign))


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/')
def party_map_view(party_id: int, map_id: int) -> ResponseReturnValue:
    """A revealed map for the party: what it was shown, under its fog, with its pins.
    Members add pins; the Warden also uncovers the fog."""
    from flask_wtf.csrf import generate_csrf
    from app.lib.campaign_wiki import party_context

    party = party_access(party_id)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    row = map_presentation(party, pointcrawl)
    warden = party.owner == current_user.id
    # Inside the party wiki (#476): its sidebar lists the maps and articles, this map marked.
    known = known_entries(party.id)
    context = party_context(party, owner_view=warden, owner_id=current_user.id, known=known)
    context.update(breadcrumbs=[], current_map_id=pointcrawl.id)
    return render_template(
        'campaigns/party_map.html',
        pointcrawl=pointcrawl,
        row=row,
        csrf=generate_csrf(),
        graph=map_projection(pointcrawl, party.id, known),
        state=map_state(party, pointcrawl, row),
        warden=warden,
        map_only=map_only(pointcrawl.entry),
        points_travel=pointcrawl.kind in ('realm', 'forest', 'freeform', 'image'),
        **context,
    )


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/state')
def party_map_state(party_id: int, map_id: int) -> ResponseReturnValue:
    party = party_access(party_id)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    return jsonify(map_state(party, pointcrawl, map_presentation(party, pointcrawl)))


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/fog', methods=['POST'])
def party_map_fog(party_id: int, map_id: int) -> ResponseReturnValue:
    """The Warden uncovers (or covers) part of the map for this party: one whiteboard fog operation."""
    import json as json_module
    from app.lib.whiteboard import empty_fog, fog_operation

    party = party_access(party_id, editing=True)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    row = map_presentation(party, pointcrawl)
    try:
        data = json_module.loads(request.form.get('payload', ''))
    except ValueError:
        abort(400)
    operation = data.get('operation') if isinstance(data, dict) else None
    fog = row.fog or empty_fog()
    if isinstance(operation, dict) and operation.get('id') in fog['applied']:  # A retry: already applied.
        return jsonify(fog=fog, fog_version=row.fog_version)
    if data.get('fog_version') != row.fog_version:
        return jsonify(error='changed', fog=fog, fog_version=row.fog_version), 409
    row.fog, _changed = fog_operation(fog, operation)
    row.fog_version += 1
    db.session.commit()
    notify_parties([party.id])
    return jsonify(fog=row.fog, fog_version=row.fog_version)


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/travel', methods=['POST'])
def party_map_travel(party_id: int, map_id: int) -> ResponseReturnValue:
    """The party moves on a hex map (#520): the Warden to any hex, a member one hex at a time.

    The hex it enters is uncovered when the party's fog is on: it explored it. The Warden can also clear the log, and
    mark or clear where the party is headed (#604). On a pointcrawl, drawn or image map the party is at one of its
    points (#604): the Warden or a member moves it there (#611), and the Warden marks where it is headed; Travel on
    the party page goes there."""
    from app.lib import journeys
    from app.lib.hexes import default_grid, set_goal, travel_clear, travel_move
    from app.lib.whiteboard import empty_fog

    party = party_access(party_id)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    row = map_presentation(party, pointcrawl)
    if pointcrawl.kind != 'hex' and pointcrawl.kind not in journeys.KINDS:
        abort(400, 'Only a hex map has a party marker.')
    warden = party.owner == current_user.id
    if pointcrawl.kind != 'hex':
        if not warden and ('node' not in request.form or 'goal' in request.form or request.form.get('clear')):
            abort(403)  # Players move the party (#611); the Warden also heads it somewhere and clears the log.
        if request.form.get('clear') == '1':
            row.travel = {**journeys.empty(), **(row.travel or {}), 'log': []}
        else:
            points = {node['id'] for node in map_projection(pointcrawl, party.id)['nodes']}
            key = 'goal' if 'goal' in request.form else 'node'
            value = request.form.get(key, '')
            if not (value == '' and key == 'goal') and (not value.isdigit() or int(value) not in points):
                abort(400, 'Choose a point of the map.')
            row.travel = (
                journeys.set_goal(row.travel, int(value) if value else None)
                if key == 'goal'
                else journeys.place(row.travel, int(value), by=current_user.username)
            )
    elif request.form.get('clear') == '1':
        if not warden:
            abort(403)
        row.travel = travel_clear(row.travel)
    elif 'goal' in request.form:  # Where the party is headed (#604): the party page's Travel goes there.
        if not warden:
            abort(403)
        row.travel = set_goal(pointcrawl.hex_grid or default_grid(), row.travel, request.form.get('goal'))
    else:
        fog = row.fog or empty_fog()
        row.travel, row.fog = travel_move(
            pointcrawl.hex_grid or default_grid(),
            row.travel,
            fog,
            request.form.get('hex'),
            warden=warden,
            by=current_user.username,
        )
        if row.fog is not fog:
            row.fog_version += 1
    db.session.commit()
    notify_parties([party.id])
    return jsonify(map_state(party, pointcrawl, row))


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/pins', methods=['POST'])
def add_map_pin(party_id: int, map_id: int) -> ResponseReturnValue:
    """Any member places a pin: a party note (title and text) at a point of the map, in a colour (#533)."""
    from app.lib.campaigns import coordinate

    party = party_access(party_id)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    map_presentation(party, pointcrawl)
    if MapPin.query.filter_by(map_id=pointcrawl.id, party_id=party.id).count() >= 500:
        abort(400, 'This map has too many pins.')
    title = text_value(request.form.get('title'), 200, True)
    body = content_value(request.form.get('body', ''))
    note = ContentEntry(owner_id=party.owner, category=PARTY_NOTE, title=title, body=body)
    note.presentations.append(PartyPresentation(party=party, title=title, body=body))
    db.session.add(note)
    db.session.add(
        MapPin(
            map_id=pointcrawl.id,
            party_id=party.id,
            entry=note,
            created_by=current_user.id,
            x=coordinate(request.form.get('x')),
            y=coordinate(request.form.get('y')),
            color=pin_color(request.form.get('color')),
        )
    )
    db.session.commit()
    notify_parties([party.id])
    return jsonify(map_state(party, pointcrawl, map_presentation(party, pointcrawl)))


def can_move_pin(party: Party, pin: MapPin) -> bool:
    return current_user.is_authenticated and current_user.id in (pin.created_by, party.owner)


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/pins/<int:pin_id>/move', methods=['POST'])
def move_map_pin(party_id: int, map_id: int, pin_id: int) -> ResponseReturnValue:
    """Move a pin (#482): the member who placed it, or the Warden."""
    from app.lib.campaigns import coordinate

    party = party_access(party_id)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    row = map_presentation(party, pointcrawl)
    pin = db.get_or_404(MapPin, pin_id)
    if pin.map_id != pointcrawl.id or pin.party_id != party.id:
        abort(404)
    if not can_move_pin(party, pin):
        abort(403)
    pin.x, pin.y = coordinate(request.form.get('x')), coordinate(request.form.get('y'))
    db.session.commit()
    notify_parties([party.id])
    return jsonify(map_state(party, pointcrawl, row))


@campaigns.route('/party/<int:party_id>/map/<int:map_id>/pins/<int:pin_id>/delete', methods=['POST'])
def delete_map_pin(party_id: int, map_id: int, pin_id: int) -> ResponseReturnValue:
    """Only the Warden removes pins (with their notes), as with every party note."""
    party = party_access(party_id, editing=True)
    pointcrawl = db.get_or_404(PointcrawlMap, map_id)
    pin = db.get_or_404(MapPin, pin_id)
    if pin.map_id != pointcrawl.id or pin.party_id != party.id:
        abort(404)
    db.session.delete(pin.entry)
    db.session.commit()
    notify_parties([party.id])
    return jsonify(map_state(party, pointcrawl, map_presentation(party, pointcrawl)))


@campaigns.route('/party/<int:party_id>/maps/<int:map_id>/data')
def party_map_data(party_id: int, map_id: int) -> ResponseReturnValue:
    party_access(party_id)
    return jsonify(map_projection(db.get_or_404(PointcrawlMap, map_id), party_id))


@campaigns.route('/articles/tables')
@campaigns.route('/maps/tables')
def map_tables() -> ResponseReturnValue:
    from app.lib.generator_tables import generator_tables

    return jsonify(generator_tables(maps_only=request.path == '/maps/tables'))
