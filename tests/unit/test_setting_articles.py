"""Typed draft persistence, authorization and lifecycle integration."""

import json
import re
import pytest
from app.models import db, ContentEntry, Campaign, PointcrawlMap
from tests.unit.test_campaigns import map_page, setup, create_entry, create_map, login, reveal, graph_from_article


def draft():
    return [
        {
            'category': 'people',
            'title': 'People',
            'children': [
                {'category': 'culture', 'title': 'Culture', 'body': 'Private culture'},
                {'category': 'resources', 'title': 'Resources'},
                {'category': 'npc', 'title': 'Agent'},
            ],
        },
        {'category': 'settlement', 'title': 'Heart village', 'is_heart': True},
        {
            'category': 'paths',
            'title': 'Paths',
            'children': [{'category': 'path', 'title': 'Trail', 'path_type': 'hidden'}],
        },
    ]


def test_generated_description_links_bind_exact_children_and_remain_private(setup):
    from app.lib.article_references import private_reference_urls

    app, client = setup
    children = [
        {
            'category': 'people',
            'title': 'People',
            'draft_key': 'root/0',
            'body': '### [Twin](kw-generated/root/0/0)\n\nPrivate culture',
            'children': [{'category': 'culture', 'title': 'Twin', 'draft_key': 'root/0/0', 'body': 'Private culture'}],
        },
        {'category': 'culture', 'title': 'Twin', 'draft_key': 'root/1', 'body': 'Other culture'},
    ]
    body = '## [People](kw-generated/root/0)\n\nPrivate culture\n\n## [Twin](kw-generated/root/1)'
    root_id = create_entry(client, category='realm', body=body, children=json.dumps(children))
    with app.app_context():
        root = db.session.get(ContentEntry, root_id)
        people = next(child for child in root.children if child.category == 'people')
        twin = next(child for child in root.children if child.category == 'culture')
        nested = people.children[0]
        for entry, targets in [(root, [people, twin]), (people, [nested])]:
            assert 'kw-generated/' not in entry.body
            assert set(private_reference_urls(entry).values()) == {f'/materials/{target.id}/edit' for target in targets}
        twin.title = 'Renamed'
        db.session.commit()
        assert f'/materials/{twin.id}/edit' in private_reference_urls(root).values()
        saved_body, target_id = root.body, twin.id
    assert reveal(client, root_id, body=saved_body).status_code == 302
    login(client, 2)
    html = client.get(f'/party/1/materials/{root_id}').get_data(as_text=True)
    assert 'Private culture' in html
    assert f'href="/party/1/materials/{target_id}"' not in html
    assert f'href="/materials/{target_id}/edit"' not in html
    login(client, 1)
    assert reveal(client, target_id).status_code == 302
    login(client, 2)
    html = client.get(f'/party/1/materials/{root_id}').get_data(as_text=True)
    assert f'href="/party/1/materials/{target_id}"' in html
    assert f'href="/materials/{target_id}/edit"' not in html


def test_duplicate_generated_targets_roll_back(setup):
    app, client = setup
    children = [{'category': 'culture', 'title': 'Twin', 'draft_key': 'same'}] * 2
    response = client.post(
        '/materials/new',
        data={'category': 'realm', 'title': 'Root', 'campaign_id': 1, 'children': json.dumps(children)},
    )
    assert response.status_code == 400
    with app.app_context():
        assert ContentEntry.query.count() == 0


def test_generated_map_keeps_its_sections_and_no_description(setup):
    from app.lib.article_references import private_reference_urls

    app, client = setup
    children = [{'category': 'people', 'title': 'People', 'body': 'Culture summary', 'draft_key': 'root/0'}]
    response = client.post(
        '/maps/new',
        data={
            'campaign_id': 1,
            'kind': 'realm',
            'title': 'Map',
            'body': 'Original Tools text\n\n[People](kw-generated/root/0)',
            'draft': json.dumps({'nodes': [], 'edges': [], 'children': children}),
        },
    )
    assert response.status_code == 302
    with app.app_context():
        root = PointcrawlMap.query.filter_by(kind='realm').one().entry
        assert root.body == ''  # A map has no text of its own; its sections are articles.
        assert [child.title for child in root.children] == ['People']


def test_tree_roundtrip_scope_publication_and_move(setup):
    app, client = setup
    root_id = create_entry(client, category='realm', children=json.dumps(draft()))
    with app.app_context():
        root = db.session.get(ContentEntry, root_id)
        assert root.version == 1
        assert {row.category for row in root.children} == {'people', 'settlement', 'paths'}
        rows = ContentEntry.query.all()
        assert len(rows) == 8
        assert all(row.owner_id == 1 and row.campaign_id == 1 for row in rows)
        assert next(row for row in rows if row.category == 'settlement').is_heart
        db.session.add(Campaign(id=2, owner_id=1, name='Destination'))
        db.session.commit()
    assert reveal(client, root_id).status_code == 302
    login(client, 2)
    assert 'Private culture' not in client.get('/party/1/materials/data').get_data(as_text=True)
    login(client, 1)
    assert (
        client.post(
            f'/materials/{root_id}/edit', data={'version': 1, 'category': 'realm', 'title': 'Moved', 'campaign_id': 2}
        ).status_code
        == 302
    )
    with app.app_context():
        assert {row.campaign_id for row in ContentEntry.query.all()} == {2}
    assert client.post(f'/materials/{root_id}/delete', data={'version': 2}).status_code == 302
    with app.app_context():
        assert ContentEntry.query.count() == 0


@pytest.mark.parametrize(
    'children',
    [
        [{'category': 'location', 'title': 'Old type'}],
        [{'category': 'npc', 'title': 'Wrong Heart', 'is_heart': True}],
        [{'category': 'path', 'title': 'Wrong path', 'path_type': 'secret'}],
        [{'category': 'people', 'title': 'Parent', 'children': {}}],
        [{'category': 'npc', 'title': 'x'}] * 1001,
    ],
)
def test_invalid_tree_rolls_back_everything(setup, children):
    app, client = setup
    response = client.post(
        '/materials/new',
        data={'category': 'realm', 'title': 'Root', 'campaign_id': 1, 'children': json.dumps(children)},
    )
    assert response.status_code == 400
    with app.app_context():
        assert ContentEntry.query.count() == 0


def test_parent_owner_workspace_and_cycles(setup):
    app, client = setup
    root = create_entry(client, category='realm')
    child = create_entry(client, category='people', parent_id=root)
    assert (
        client.post(
            f'/materials/{root}/edit',
            data={'version': 1, 'category': 'realm', 'title': 'Cycle', 'campaign_id': 1, 'parent_id': child},
        ).status_code
        == 400
    )
    with app.app_context():
        db.session.add_all([Campaign(id=8, owner_id=1, name='Other'), Campaign(id=9, owner_id=4, name='Theirs')])
        db.session.commit()
    assert (
        client.post(
            '/materials/new', data={'category': 'npc', 'title': 'Wrong workspace', 'campaign_id': 8, 'parent_id': root}
        ).status_code
        == 400
    )
    login(client, 4)
    assert (
        client.post(
            '/materials/new', data={'category': 'npc', 'title': 'Wrong owner', 'campaign_id': 9, 'parent_id': root}
        ).status_code
        == 403
    )


def test_new_dungeon_in_realm_pois_is_placed_with_its_existing_contents(setup):
    app, client = setup
    realm = create_entry(client, category='realm', title='Realm')
    pois = create_entry(client, category='pois', parent_id=realm)
    first = create_entry(client, category='settlement', parent_id=pois)
    before = graph_from_article(client, f'/materials/{realm}/edit')
    assert [node['entry_id'] for node in before['nodes']] == [first]
    dungeon = create_entry(
        client,
        category='dungeon',
        title='Dungeon',
        parent_id=pois,
        children=json.dumps([{'category': 'room', 'title': 'Already rolled room', 'body': 'Treasure'}]),
    )
    after = graph_from_article(client, f'/materials/{realm}/edit')
    assert after['version'] > before['version']
    assert after['nodes'][0] == before['nodes'][0]
    node = next(node for node in after['nodes'] if node['entry_id'] == dungeon)
    # The dungeon is text with its rooms until the Warden makes it a map.
    assert not node['nested_map_id'] and node['has_contents']
    with app.app_context():
        assert db.session.get(ContentEntry, dungeon).pointcrawl is None
    assert client.post(f'/materials/{dungeon}/map', data={'version': 1}).status_code == 302
    after = graph_from_article(client, f'/materials/{realm}/edit')
    node = next(node for node in after['nodes'] if node['entry_id'] == dungeon)
    assert node['nested_map_id']
    with app.app_context():
        entry = db.session.get(ContentEntry, dungeon)
        assert node['nested_map_id'] == entry.pointcrawl.id
        assert entry.children[0].title == 'Already rolled room'
        assert len(entry.pointcrawl.nodes) == 1
    assert client.post(f'/maps/{before["id"]}/data', data={'graph': json.dumps(before)}).status_code == 409
    assert (
        client.post(
            f'/materials/{dungeon}/edit',
            data={'category': 'dungeon', 'title': 'Renamed', 'campaign_id': 1, 'parent_id': pois, 'version': 2},
        ).status_code
        == 302
    )
    again = graph_from_article(client, f'/materials/{realm}/edit')
    assert len(again['nodes']) == 2 and again['version'] == after['version']


def test_reparenting_existing_dungeon_places_it_once_and_picker_reports_contents(setup):
    app, client = setup
    realm = create_entry(client, category='realm')
    pois = create_entry(client, category='pois', parent_id=realm)
    dungeon = create_entry(
        client, category='dungeon', title='Dungeon', children=json.dumps([{'category': 'room', 'title': 'Room'}])
    )
    assert client.post(f'/materials/{dungeon}/map', data={'version': 1}).status_code == 302  # Made a map on purpose.
    with app.app_context():
        nested_id = db.session.get(ContentEntry, dungeon).pointcrawl.id
    assert (
        client.post(
            f'/materials/{dungeon}/edit',
            data={'category': 'dungeon', 'title': 'Dungeon', 'campaign_id': 1, 'parent_id': pois, 'version': 2},
        ).status_code
        == 302
    )
    graph = graph_from_article(client, f'/materials/{realm}/edit')
    assert len(graph['nodes']) == 1
    assert graph['nodes'][0]['entry_id'] == dungeon
    assert graph['nodes'][0]['nested_map_id'] == nested_id


@pytest.mark.parametrize(
    'category,parent_category,allowed',
    [
        ('dungeon', 'pois', True),
        ('dungeon', 'forest', True),
        ('dungeon', 'realm', False),
        ('dungeon', 'people', False),
        ('room', 'dungeon', True),
        ('trap', 'dungeon', True),
        ('room', 'forest', False),
        ('ruins', 'forest', True),
        ('hazard', 'dungeon', False),
        ('forest', 'terrain', True),
        ('terrain', 'topography', True),
        ('terrain', 'dungeon', False),
        ('culture', 'people', True),
        ('agenda', 'faction', True),
        ('realm', 'realm', False),
    ],
)
def test_parent_type_is_enforced_on_create_and_edit(setup, category, parent_category, allowed):
    app, client = setup
    with app.app_context():
        root = ContentEntry(owner_id=1, campaign_id=1, category='realm', title='Parent realm')
        parent = ContentEntry(owner_id=1, campaign_id=1, category=parent_category, title='Target parent', parent=root)
        entry = ContentEntry(owner_id=1, campaign_id=1, category=category, title='Editable child')
        db.session.add_all([root, parent, entry])
        db.session.commit()
        parent_id, entry_id = parent.id, entry.id
    data = {'category': category, 'title': 'Child', 'campaign_id': 1, 'parent_id': parent_id}
    assert client.post('/materials/new', data=data).status_code == (302 if allowed else 400)
    assert client.post(f'/materials/{entry_id}/edit', data={**data, 'version': 1}).status_code == (
        302 if allowed else 400
    )
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id).parent_id == (parent_id if allowed else None)


def test_parent_picker_excludes_descendants_and_labels_full_paths(setup):
    import re
    from html import unescape

    app, client = setup
    root = create_entry(client, category='realm', title='Region')
    pois = create_entry(client, category='pois', title='POIs', parent_id=root)
    dungeon = create_entry(client, category='dungeon', title='Dungeon', parent_id=pois)
    room = create_entry(client, category='room', title='Room', parent_id=dungeon)
    html = client.get(f'/materials/{dungeon}/edit').get_data(as_text=True)
    choices = json.loads(unescape(re.search(r'data-parent-candidates="([^"]+)"', html)[1]))
    assert str(dungeon) not in {item['id'] for item in choices}
    assert str(room) not in {item['id'] for item in choices}
    assert next(item for item in choices if item['id'] == str(pois))['label'] == 'Region / POIs'
    assert 'x-show="String(formElement.elements.campaign_id' not in html
    loose_pois = create_entry(client, category='pois', title='Loose POIs')
    assert (
        client.post(
            '/materials/new',
            data={'category': 'dungeon', 'title': 'Wrong POIs', 'campaign_id': 1, 'parent_id': loose_pois},
        ).status_code
        == 400
    )


def test_legacy_parent_is_preserved_but_new_invalid_links_are_rejected(setup):
    app, client = setup
    with app.app_context():
        root = ContentEntry(owner_id=1, campaign_id=1, category='realm', title='Old region')
        child = ContentEntry(owner_id=1, campaign_id=1, category='dungeon', title='Legacy', parent=root)
        db.session.add_all([root, child])
        db.session.commit()
        root_id, child_id = root.id, child.id
    data = {'category': 'dungeon', 'title': 'Edited legacy', 'campaign_id': 1, 'parent_id': root_id}
    assert client.post(f'/materials/{child_id}/edit', data={**data, 'version': 1}).status_code == 302
    assert client.post('/materials/new', data=data).status_code == 400
    assert (
        client.post(f'/materials/{child_id}/edit', data={**data, 'category': 'forest', 'version': 2}).status_code == 400
    )
    assert (
        client.post(
            f'/materials/{child_id}/edit',
            data={'category': 'forest', 'title': 'Direct request', 'campaign_id': 1, 'version': 2},
        ).status_code
        == 400
    )


def test_typed_map_roundtrip_and_standalone_path_publication(setup):
    app, client = setup
    map_id, graph = create_map(client)
    node = graph['nodes'][0]
    node.update(category='settlement', is_heart=True, content_changed=True)
    graph = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    assert graph['nodes'][0]['category'] == 'settlement'
    assert graph['nodes'][0]['is_heart'] is True
    node = graph['nodes'][0]
    node.update(category='npc', content_changed=True)
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400
    path = create_entry(client, category='path', path_type='hidden')
    assert reveal(client, path, path_type='standard').status_code == 302
    login(client, 2)
    assert client.get(f'/party/1/materials/{path}').status_code == 200


def test_map_draft_children_remain_private_and_form_has_types(setup):
    app, client = setup
    response = client.post(
        '/maps/new',
        data={
            'kind': 'realm',
            'title': 'Map',
            'campaign_id': 1,
            'draft': json.dumps({'nodes': [], 'edges': [], 'children': draft()}),
        },
    )
    assert response.status_code == 302
    with app.app_context():
        root = PointcrawlMap.query.filter_by(kind='realm').one().entry
        assert root.category == 'realm'
        assert len(root.children) == 3
        assert all(not row.presentations for row in ContentEntry.query.filter(ContentEntry.id != root.id))
    html = client.get('/materials/new').get_data(as_text=True)
    # One Type select (grouped), then an optional parent.
    assert 'Type' in html and 'Sub Category' not in html and 'name="top_category"' not in html
    assert 'Parent (optional)' in html
    assert html.index('name="module_id"') < html.index('name="category"') < html.index('name="parent_id"')
    from app.lib.content_types import CATEGORIES, CATEGORY_GROUPS

    grouped = [key for keys in CATEGORY_GROUPS.values() for key in keys]
    assert len(grouped) == len(set(grouped))
    assert set(grouped) == set(CATEGORIES) - {'map', 'overview', 'map_note'}  # Map notes belong to their pins.
    assert 'value="location"' not in html
    html = client.get('/campaigns/').get_data(as_text=True)
    # The header ends where the page intro paragraph starts; modals nest their own divs.
    # Like the characters page: one action row (New campaign, green), no page title or description.
    navigation = html.split('class="characters-page-header campaigns-page-header"')[1].split('<dialog')[0]
    assert 'Unfiled articles' not in navigation and 'Import adventure' not in navigation
    assert 'class="is-new"' in navigation and 'New campaign' in navigation
    assert '<h1>Campaigns</h1>' not in html and 'Everything lives in a campaign' not in html


def test_parent_form_advances_version_once_and_map_groups_roundtrip(setup):
    app, client = setup
    root = create_entry(client, category='realm')
    for version in [1, 2]:
        response = client.post(
            f'/materials/{root}/edit',
            data={
                'version': version,
                'category': 'realm',
                'title': f'Edit {version}',
                'campaign_id': 1,
                'parent_id': '',
            },
        )
        assert response.status_code == 302
        with app.app_context():
            assert db.session.get(ContentEntry, root).version == version + 1
    payload = {
        'nodes': [
            {
                'id': 'new-1',
                'title': 'Village',
                'category': 'settlement',
                'is_heart': True,
                'number': 1,
                'x': 10,
                'y': 10,
            }
        ],
        'edges': [],
        'children': [{'category': 'pois', 'title': 'POIs'}, {'category': 'paths', 'title': 'Paths'}],
    }
    response = client.post(
        '/maps/new', data={'campaign_id': 1, 'kind': 'realm', 'title': 'Typed map', 'draft': json.dumps(payload)}
    )
    assert response.status_code == 302
    map_id = graph_from_article(client, response.location)['id']
    graph = client.get(f'/maps/{map_id}/data').json
    with app.app_context():
        node = db.session.get(ContentEntry, graph['nodes'][0]['entry_id'])
        assert node.parent.category == 'pois'
        assert node.parent.parent.pointcrawl.id == map_id
    graph['nodes'] = []
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    with app.app_context():
        assert ContentEntry.query.filter_by(title='Village').one().parent_id is None


def test_spatial_article_owns_canvas_and_reuses_existing_descendants(setup):
    app, client = setup
    root_id = create_entry(
        client,
        category='realm',
        children=json.dumps(
            [
                {
                    'category': 'pois',
                    'title': 'POIs',
                    'children': [
                        {'category': 'dungeon', 'title': 'Keep', 'children': [{'category': 'room', 'title': 'Hall'}]}
                    ],
                }
            ]
        ),
    )
    with app.app_context():
        root = db.session.get(ContentEntry, root_id)
        keep = root.children[0].children[0]
        assert ContentEntry.query.count() == 4
        assert root.pointcrawl.nodes[0].entry_id == keep.id
        assert keep.pointcrawl is None  # Only the realm is a map; the keep stays text.
        keep_id = keep.id
    assert client.post(f'/materials/{keep_id}/map', data={'version': 1}).status_code == 302
    with app.app_context():
        root = db.session.get(ContentEntry, root_id)
        keep = db.session.get(ContentEntry, keep_id)
        map_id = root.pointcrawl.id
        assert root.pointcrawl.nodes[0].nested_map_id == keep.pointcrawl.id
        assert keep.pointcrawl.entry_id == keep.id
        assert keep.pointcrawl.nodes[0].entry_id == keep.children[0].id
    response = client.post(f'/materials/{root_id}/map', data={'version': 1})
    assert response.location == f'/maps/{map_id}/edit'  # Already a map: its map editor.
    with app.app_context():
        assert ContentEntry.query.count() == 4
        assert len(db.session.get(ContentEntry, root_id).pointcrawl.nodes) == 1
    login(client, 2)
    assert client.post(f'/materials/{root_id}/map', data={'version': 1}).status_code == 403


def test_picker_omits_legacy_types_and_root_labels_do_not_repeat(setup):
    import re
    from html import unescape

    _, client = setup
    html = client.get('/materials/new').get_data(as_text=True)
    select = re.search(r'<select name="category".*?</select>', html, re.S)[0]
    values = re.findall(r'<option value="([^"]+)"', select)
    assert not {'overview', 'map', 'realm'} & set(values)  # Realms are maps: New map makes them.
    assert len(values) == len(set(values))
    assert re.findall(r'<optgroup label="([^"]+)"', select)[:2] == ['People', 'Factions']
    assert '<option value="dungeon" >Entire dungeon</option>' in select
    assert '<option value="forest" >Entire forest</option>' in select
    assert 'data-selected-category="custom"' in html
    assert client.post('/materials/new', data={'title': 'Old overview', 'category': 'overview'}).status_code == 400


@pytest.mark.parametrize('kind', ['realm', 'dungeon', 'forest', 'freeform'])
def test_generated_articles_open_with_embedded_drawing_and_legacy_links_redirect(setup, kind):
    app, client = setup
    response = client.post('/materials/generate', data={'title': 'Generated article', 'kind': kind, 'campaign_id': 1})
    assert response.status_code == 302
    # A new map opens in the map editor: a title and the drawing, no description.
    assert re.fullmatch(r'/maps/\d+/edit', response.location)
    graph = graph_from_article(client, response.location)
    page = client.get(response.location).get_data(as_text=True)
    assert 'form="map-form" name="graph"' in page and 'name="body"' not in page
    assert 'Edit map' in page and 'Save map' in page and 'Edit Campaign' not in page
    with app.app_context():
        entry_id = db.session.get(PointcrawlMap, graph['id']).entry_id
    assert client.get(f'/materials/{entry_id}/edit').location == response.location  # Not an article.
    assert reveal(client, entry_id).status_code == 302
    # The party opens a map on its party map page (fog and pins), never as a wiki article.
    party_map = f'/party/1/map/{graph["id"]}/'
    assert client.get(f'/party/1/materials/{entry_id}').location == party_map
    assert graph_from_article(client, party_map)['title'] == 'Generated article'
    ordinary = create_entry(client, category='note')
    assert 'data-graph=' not in client.get(f'/materials/{ordinary}/edit').get_data(as_text=True)


def test_article_text_and_drawing_save_atomically(setup):
    app, client = setup
    map_id, graph = create_map(client)
    with app.app_context():
        entry = db.session.get(PointcrawlMap, map_id).entry
        entry_id, version = entry.id, entry.version
    graph['nodes'][0]['x'] = 789
    data = {
        'version': version,
        'title': 'Updated article',
        'body': 'Updated text',
        'campaign_id': 1,
        'category': 'dungeon',
        'graph': json.dumps(graph),
    }
    response = client.post(f'/materials/{entry_id}/edit', data=data)
    assert response.status_code == 302
    saved = graph_from_article(client, response.location)
    assert saved['title'] == 'Updated article' and saved['body'] == 'Updated text'
    assert saved['nodes'][0]['x'] == 789
    with app.app_context():
        data['version'] = db.session.get(ContentEntry, entry_id).version
    data['title'] = 'Must roll back'
    # Current article version with stale drawing version: neither part is saved.
    assert client.post(f'/materials/{entry_id}/edit', data=data).status_code == 409
    assert graph_from_article(client, response.location) == saved


def test_existing_spatial_article_gets_canvas_without_new_article(setup):
    app, client = setup
    with app.app_context():
        entry = ContentEntry(owner_id=1, campaign_id=1, category='settlement', title='Existing town', body='Town')
        db.session.add(entry)
        db.session.commit()
        entry_id = entry.id
    page = client.get(f'/materials/{entry_id}/edit').get_data(as_text=True)
    assert 'Add drawing' not in page and 'data-graph=' not in page  # An article is text.
    assert client.post(f'/materials/{entry_id}/map', data={'version': 9}).status_code == 409
    assert client.post(f'/materials/{entry_id}/map', data={'version': 1}).status_code == 302
    with app.app_context():
        assert ContentEntry.query.count() == 1
        assert PointcrawlMap.query.one().entry_id == entry_id


def test_generation_on_reused_point_requires_current_article_version(setup):
    from tests.unit.test_campaigns import nested_draft

    app, client = setup
    entry_id = create_entry(client, category='custom', title='Original', body='Keep me')
    map_id, graph = create_map(client, nodes=1)
    graph['nodes'].append(
        {
            'id': 'new-reused',
            'entry_id': entry_id,
            'number': 2,
            'x': 100,
            'y': 100,
            'nested_draft': nested_draft(),
            'entry_version': 99,
        }
    )
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 409
    with app.app_context():
        entry = db.session.get(ContentEntry, entry_id)
        assert entry.body == 'Keep me' and not entry.pointcrawl
    graph['nodes'][-1]['entry_version'] = 1
    saved = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert saved.status_code == 200
    with app.app_context():
        entry = db.session.get(ContentEntry, entry_id)
        assert entry.pointcrawl.entry_id == entry_id
        assert entry.version == 2
        assert entry.body.startswith('Keep me')


def test_nested_generation_retains_rich_description_and_rejects_overwrite(setup):
    from tests.unit.test_campaigns import nested_draft
    from app.lib.rich_content import RICH_PREFIX, render_content

    app, client = setup
    map_id, graph = create_map(client, nodes=1)
    graph['nodes'][0].update(
        body=RICH_PREFIX + '<p><strong>Keep me</strong></p>', content_changed=True, nested_draft=nested_draft()
    )
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    saved = response.json
    with app.app_context():
        entry = db.session.get(ContentEntry, saved['nodes'][0]['entry_id'])
        assert '<strong>Keep me</strong>' in render_content(entry.body)
        assert 'GENERATED PRIVATE INTERIOR' in render_content(entry.body)
        entry_count = ContentEntry.query.count()
    saved['nodes'][0].update(nested_map_id=None, nested_draft=nested_draft())
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(saved)}).status_code == 409
    with app.app_context():
        assert ContentEntry.query.count() == entry_count


def test_saving_legacy_typed_entrance_preserves_its_linked_map(setup):
    app, client = setup
    parent_id, graph = create_map(client, nodes=1)
    nested_id, _ = create_map(client, nodes=1)
    with app.app_context():
        parent = db.session.get(PointcrawlMap, parent_id)
        parent.nodes[0].entry.category = 'dungeon'
        parent.nodes[0].nested_map = db.session.get(PointcrawlMap, nested_id)
        db.session.commit()
    graph = client.get(f'/maps/{parent_id}/data').json
    response = client.post(f'/maps/{parent_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    assert response.json['nodes'][0]['nested_map_id'] == nested_id
    with app.app_context():
        assert PointcrawlMap.query.count() == 2


def realm_geography_draft():
    return [
        {
            'category': 'topography',
            'title': 'Topography',
            'children': [
                {
                    'category': 'terrain',
                    'title': 'Terrain: Hills',
                    'children': [
                        {'category': 'water', 'title': 'River', 'body': 'Private water course'},
                        {
                            'category': 'forest',
                            'title': 'Forest',
                            'children': [{'category': 'ruins', 'title': 'Hidden ruin'}],
                        },
                    ],
                }
            ],
        },
        {
            'category': 'pois',
            'title': 'POIs',
            'children': [
                {'category': 'settlement', 'title': 'Village', 'is_heart': True},
                {'category': 'waypoint', 'title': 'Watchtower'},
            ],
        },
        {
            'category': 'paths',
            'title': 'Paths',
            'children': [{'category': 'path', 'title': 'Ridge path', 'path_type': 'hidden'}],
        },
    ]


def test_realm_map_contains_geography_and_reuses_paths_without_tree_duplicates(setup):
    from app.lib.campaigns import material_hierarchy

    app, client = setup
    root_id = create_entry(client, category='realm', children=json.dumps(realm_geography_draft()))
    with app.app_context():
        root = db.session.get(ContentEntry, root_id)
        canvas = root.pointcrawl
        assert canvas.entry_id == root_id
        assert {node.entry.category for node in canvas.nodes} == {
            'terrain',
            'water',
            'forest',
            'settlement',
            'waypoint',
        }
        assert len(canvas.edges) == 1 and canvas.edges[0].entry.title == 'Ridge path'
        assert canvas.edges[0].entry.path_type == 'hidden'
        assert ContentEntry.query.count() == 11
        terrain = next(node for node in canvas.nodes if node.entry.category == 'terrain')
        water = next(node for node in canvas.nodes if node.entry.category == 'water')
        assert abs(water.x - terrain.x) < 320 and abs(water.y - terrain.y) < 350
        tree = material_hierarchy(ContentEntry.query.all())
        flattened = []

        def walk(branch):
            flattened.append(branch['entry'].id)
            for child in branch['children']:
                walk(child)

        for branch in tree:
            walk(branch)
        assert len(flattened) == len(set(flattened)) == 11
    html = map_page(client, root_id)
    assert '<h1>Edit map</h1>' in html and html.index('<h1>Edit map</h1>') < html.index('title="Drawing editor"')
    assert 'title="Drawing editor"' in html
    assert 'Prepare realm geography' not in html


def test_realm_geography_upgrade_is_private_idempotent_and_preserves_geometry(setup):
    app, client = setup
    root_id = create_entry(client, category='realm')
    with app.app_context():
        map_id = db.session.get(ContentEntry, root_id).pointcrawl.id
    payload = {'version': 1, 'article_version': 1, 'children': json.dumps(realm_geography_draft())}
    response = client.post(f'/maps/{map_id}/geography', data=payload)
    assert response.status_code == 200, response.get_data(as_text=True)
    graph = response.json
    assert len(graph['nodes']) == 5 and len(graph['edges']) == 1
    graph['nodes'][0]['x'] = -800
    saved = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    with app.app_context():
        count = ContentEntry.query.count()
    repeat = client.post(
        f'/maps/{map_id}/geography', data={'version': saved['version'], 'article_version': 1, 'children': '[]'}
    )
    assert repeat.status_code == 200
    assert repeat.json['nodes'] == saved['nodes']
    assert repeat.json['version'] == saved['version']
    with app.app_context():
        assert ContentEntry.query.count() == count
        assert all(not row.presentations for row in ContentEntry.query.all())
    assert client.post(f'/maps/{map_id}/geography', data=payload).status_code == 409
    payload['version'] = saved['version']
    assert client.post(f'/maps/{map_id}/geography', data=payload).status_code == 409
    login(client, 2)
    assert client.post(f'/maps/{map_id}/geography', data=payload).status_code == 403


def test_realm_projection_reveals_only_published_geography(setup):
    app, client = setup
    root_id = create_entry(client, category='realm', children=json.dumps(realm_geography_draft()))
    with app.app_context():
        root = db.session.get(ContentEntry, root_id)
        map_id = root.pointcrawl.id
        water_id = next(node.entry_id for node in root.pointcrawl.nodes if node.entry.category == 'water')
    assert reveal(client, root_id).status_code == 302
    public = client.get(f'/party/1/maps/{map_id}/data').json
    assert public['nodes'] == []
    assert 'realm_sections' not in public
    with app.app_context():
        water_title = db.session.get(ContentEntry, water_id).title
    assert reveal(client, water_id).status_code == 302
    public = client.get(f'/party/1/maps/{map_id}/data').json
    assert len(public['nodes']) == 1 and public['nodes'][0]['category'] == 'water'
    assert public['nodes'][0]['title'] == water_title  # Only the revealed geography.
    assert 'is_heart' not in public['nodes'][0]


def test_geography_shapes_persist_and_follow_article_visibility(setup):
    app, client = setup
    root_id = create_entry(client, category='realm', children=json.dumps(realm_geography_draft()))
    graph = graph_from_article(client, f'/materials/{root_id}/edit')
    terrain = next(node for node in graph['nodes'] if node['category'] == 'terrain')
    water = next(node for node in graph['nodes'] if node['category'] == 'water')
    terrain['geometry'] = {
        'type': 'line',
        'x': 10,
        'y': 20,
        'width': 900,
        'height': 600,
        'angle': 0,
        'points': [[0, 0], [900, 0], [450, 600], [0, 0]],
        'strokeWidth': 2,
    }
    water['geometry'] = {
        'type': 'freedraw',
        'x': 100,
        'y': 100,
        'width': 300,
        'height': 100,
        'angle': 0,
        'points': [[0, 0], [100, 100], [300, 0]],
        'strokeWidth': 4,
    }
    response = client.post(f'/maps/{graph["id"]}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    reloaded = graph_from_article(client, f'/materials/{root_id}/edit')
    for original in (terrain, water):
        assert next(n for n in reloaded['nodes'] if n['id'] == original['id'])['geometry'] == original['geometry']
    assert reveal(client, root_id).status_code == 302
    assert client.get(f'/party/1/maps/{graph["id"]}/data').json['nodes'] == []
    assert reveal(client, water['entry_id']).status_code == 302
    public = client.get(f'/party/1/maps/{graph["id"]}/data').json
    assert len(public['nodes']) == 1
    assert public['nodes'][0]['geometry'] == water['geometry']
    # Invalid shapes fail atomically, preserving the saved coordinates.
    reloaded['nodes'][0]['x'] = 9876
    next(n for n in reloaded['nodes'] if n['id'] == water['id'])['geometry']['points'] = [[0, 0], [float('inf'), 0]]
    assert client.post(f'/maps/{graph["id"]}/data', data={'graph': json.dumps(reloaded)}).status_code == 400
    assert graph_from_article(client, f'/materials/{root_id}/edit')['nodes'][0]['x'] != 9876


@pytest.mark.parametrize('category', ['realm', 'forest', 'dungeon', 'terrain', 'water'])
def test_content_detection_includes_children_and_free_drawing(setup, category):
    app, client = setup

    def made_map(entry_id):
        if category != 'realm':  # Only a realm is a map from the start; the others are made one.
            assert client.post(f'/materials/{entry_id}/map', data={'version': 1}).status_code == 302
        return entry_id

    root_id = made_map(create_entry(client, category=category))
    graph = graph_from_article(client, f'/materials/{root_id}/edit')
    assert graph['has_contents'] is False
    create_entry(client, category='note', parent_id=root_id)
    graph = graph_from_article(client, f'/materials/{root_id}/edit')
    assert graph['has_contents'] is True
    blank_id = made_map(create_entry(client, category=category))
    graph = graph_from_article(client, f'/materials/{blank_id}/edit')
    graph['drawing'] = {
        'elements': [
            {
                'id': 'river',
                'type': 'freedraw',
                'x': 0,
                'y': 0,
                'width': 100,
                'height': 100,
                'angle': 0,
                'points': [[0, 0], [50, 100], [100, 50]],
            }
        ],
        'files': {},
    }
    assert client.post(f'/maps/{graph["id"]}/data', data={'graph': json.dumps(graph)}).status_code == 200
    assert graph_from_article(client, f'/materials/{blank_id}/edit')['has_contents'] is True
    assert 'Prepare realm geography' not in map_page(client, blank_id)  # Maps have no types: no realm panel.


def test_multiple_terrain_landmarks_survive_save_and_respect_publication(setup):
    app, client = setup
    children = [
        {
            'category': 'topography',
            'title': 'Topography',
            'children': [
                {
                    'category': 'terrain',
                    'title': f'Terrain {i}',
                    'children': [{'category': 'landmark', 'title': f'Private landmark {i}'}],
                }
                for i in range(6)
            ],
        }
    ]
    root_id = create_entry(client, category='realm', children=json.dumps(children))
    with app.app_context():
        canvas = db.session.get(ContentEntry, root_id).pointcrawl
        map_id = canvas.id
    graph = client.get(f'/maps/{map_id}/data').json
    terrains = [node for node in graph['nodes'] if node['category'] == 'terrain']
    landmarks = [node for node in graph['nodes'] if node['category'] == 'landmark']
    assert len(terrains) == len(landmarks) == 6
    assert len({(node['x'], node['y']) for node in terrains}) == 6
    for landmark in landmarks:
        terrain = next(node for node in terrains if node['id'] == landmark['terrain_id'])
        assert (landmark['x'], landmark['y']) == (terrain['x'], terrain['y'])
    landmark = landmarks[0]
    landmark['x'] += 120
    saved = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert saved.status_code == 200
    restored = client.get(f'/maps/{map_id}/data').json
    assert next(node for node in restored['nodes'] if node['id'] == landmark['id'])['x'] == landmark['x']
    assert reveal(client, root_id).status_code == 302
    assert reveal(client, landmark['entry_id']).status_code == 302
    public = client.get(f'/party/1/maps/{map_id}/data').json
    assert len(public['nodes']) == 1
    assert 'terrain_id' not in public['nodes'][0]  # Its terrain is not revealed yet.
    others = {node['title'] for node in landmarks if node['id'] != landmark['id']}
    assert public['nodes'][0]['title'] == landmark['title'] and not any(title in json.dumps(public) for title in others)
    terrain = next(node for node in terrains if node['id'] == landmark['terrain_id'])
    assert reveal(client, terrain['entry_id']).status_code == 302
    public = client.get(f'/party/1/maps/{map_id}/data').json
    assert next(node for node in public['nodes'] if node['category'] == 'landmark')['terrain_id'] == terrain['id']


def test_empty_campaign_opens_its_home_without_a_realm(setup):
    app, client = setup
    response = client.post(
        '/campaigns/', data={'name': 'Blank world', 'start': 'empty', 'generate_children': '1', 'forest_chance': '90'}
    )
    assert response.status_code == 302
    with app.app_context():
        campaign = Campaign.query.filter_by(name='Blank world').one()
        assert response.location.endswith(f'/campaigns/{campaign.id}/')  # Its lobby.
        assert not campaign.entries


def test_random_module_passes_bounded_generator_options(setup):
    app, client = setup
    response = client.post(
        '/campaigns/1/modules',
        data={
            'name': 'Random world',
            'start': 'random',
            'forest_chance': '70',
            'dungeon_chance': '500',
            'poi_count': '12',
        },
    )
    assert response.status_code == 302
    location = response.location
    assert '/materials/generate?' in location and 'kind=realm' in location and 'random=1' in location
    # Unchecked children, an out-of-range percentage falls back, and only known POI counts pass.
    assert (
        'children=0' in location and 'forest=70' in location and 'forest_pois=25' in location and '&pois=12' in location
    )
    response = client.post('/campaigns/1/modules', data={'name': 'Odd world', 'start': 'random', 'poi_count': '7'})
    assert '&pois=' not in response.location and '?pois=' not in response.location
    # Random starts may be a dungeon or forest; anything else falls back to a realm.
    post = lambda kind: (
        client.post('/campaigns/1/modules', data={'name': kind, 'start': 'random', 'kind': kind}).location
    )
    assert 'kind=dungeon' in post('dungeon') and 'kind=forest' in post('forest') and 'kind=realm' in post('freeform')


def test_random_module_with_generated_draft_saves_everything_at_once(setup):
    app, client = setup
    draft = {
        'nodes': [
            {
                'id': 'new-1',
                'title': 'Village',
                'category': 'settlement',
                'is_heart': True,
                'number': 1,
                'x': 10,
                'y': 10,
            }
        ],
        'edges': [],
        'children': [{'category': 'pois', 'title': 'POIs'}, {'category': 'paths', 'title': 'Paths'}],
    }
    response = client.post(
        '/campaigns/1/modules',
        data={
            'name': 'Rolled world',
            'start': 'random',
            'kind': 'realm',
            'title': 'The Ashen Reach',
            'body': 'Windswept hills.',
            'draft': json.dumps(draft),
        },
    )
    assert response.status_code == 302
    from app.models import Module

    with app.app_context():
        module = Module.query.filter_by(title='Rolled world').one()
        assert response.location.endswith(f'/campaigns/1/modules/{module.id}/')
        realm = ContentEntry.query.filter_by(campaign_id=1, category='realm').one()
        assert realm.title == 'The Ashen Reach' and realm.pointcrawl.kind == 'realm' and realm.module_id == module.id
        village = realm.pointcrawl.nodes[0].entry
        assert village.title == 'Village' and village.campaign_id == 1 and village.module_id == module.id
        assert all(child.module_id == module.id for child in realm.children)
        assert not village.presentations


def test_rejected_random_draft_creates_no_module(setup):
    app, client = setup
    response = client.post(
        '/campaigns/1/modules', data={'name': 'Broken world', 'start': 'random', 'title': 'Bad', 'draft': '{not json'}
    )
    assert response.status_code == 400
    from app.models import Module

    with app.app_context():
        assert Module.query.filter_by(title='Broken world').count() == 0
        assert ContentEntry.query.filter_by(title='Bad').count() == 0


def test_random_module_fallback_opens_distinct_realm_generator(setup):
    app, client = setup
    response = client.post('/campaigns/1/modules', data={'name': 'New world', 'start': 'random'})
    assert response.status_code == 302
    assert '/materials/generate?campaign_id=1' in response.location and 'module_id=' in response.location
    assert 'kind=realm' in response.location
    html = client.get(response.location).get_data(as_text=True)
    assert 'data-kind="realm"' in html
    # The campaign has no World Map: the generated setting becomes it (#488).
    assert 'world=1' in response.location and 'name="world" value="1"' in html and 'New World Map' in html
    assert 'Save map' in html and 'Campaign' not in html.split('<main')[-1].split('Organize')[0]
    assert 'Top Category' not in html
    assert 'Dungeon contents' not in html and 'Forest contents' not in html
    assert 'Generate all child articles' in html and 'Map type' not in html  # Its options come from the dialog.


def test_generated_realm_spreads_its_terrains_over_its_locations(setup):
    """#494: a new realm's terrains are spread over the area its locations were scattered on (realmSpots in
    content_generators.js), so the locations fall in different terrains, not all beside the terrains."""
    app, client = setup
    spots = [(400, 420), (1850, 400), (1100, 950), (420, 1500), (1900, 1480), (900, 600)]
    nodes = [
        {
            'id': f'new-node-{i}',
            'number': i + 1,
            'title': f'Place {i + 1}',
            'body': '',
            'category': 'settlement' if i == 0 else 'waypoint',
            'is_heart': i == 0,
            'x': x,
            'y': y,
            'nested_map_id': None,
        }
        for i, (x, y) in enumerate(spots)
    ]
    terrains = [{'category': 'terrain', 'title': f'Terrain {i}', 'draft_key': f'root/0/{i}'} for i in range(5)]
    children = [
        {'category': 'topography', 'title': 'Topography', 'draft_key': 'root/0', 'children': terrains},
        {'category': 'pois', 'title': 'POIs', 'draft_key': 'root/1'},
    ]
    response = client.post(
        '/maps/new',
        data={
            'campaign_id': 1,
            'kind': 'realm',
            'title': 'Realm',
            'body': '',
            'draft': json.dumps({'nodes': nodes, 'edges': [], 'children': children}),
        },
    )
    assert response.status_code == 302, response.get_data(as_text=True)
    with app.app_context():
        canvas = PointcrawlMap.query.filter_by(kind='realm').one()
        placed = {node.entry.title: (node.x, node.y) for node in canvas.nodes}
        assert [placed[f'Place {i + 1}'] for i in range(6)] == spots  # Locations stay where they were generated.
        seeds = [placed[f'Terrain {i}'] for i in range(5)]
        assert all(350 <= x <= 1950 and 350 <= y <= 1550 for x, y in seeds), seeds  # Over them, not to their right.
        # The locations are in more than one terrain: the nearest seed (a Voronoi cell) differs between them.
        nearest = {min(range(5), key=lambda i: (seeds[i][0] - x) ** 2 + (seeds[i][1] - y) ** 2) for x, y in spots}
        assert len(nearest) > 1
