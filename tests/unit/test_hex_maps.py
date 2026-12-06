"""Hex maps (#520): a grid of hexes painted with terrain, revealed hex by hex, with the party's place and travel log."""
import io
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
    return client.post(f'/party/1/map/{map_id}/fog',
                       data={'payload': json.dumps({'operation': operation, 'fog_version': version})})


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


def test_the_warden_paints_and_names_hexes(setup):
    app, client = setup
    map_id, graph = create_map(client, nodes=0, kind='hex')
    grid = {**graph['hex_grid'], 'cols': 5, 'rows': 4,
            'cells': {'1,2': {'terrain': 'forest', 'name': '  Weeping   Fen '}, '9,9': {'terrain': 'water'}, '0,0': {}}}
    assert save(client, map_id, hex_grid=grid).status_code == 200
    saved = client.get(f'/maps/{map_id}/data').json['hex_grid']
    # Outside the grid and empty hexes are dropped; names are tidied.
    assert saved == {'orientation': 'flat', 'size': 60, 'cols': 5, 'rows': 4, 'cells': {'1,2': {'terrain': 'forest', 'name': 'Weeping Fen'}}}
    for bad in ({**grid, 'cells': {'1,1': {'terrain': 'lava'}}}, {**grid, 'cols': 41}, {**grid, 'size': 10},
                {**grid, 'orientation': 'round'}, {**grid, 'cells': {'a,b': {'terrain': 'forest'}}}):
        assert save(client, map_id, hex_grid=bad).status_code == 400
    graph = client.get(f'/maps/{map_id}/data').json
    login(client, 4)  # Not the Warden.
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps({**graph, 'hex_grid': grid})}).status_code == 403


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
    # Another kind of map still takes map points only.
    other, _ = create_map(client, nodes=0, kind='freeform')
    assert save(client, other, nodes=[node]).status_code == 400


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


def test_only_a_hex_map_has_a_party_marker(setup):
    app, client = setup
    map_id, _ = create_map(client, nodes=0, kind='freeform')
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
    assert save(client, map_id, hex_grid={**graph['hex_grid'], 'cols': 3, 'rows': 2,
                                          'cells': {'1,1': {'terrain': 'water'}}}).status_code == 200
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
