"""Hex maps (#520): a grid of hexes painted with terrain, revealed hex by hex, with the party's place and travel log."""

import io
from html import unescape
import json
import zipfile

import pytest

from app.lib import hexes
from app.models import db, ContentEntry, MapPin, PointcrawlMap
from tests.helpers import login
from tests.unit.test_campaigns import setup, create_map, create_entry, reveal, map_entry_id  # noqa: F401 (fixture)


def save(client, map_id, **changes):
    graph = client.get(f'/maps/{map_id}/data').json
    graph.update(changes)
    return client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})


def hex_map(app, client, **grid):
    map_id, graph = create_map(client, title='Marsh Reach', nodes=0, kind='hex')
    if grid:
        assert save(client, map_id, hex_grid={**graph['hex_grid'], **grid}).status_code == 200
    reveal(client, map_entry_id(app, map_id))
    return map_id


def state(client, map_id):
    return client.get(f'/party/1/map/{map_id}/state').json


def travel(client, map_id, **data):
    return client.post(f'/party/1/map/{map_id}/travel', data=data)


def fog(client, map_id, operation):
    version = state(client, map_id)['fog_version']
    return client.post(
        f'/party/1/map/{map_id}/fog', data={'payload': json.dumps({'operation': operation, 'fog_version': version})}
    )


@pytest.mark.parametrize('orientation', ['flat', 'pointy'])
def test_every_hex_centre_is_inside_its_own_hex(orientation):
    grid = {**hexes.default_grid(), 'orientation': orientation}
    for col in range(grid['cols']):
        for row in range(grid['rows']):
            x, y = hexes.center(grid, col, row)
            assert hexes.hex_at(grid, x, y) == (col, row)
            assert hexes.hex_at(grid, x + 0.6 * grid['size'], y) == (col, row) or orientation == 'flat'
    assert hexes.distance(grid, (2, 2), (3, 2)) == 1 and hexes.distance(grid, (2, 2), (5, 2)) == 3
    assert hexes.hex_label('2,9') == '0310'


def test_a_point_keeps_its_place_in_its_hex_when_the_grid_changes():
    old = hexes.default_grid()
    x, y = hexes.center(old, 4, 3)
    new = {**old, 'size': 120, 'orientation': 'pointy'}
    moved = hexes.remap(old, new, x + 10, y)
    assert hexes.hex_at(new, *moved) == (4, 3)
    assert moved[0] == pytest.approx(hexes.center(new, 4, 3)[0] + 20)


def test_a_new_hex_map_has_a_grid_that_parties_see(setup):
    app, client = setup
    map_id = hex_map(app, client)
    graph = client.get(f'/maps/{map_id}/data').json
    assert graph['kind'] == 'hex' and graph['hex_grid'] == hexes.default_grid()
    assert 'map-bar-hex' in client.get(f'/maps/{map_id}/edit').text
    login(client, 2)
    assert client.get(f'/party/1/maps/{map_id}/data').json['hex_grid']['cols'] == 12
    page = client.get(f'/party/1/map/{map_id}/').text
    assert 'party-map-travel' in page and 'Reveal hexes' not in page  # The fog tools are the Warden's.


def test_the_hex_toolbar_fills_the_hexes_without_terrain(setup):
    """#652: once the grid grew, its new hexes had no terrain and could only be painted by hand. The Terrain toolbar
    fills them, on a saved map and on a new one, and the Warden's tools stay off the party's map."""
    app, client = setup
    map_id = hex_map(app, client)
    for page in (
        client.get(f'/maps/{map_id}/edit').text,
        client.get('/maps/new?campaign_id=1', follow_redirects=True).text,
    ):
        toolbar = page[page.index('class="map-bar map-bar-hex"') : page.index('class="hex-grid-settings"')]
        assert 'id="hex-fill"' in toolbar and '@click="fillEmptyHexes()"' in toolbar and '!emptyHexes' in toolbar
        assert 'Fill empty hexes' in toolbar
        assert 'Unable to fill the hexes.' in unescape(page)  # Its own message, not the editor's save error.
    login(client, 2)
    assert 'fillEmptyHexes' not in client.get(f'/party/1/map/{map_id}/').text


def test_the_warden_paints_and_names_hexes(setup):
    app, client = setup
    map_id, graph = create_map(client, nodes=0, kind='hex')
    grid = {
        **graph['hex_grid'],
        'cols': 5,
        'rows': 4,
        'cells': {'1,2': {'terrain': 'forest', 'name': '  Weeping   Fen '}, '9,9': {'terrain': 'water'}, '0,0': {}},
    }
    assert save(client, map_id, hex_grid=grid).status_code == 200
    saved = client.get(f'/maps/{map_id}/data').json['hex_grid']
    # Outside the grid and empty hexes are dropped; names are tidied.
    assert saved == {
        'orientation': 'flat',
        'size': 60,
        'cols': 5,
        'rows': 4,
        'cells': {'1,2': {'terrain': 'forest', 'name': 'Weeping Fen'}},
    }
    for bad in (
        {**grid, 'cells': {'1,1': {'terrain': 'lava'}}},
        {**grid, 'cols': 41},
        {**grid, 'size': 10},
        {**grid, 'orientation': 'round'},
        {**grid, 'cells': {'a,b': {'terrain': 'forest'}}},
    ):
        assert save(client, map_id, hex_grid=bad).status_code == 400
    graph = client.get(f'/maps/{map_id}/data').json
    login(client, 4)  # Not the Warden.
    assert (
        client.post(f'/maps/{map_id}/data', data={'graph': json.dumps({**graph, 'hex_grid': grid})}).status_code == 403
    )


def test_other_maps_ignore_a_hex_grid(setup):
    app, client = setup
    map_id, graph = create_map(client, nodes=0, kind='freeform')
    assert save(client, map_id, hex_grid=hexes.default_grid()).status_code == 200
    assert 'hex_grid' not in client.get(f'/maps/{map_id}/data').json


def test_a_hex_holds_any_article_of_the_campaign(setup):
    app, client = setup
    npc = create_entry(client, title='The Hermit', category='npc')
    map_id, graph = create_map(client, nodes=0, kind='hex')
    node = {'id': 'new-node-1', 'entry_id': npc, 'number': 1, 'x': 60, 'y': 52, 'title': 'The Hermit', 'body': ''}
    assert save(client, map_id, nodes=[node]).status_code == 200
    saved = client.get(f'/maps/{map_id}/data').json['nodes'][0]
    assert saved['entry_id'] == npc and saved['category'] == 'npc'
    assert f'"id": {npc}' in client.get(f'/maps/{map_id}/edit').text.replace('&#34;', '"')  # Offered in the hex panel.
    # Editing it from the map keeps its type.
    saved.update(title='The Old Hermit', content_changed=True)
    assert save(client, map_id, nodes=[saved]).status_code == 200
    with app.app_context():
        entry = db.session.get(ContentEntry, npc)
        assert (entry.title, entry.category) == ('The Old Hermit', 'npc')
    # Any kind of map pins an article now (#614).
    other, _ = create_map(client, nodes=0, kind='freeform')
    assert save(client, other, nodes=[node]).status_code == 200


def test_the_parties_pins_stay_in_their_hexes_when_the_hexes_change(setup):
    app, client = setup
    map_id = hex_map(app, client)
    old = hexes.default_grid()
    x, y = hexes.center(old, 3, 2)
    login(client, 2)
    assert client.post(f'/party/1/map/{map_id}/pins', data={'x': x, 'y': y, 'title': 'Camp'}).status_code == 200
    login(client, 1)
    assert save(client, map_id, hex_grid={**old, 'size': 90}).status_code == 200
    with app.app_context():
        pin = MapPin.query.one()
        assert (pin.x, pin.y) == pytest.approx(hexes.center({**old, 'size': 90}, 3, 2), abs=0.01)


def test_the_warden_reveals_and_covers_whole_hexes(setup):
    app, client = setup
    map_id = hex_map(app, client)
    assert fog(client, map_id, {'id': 'a', 'type': 'reveal_hex', 'hexes': ['1,1']}).status_code == 400  # Fog is off.
    assert fog(client, map_id, {'id': 'b', 'type': 'hide_all'}).status_code == 200
    assert fog(client, map_id, {'id': 'c', 'type': 'reveal_hex', 'hexes': ['1,1', '2,1']}).status_code == 200
    assert fog(client, map_id, {'id': 'd', 'type': 'cover_hex', 'hexes': ['2,1']}).status_code == 200
    for hexes_value in ([], ['1,1', '1,1'], ['x'], 'all'):
        assert fog(client, map_id, {'id': 'e', 'type': 'reveal_hex', 'hexes': hexes_value}).status_code == 400
    strokes = state(client, map_id)['fog']['strokes']
    assert [(s['type'], s['hexes']) for s in strokes] == [('reveal_hex', ['1,1', '2,1']), ('cover_hex', ['2,1'])]
    login(client, 2)
    assert fog(client, map_id, {'id': 'f', 'type': 'reveal_hex', 'hexes': ['3,3']}).status_code == 403


def test_the_party_travels_hex_by_hex(setup):
    app, client = setup
    map_id = hex_map(app, client)
    assert state(client, map_id)['travel'] == {'hex': None, 'log': []}
    login(client, 2)  # A member cannot place the party: the Warden does.
    assert travel(client, map_id, hex='1,1').status_code == 403
    login(client, 1)
    assert fog(client, map_id, {'id': 'cover', 'type': 'hide_all'}).status_code == 200
    assert travel(client, map_id, hex='5,5').status_code == 200  # The Warden places it anywhere.
    assert travel(client, map_id, hex='99,1').status_code == 400
    login(client, 2)
    assert travel(client, map_id, hex='8,8').status_code == 403  # A member moves one hex at a time.
    moved = travel(client, map_id, hex='5,6')
    assert moved.status_code == 200
    data = moved.json
    assert data['travel']['hex'] == '5,6'
    assert [(move['hex'], move['by']) for move in data['travel']['log']] == [('5,6', 'user2'), ('5,5', 'user1')]
    # Entering a hex under the fog uncovers it: the party explored it.
    assert [s['hexes'] for s in data['fog']['strokes'] if s['type'] == 'reveal_hex'] == [['5,5'], ['5,6']]
    assert travel(client, map_id, clear='1').status_code == 403  # Clearing the log is the Warden's.
    login(client, 1)
    assert travel(client, map_id, clear='1').json['travel'] == {'hex': '5,6', 'log': []}
    login(client, 4)  # Not in the party.
    assert travel(client, map_id, hex='5,7').status_code in (403, 404)


def test_undo_takes_back_the_wardens_stroke_not_the_partys_explored_hexes(setup):
    app, client = setup
    map_id = hex_map(app, client)
    assert fog(client, map_id, {'id': 'cover', 'type': 'hide_all'}).status_code == 200
    assert fog(client, map_id, {'id': 'warden-1', 'type': 'reveal_hex', 'hexes': ['0,0']}).status_code == 200
    assert travel(client, map_id, hex='5,5').status_code == 200  # Uncovers 5,5: the party is there.
    undone = fog(client, map_id, {'id': 'undo-1', 'type': 'undo'}).json['fog']['strokes']
    assert [(s['hexes'], s.get('travel', False)) for s in undone] == [(['5,5'], True)]
    # Nothing of the Warden's left: undo changes nothing.
    assert fog(client, map_id, {'id': 'undo-2', 'type': 'undo'}).json['fog']['strokes'] == undone


def test_a_dungeon_map_has_no_party_marker(setup):
    app, client = setup
    map_id, _ = create_map(client, nodes=0, kind='dungeon')
    reveal(client, map_entry_id(app, map_id))
    assert travel(client, map_id, hex='1,1').status_code == 400
    assert 'travel' not in state(client, map_id)
    page = client.get(f'/party/1/map/{map_id}/').text
    assert 'party-map-travel' not in page and 'Reveal hexes' not in page


def test_the_travel_log_keeps_its_latest_moves():
    grid = hexes.default_grid()
    travel_value, fog_value = None, {'enabled': False, 'base': 'covered', 'strokes': [], 'applied': []}
    for i in range(hexes.LOG_LIMIT + 5):
        travel_value, fog_value = hexes.travel_move(grid, travel_value, fog_value, f'{i % 2},0', warden=True, by='w')
    assert len(travel_value['log']) == hexes.LOG_LIMIT and fog_value['strokes'] == []


def test_a_hex_map_on_the_whiteboard_brings_its_hexes(setup):
    from app.lib.whiteboard import source_snapshot

    app, client = setup
    map_id, graph = create_map(client, nodes=0, kind='hex')
    assert (
        save(
            client, map_id, hex_grid={**graph['hex_grid'], 'cols': 3, 'rows': 2, 'cells': {'1,1': {'terrain': 'water'}}}
        ).status_code
        == 200
    )
    with app.app_context():
        drawing, _digest = source_snapshot(db.session.get(PointcrawlMap, map_id))
    shapes = [element for element in drawing['elements'] if element['type'] == 'line']
    assert len(shapes) == 6 and all(shape['locked'] for shape in shapes)
    # The painted hex comes first, in its terrain's colour, closed.
    assert shapes[0]['backgroundColor'] == hexes.TERRAIN_COLORS['water']
    assert shapes[0]['points'][0] == shapes[0]['points'][-1] == [0, 0] and len(shapes[0]['points']) == 7


def test_a_big_hex_map_fits_the_whiteboard():
    grid = {**hexes.default_grid(), 'cols': 40, 'rows': 40, 'cells': {'39,39': {'terrain': 'forest'}}}
    shapes = hexes.snapshot_shapes(grid, 1500)
    assert len(shapes) == 1500 and shapes[0]['id'] == 'hex-39-39'


def test_export_and_import_keep_the_hex_grid(setup):
    from app.lib.campaign_import import import_preview, preview_archive
    from tests.unit.test_campaigns import module_url

    app, client = setup
    npc = create_entry(client, title='Barrow wight', category='npc')
    map_id, graph = create_map(client, title='Hex export', nodes=0, kind='hex')
    grid = {**graph['hex_grid'], 'orientation': 'pointy', 'cells': {'2,3': {'terrain': 'hills', 'name': 'Barrows'}}}
    node = {'id': 'new-node-1', 'entry_id': npc, 'number': 1, 'x': 200, 'y': 300, 'title': 'Barrow wight', 'body': ''}
    assert save(client, map_id, hex_grid=grid, nodes=[node]).status_code == 200
    archive = client.get(module_url(app, suffix='export')).data
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        text = zipped.read('maps/hex-export.md').decode()
    assert 'map_type: hex' in text and '"hex_grid"' in text
    preview = preview_archive(archive)
    assert preview['errors'] == []
    with app.app_context():
        import_preview(preview, 2)
        db.session.commit()
        imported = PointcrawlMap.query.join(ContentEntry).filter(ContentEntry.owner_id == 2).one()
        assert imported.kind == 'hex' and imported.hex_grid['cells'] == grid['cells']
        assert imported.hex_grid['orientation'] == 'pointy'
        assert [node.entry.category for node in imported.nodes] == ['npc']  # The NPC is in its hex again.


# Hexcrawl travel (#604): the Travel action heads for a hex of a party's map, a watch at a time.


class Dice:
    """Rolls in order, for rng.randint(1, 6)."""

    def __init__(self, *rolls):
        self.rolls = list(rolls)

    def randint(self, low, high):
        return self.rolls.pop(0)


def placed(cells=None, at='0,0', goal='4,0', orientation='flat'):
    grid = {**hexes.default_grid(), 'orientation': orientation, 'cells': cells or {}}
    return (
        grid,
        {'hex': at, 'log': [], 'goal': goal},
        {'enabled': False, 'base': 'covered', 'strokes': [], 'applied': []},
    )


@pytest.mark.parametrize('orientation', ['flat', 'pointy'])
def test_a_route_is_a_line_of_neighbouring_hexes(orientation):
    grid = {**hexes.default_grid(), 'orientation': orientation}
    path = hexes.route(grid, (1, 1), (7, 5))
    assert path[-1] == (7, 5) and len(path) == hexes.distance(grid, (1, 1), (7, 5))
    for a, b in zip([(1, 1)] + path, path):
        assert hexes.distance(grid, a, b) == 1


@pytest.mark.parametrize('orientation', ['flat', 'pointy'])
def test_the_six_directions_are_the_six_neighbours(orientation):
    grid = {**hexes.default_grid(), 'orientation': orientation}
    around = [hexes.neighbour(grid, (4, 4), face) for face in range(1, 7)]
    assert len(set(around)) == 6 and all(hexes.distance(grid, (4, 4), place) == 1 for place in around)
    # Flat-top hexes: 1 is north, straight up a column.
    if orientation == 'flat':
        assert around[0] == (4, 3) and hexes.direction_name(grid, 1) == 'N'
    else:
        assert hexes.direction_name(grid, 3) == 'E' and around[2] == (5, 4)
    assert hexes.neighbour(grid, (0, 0), 6) is None  # Off the map.


def test_easy_terrain_crosses_two_hexes_a_watch_without_getting_lost():
    grid, travel, fog = placed({'1,0': {'terrain': 'plains'}, '2,0': {'terrain': 'plains'}})
    travel, fog, report = hexes.hex_travel(grid, travel, fog, rng=Dice())
    assert (report['difficulty'], report['roll'], report['entered']) == ('easy', None, ['1,0', '2,0'])
    assert travel['hex'] == '2,0' and travel['goal'] == '4,0'
    assert [move['hex'] for move in travel['log']] == ['2,0', '1,0']


def test_tough_terrain_crosses_one_hex_and_may_get_lost():
    grid, travel, fog = placed({'1,0': {'terrain': 'forest'}})
    travel, fog, report = hexes.hex_travel(grid, travel, fog, rng=Dice(3))
    assert (report['difficulty'], report['roll'], report['lost'], report['entered']) == ('tough', 3, False, ['1,0'])


def test_perilous_terrain_takes_two_watches_to_cross_a_hex():
    grid, travel, fog = placed({'1,0': {'terrain': 'mountains'}}, goal='1,0')
    travel, fog, report = hexes.hex_travel(grid, travel, fog, rng=Dice(6))
    assert report['partial'] and report['entered'] == [] and travel['hex'] == '0,0' and travel['progress'] == 2
    travel, fog, report = hexes.hex_travel(grid, travel, fog, rng=Dice(6))
    assert report['arrived'] and travel['hex'] == '1,0' and 'goal' not in travel and 'progress' not in travel


def test_a_lost_party_wanders_into_the_hex_the_die_says():
    grid, travel, fog = placed({'4,4': {'terrain': 'swamp'}, '5,4': {'terrain': 'swamp'}}, at='4,4', goal='8,4')
    fog['enabled'] = True
    travel, fog, report = hexes.hex_travel(grid, travel, fog, rng=Dice(3, 1))  # Lost on 1–3, then 1: north.
    assert report['lost'] and report['face'] == 1 and report['entered'] == ['4,3']
    assert travel['hex'] == '4,3' and travel['goal'] == '8,4'  # Still headed there.
    assert [s['hexes'] for s in fog['strokes']] == [['4,3']]  # It explored the hex it wandered into.


def test_the_warden_may_set_the_difficulty_for_a_watch():
    grid, travel, fog = placed({'1,0': {'terrain': 'mountains'}, '2,0': {'terrain': 'mountains'}})
    travel, fog, report = hexes.hex_travel(grid, travel, fog, difficulty='easy', rng=Dice())  # A road through them.
    assert report['entered'] == ['1,0', '2,0'] and report['roll'] is None


def test_travel_needs_a_place_and_a_destination():
    grid, travel, fog = placed(at=None)
    with pytest.raises(ValueError):
        hexes.hex_travel(grid, travel, fog, rng=Dice())
    grid, travel, fog = placed(goal=None)
    with pytest.raises(ValueError):
        hexes.hex_travel(grid, {'hex': '0,0', 'log': []}, fog, rng=Dice())


def test_moving_the_marker_keeps_the_destination_until_it_is_reached():
    grid, travel, fog = placed(goal='2,0')
    travel['progress'] = 2
    travel, fog = hexes.travel_move(grid, travel, fog, '1,0', warden=True, by='w')
    assert travel['goal'] == '2,0' and 'progress' not in travel
    travel, fog = hexes.travel_move(grid, travel, fog, '2,0', warden=True, by='w')
    assert 'goal' not in travel
    assert hexes.travel_clear({'hex': '1,0', 'log': [1], 'goal': '3,3'}) == {'hex': '1,0', 'log': [], 'goal': '3,3'}


def test_the_warden_marks_where_the_party_is_headed(setup):
    app, client = setup
    map_id = hex_map(app, client)
    assert travel(client, map_id, hex='2,2').status_code == 200
    assert travel(client, map_id, goal='5,2').json['travel']['goal'] == '5,2'
    assert travel(client, map_id, goal='99,2').status_code == 400
    login(client, 2)  # A member can't choose where the party goes.
    assert travel(client, map_id, goal='3,3').status_code == 403
    login(client, 1)
    assert 'goal' not in travel(client, map_id, goal='').json['travel']


def test_travel_on_the_party_page_heads_for_a_hex_of_the_map(setup):
    app, client = setup
    map_id = hex_map(app, client)
    with app.app_context():
        pointcrawl = db.session.get(PointcrawlMap, map_id)
        pointcrawl.hex_grid = {
            **pointcrawl.hex_grid,
            'cells': {'2,0': {'terrain': 'plains'}, '1,0': {'terrain': 'plains'}, '4,0': {'name': 'Twin Lakes'}},
        }
        from app.models import Character

        character = db.session.get(Character, 1)
        character.owner_username, character.url_name = 'user2', 'player-a'  # The party page links to the sheet.
        db.session.commit()
    page = client.get('/users/user1/parties/party1/').get_data(as_text=True)
    dialog = page[page.index('id="wilderness-travel-modal"') :]
    assert 'Place the party on this map first' in dialog[: dialog.index('</select>')]
    assert travel(client, map_id, hex='0,0').status_code == 200
    page = client.get('/users/user1/parties/party1/').get_data(as_text=True)
    dialog = page[page.index('id="wilderness-travel-modal"') :]
    assert f'<option value="{map_id}:4,0">Hex 0501 · Twin Lakes</option>' in dialog
    form = {'action': 'travel', 'participants': ['1'], 'version': '0', 'destination': f'{map_id}:4,0'}
    assert client.post('/party/1/wilderness', data=form).status_code == 302
    moved = state(client, map_id)['travel']
    assert (moved['hex'], moved['goal']) == ('2,0', '4,0')
    with app.app_context():
        from app.models import PartyRoll

        entry = PartyRoll.query.order_by(PartyRoll.id.desc()).first().result
    assert entry == (
        'Travel toward hex 0501 · Twin Lakes on Marsh Reach (Player A): Easy. No risk of getting lost. '
        'Entered 0201, 0301. Now: Afternoon watch.'
    )
    # The next Travel continues to the marked hex: the destination is the map alone.
    page = client.get('/users/user1/parties/party1/').get_data(as_text=True)
    assert f'<option value="{map_id}">Hex 0501 · Twin Lakes (marked on the map)</option>' in page
    with pytest.MonkeyPatch.context() as patch:
        import secrets  # 0401 is unpainted (Tough): 6 stays on course.

        patch.setattr(secrets.SystemRandom, 'randint', lambda self, low, high: 6)
        assert (
            client.post('/party/1/wilderness', data={**form, 'version': '1', 'destination': str(map_id)}).status_code
            == 302
        )
    assert state(client, map_id)['travel']['hex'] == '3,0'


def test_party_travel_refuses_another_partys_map(setup):
    app, client = setup
    map_id = hex_map(app, client)  # Revealed to party 1 only.
    form = {'action': 'travel', 'participants': ['2'], 'version': '0', 'destination': f'{map_id}:4,0'}
    assert client.post('/party/2/wilderness', data=form).status_code == 400
    login(client, 2)
    form = {**form, 'participants': ['1']}
    assert client.post('/party/1/wilderness', data=form).status_code == 403


def test_at_night_every_hex_is_one_step_harder_unless_the_warden_chooses():
    grid, travel, fog = placed({'1,0': {'terrain': 'plains'}, '2,0': {'terrain': 'plains'}})
    travel, fog, report = hexes.hex_travel(grid, travel, fog, night=True, rng=Dice(6))
    assert (report['difficulty'], report['entered'], report['night']) == ('tough', ['1,0'], True)
    grid, travel, fog = placed({'1,0': {'terrain': 'mountains'}})
    assert hexes.hex_travel(grid, travel, fog, night=True, rng=Dice(6))[2]['difficulty'] == 'perilous'
    grid, travel, fog = placed({'1,0': {'terrain': 'plains'}})
    report = hexes.hex_travel(grid, travel, fog, difficulty='easy', night=True, rng=Dice())[2]
    assert report['difficulty'] == 'easy' and not report['night']


def test_a_generated_hex_map_saves_its_zones_landmarks_points_and_articles(setup):
    """#608: a random hex map (hex_generator.js) is saved as drawn: painted and named hexes, its points of interest in
    them, and the realm's articles (people, factions, topography) under it. The World Map page offers one."""
    app, client = setup
    grid = {
        **hexes.default_grid(),
        'cells': {
            '0,0': {'terrain': 'mountains', 'name': 'Titan’s Table'},
            '1,0': {'terrain': 'water'},
            '2,0': {'terrain': 'plains'},
        },
    }
    heart_x, heart_y = hexes.center(grid, 2, 0)
    draft = {
        'hex_grid': grid,
        'edges': [],
        'nodes': [
            {
                'id': 'new-node-0',
                'number': 1,
                'title': 'Stronghold',
                'body': 'Heart · Settlement: Stronghold',
                'category': 'settlement',
                'is_heart': True,
                'x': heart_x,
                'y': heart_y,
            }
        ],
        'children': [
            {'category': 'people', 'title': 'People', 'body': 'Culture', 'children': [], 'draft_key': 'a'},
            {'category': 'pois', 'title': 'POIs', 'body': '', 'children': [], 'draft_key': 'b'},
        ],
    }
    response = client.post(
        '/maps/new', data={'campaign_id': 1, 'title': 'Generated Reach', 'kind': 'hex', 'draft': json.dumps(draft)}
    )
    assert response.status_code == 302
    with app.app_context():
        pointcrawl = PointcrawlMap.query.filter_by(kind='hex').one()
        assert pointcrawl.hex_grid['cells']['0,0'] == {'terrain': 'mountains', 'name': 'Titan’s Table'}
        assert pointcrawl.hex_grid['cells']['1,0'] == {'terrain': 'water'}
        [node] = pointcrawl.nodes
        assert (node.entry.title, node.entry.category, node.entry.is_heart) == ('Stronghold', 'settlement', True)
        assert hexes.hex_at(pointcrawl.hex_grid, node.x, node.y) == (2, 0)
        assert {child.title for child in pointcrawl.entry.children} == {'People', 'POIs'}
        assert node.entry.parent.title == 'POIs'
    response = client.post('/campaigns/1/world-map', data={'create': 'random-hex'})
    assert 'kind=hex' in response.location and 'random=1' in response.location and 'world=1' in response.location
    assert 'Randomly generate a hex map' in client.get('/campaigns/1/world-map').text
