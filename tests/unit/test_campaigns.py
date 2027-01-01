import json
from html import unescape
import re

import pytest
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.orm import Session

from app.models import (
    db,
    User,
    Party,
    Character,
    Campaign,
    ContentEntry,
    ContentLink,
    PartyPresentation,
    PointcrawlMap,
    MapNode,
    MapEdge,
    MapPin,
)
from app.lib.campaigns import render_content
from tests.helpers import login


def drawing(text='SECRET DRAWING'):
    return {
        'elements': [
            {'id': 'annotation', 'type': 'text', 'x': 10, 'y': 20, 'width': 100, 'height': 30, 'angle': 0, 'text': text}
        ],
        'files': {},
    }


@pytest.mark.parametrize('kind', ['dungeon', 'freeform'])
def test_revealed_map_shows_its_current_drawing_until_hidden(setup, kind):
    """No drawing snapshots: a party that was shown the map sees the drawing as it is now."""
    app, client = setup
    map_id, graph = create_map(client, kind=kind, nodes=0 if kind == 'freeform' else 2)
    assert graph['kind'] == kind
    entry_id = map_entry_id(app, map_id)
    graph['drawing'] = drawing()
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    graph = response.json
    assert client.get(f'/party/1/maps/{map_id}/data').status_code == 404  # Not revealed yet.
    assert reveal(client, entry_id).status_code == 302
    assert 'SECRET DRAWING' in client.get(f'/party/1/maps/{map_id}/data').get_data(as_text=True)
    graph['drawing'] = drawing('CHANGED DRAWING')
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    login(client, 2)
    published = client.get(f'/party/1/maps/{map_id}/data')
    assert published.json['kind'] == kind
    assert 'CHANGED DRAWING' in published.get_data(as_text=True)
    assert 'SECRET DRAWING' not in published.get_data(as_text=True)
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 403
    login(client, 1)
    assert client.post(f'/materials/{entry_id}/revoke/1', data={'version': 1}).status_code == 302
    assert client.get(f'/party/1/maps/{map_id}/data').status_code == 404


@pytest.mark.parametrize('mutation', ['embed', 'invalid_image', 'managed', 'nan'])
def test_invalid_drawing_does_not_replace_saved_graph(setup, mutation):
    app, client = setup
    map_id, graph = create_map(client)
    original = json.loads(json.dumps(graph))
    graph['drawing'] = drawing()
    element = graph['drawing']['elements'][0]
    if mutation == 'embed':
        element['type'] = 'iframe'
    elif mutation == 'invalid_image':
        element.update(type='image', fileId='missing')
    elif mutation == 'managed':
        element['id'] = 'kw-label-private'
    elif mutation == 'nan':
        element['x'] = float('nan')
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400
    assert client.get(f'/maps/{map_id}/data').json == original


@pytest.mark.parametrize('kind', ['dungeon', 'freeform'])
def test_new_map_keeps_drawing_and_drops_unused_files(setup, kind):
    app, client = setup
    draft = {'nodes': [], 'edges': [], 'drawing': drawing('PUBLIC DRAWING')}
    draft['drawing']['files']['unused'] = {'dataURL': 'SECRET UNUSED FILE'}
    response = client.post(
        '/maps/new', data={'title': 'Shared map', 'campaign_id': 1, 'kind': kind, 'draft': json.dumps(draft)}
    )
    assert response.status_code == 302
    graph = graph_from_article(client, response.location)
    assert graph['kind'] == kind
    assert graph['drawing']['elements'][0]['text'] == 'PUBLIC DRAWING'
    assert graph['drawing']['files'] == {}


def test_drawing_image_roundtrip_and_content_validation(setup):
    import base64
    import io
    from PIL import Image

    app, client = setup
    map_id, graph = create_map(client)
    image = io.BytesIO()
    Image.new('RGB', (2, 2), color='red').save(image, format='PNG')
    graph['drawing'] = {
        'elements': [
            {'id': 'token', 'type': 'image', 'x': 0, 'y': 0, 'width': 40, 'height': 40, 'fileId': 'token-image'}
        ],
        'files': {
            'token-image': {
                'mimeType': 'image/png',
                'dataURL': 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode(),
            }
        },
    }
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    saved = response.json['drawing']['files']['token-image']
    assert saved['mimeType'] == 'image/png' and client.get(saved['dataURL']).data == image.getvalue()
    graph = response.json
    graph['drawing']['files']['token-image']['dataURL'] = (
        'data:image/png;base64,' + base64.b64encode(b'not an image').decode()
    )
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400


@pytest.fixture
def setup(app_with_babel, tmp_path):
    app = app_with_babel
    app.config.update(LOCAL_FEATURE_ACCESS=False, FEATURE_TEST_USER_IDS=set(), FEATURE_TEST_PARTY_IDS=set())
    app.config['MATERIAL_IMAGE_UPLOAD_FOLDER'] = str(tmp_path / 'material-images')
    with app.app_context():
        db.session.add_all([User(id=i, username=f'user{i}') for i in range(1, 5)])
        db.session.add(Campaign(id=1, owner_id=1, name='Secret campaign'))
        # Party 1 is the campaign's party; party 2 is an older party of the same Warden that is in
        # no campaign (it can still be shown articles); party 3 is someone else's.
        db.session.add_all(
            [
                Party(
                    id=i,
                    owner=1 if i < 3 else 4,
                    name=f'Party {i}',
                    campaign_id=1 if i == 1 else None,
                    owner_username='user1' if i < 3 else 'user4',
                    party_url=f'party{i}',
                    members=json.dumps([i]),
                    items='[]',
                    containers='[{"id":0,"name":"Main","slots":10}]',
                )
                for i in range(1, 4)
            ]
        )
        db.session.add_all(
            [
                Character(id=1, owner=2, party_id=1, name='Player A', background='Test'),
                Character(id=2, owner=3, party_id=2, name='Player B', background='Test'),
            ]
        )
        db.session.commit()
    client = app.test_client()
    login(client, 1)
    return app, client


def module_url(app, campaign_id=1, suffix=''):
    """The page of the campaign's first module, where its articles are listed (and exported, with suffix 'export')."""
    from app.models import Module

    with app.app_context():
        module = Module.query.filter_by(campaign_id=campaign_id).order_by(Module.id).first()
        return f'/campaigns/{campaign_id}/modules/{module.id}/{suffix}'


def create_entry(client, **values):
    result = client.post(
        '/materials/new',
        data={'category': 'npc', 'title': 'SECRET NAME', 'body': 'SECRET BODY', 'campaign_id': 1, **values},
    )
    assert result.status_code == 302, result.get_data(as_text=True)
    return int(re.search(r'/materials/(\d+)/edit', result.location).group(1))


def reveal(client, entry_id, party_id=1, version=0, **extra):
    """Reveal an article to a party: it reads the original (there are no party versions)."""
    return client.post(
        f'/materials/{entry_id}/reveal',
        data={'party_ids': str(party_id), f'version_{party_id}': version, 'mode': 'everything', **extra},
    )


def map_page(client, entry_id):
    """The map editor of an article's map: a map opens there, an article with a map links to it."""
    page = client.get(f'/materials/{entry_id}/edit', follow_redirects=True).get_data(as_text=True)
    if 'data-graph=' not in page and (link := re.search(r'href="(/maps/\d+/edit)"', page)):
        page = client.get(link[1]).get_data(as_text=True)
    return page


def graph_from_article(client, url):
    """The map data on a map's page. An article with a map (text of its own) links to its map editor."""
    page = client.get(url, follow_redirects=True).get_data(as_text=True)
    if 'data-graph=' not in page and (link := re.search(r'href="(/maps/\d+/edit)"', page)):
        page = client.get(link[1]).get_data(as_text=True)
    return json.loads(unescape(re.search(r'data-graph="([^"]+)"', page)[1]))


def create_map(client, campaign_id=1, title='SECRET MAP', nodes=2, kind='dungeon'):
    draft = {
        'nodes': [
            {
                'id': f'new-node-{i}',
                'number': i + 1,
                'x': i * 100,
                'y': 100,
                'title': f'SECRET ROOM {i}',
                'body': f'SECRET TRAP {i}',
            }
            for i in range(nodes)
        ],
        'edges': [
            {
                'id': 'new-edge-0',
                'source': 'new-node-0',
                'target': 'new-node-1',
                'title': 'SECRET PASSAGE',
                'body': 'SECRET KEY',
                'path_type': 'hidden',
            }
        ]
        if nodes > 1
        else [],
    }
    response = client.post(
        '/maps/new', data={'campaign_id': campaign_id, 'title': title, 'kind': kind, 'draft': json.dumps(draft)}
    )
    assert response.status_code == 302, response.get_data(as_text=True)
    map_id = graph_from_article(client, response.location)['id']
    return map_id, client.get(f'/maps/{map_id}/data').json


def map_entry_id(app, map_id):
    with app.app_context():
        return db.session.get(PointcrawlMap, map_id).entry_id


def test_private_default_and_owner_routes(setup):
    app, client = setup
    entry_id = create_entry(client)
    assert client.get('/campaigns/1/').status_code == 200  # The lobby.
    assert client.get('/materials/').status_code == 302  # No unfiled articles: Campaigns.
    assert client.get(f'/materials/{entry_id}/edit').status_code == 200
    assert client.get(f'/materials/{entry_id}/reveal').status_code == 200
    login(client, 2)
    assert client.get('/party/1/materials/data').json == {'entries': []}
    for path in ['/campaigns/1/', f'/materials/{entry_id}/edit', f'/materials/{entry_id}/reveal']:
        assert client.get(path).status_code == 403
    assert client.get(f'/party/1/materials/{entry_id}').status_code == 404
    assert client.get('/party/2/materials/data').status_code == 403
    assert client.post(f'/materials/{entry_id}/delete', data={'version': 1}).status_code == 403
    login(client, 4)
    assert client.get('/party/1/materials/').status_code == 403


def test_parties_read_the_original_and_its_edits_and_only_revealed_links(setup):
    app, client = setup
    entry_id = create_entry(client)
    target_id = create_entry(client, title='SECRET TARGET')
    assert reveal(client, entry_id, title='Ignored alias').status_code == 302  # No party wording: the original.
    assert reveal(client, entry_id, party_id=2).status_code == 302
    assert (
        client.post(
            f'/materials/{entry_id}/edit',
            data={
                'version': 1,
                'title': 'NEW NAME',
                'body': 'NEW BODY',
                'category': 'npc',
                'campaign_id': 1,
                'links': target_id,
            },
        ).status_code
        == 302
    )
    for user, party in [(2, 1), (3, 2)]:
        login(client, user)
        response = client.get(f'/party/{party}/materials/data')
        assert response.json['entries'][0]['title'] == 'NEW NAME' and response.json['entries'][0]['body'] == 'NEW BODY'
        assert 'SECRET TARGET' not in response.get_data(as_text=True)  # The link's target was not revealed.
        assert response.json['entries'][0]['links'] == []
    login(client, 1)
    assert reveal(client, target_id).status_code == 302
    login(client, 2)
    entries = client.get('/party/1/materials/data').json['entries']
    assert next(e for e in entries if e['id'] == entry_id)['links'] == [{'id': target_id, 'title': 'SECRET TARGET'}]


def test_new_articles_and_maps_are_private_even_with_a_party_id(setup):
    """ "Create and show" is gone: articles are created privately, then revealed."""
    app, client = setup
    article = client.post(
        '/materials/new', data={'party_id': 1, 'campaign_id': 1, 'category': 'lore', 'title': 'Rumour', 'body': 'Heard'}
    )
    assert article.status_code == 302 and '/party/' not in article.location
    draft = {
        'nodes': [{'id': 'new-a', 'number': 1, 'x': 100, 'y': 100, 'title': 'Place', 'body': 'Facts'}],
        'edges': [],
    }
    drawn = client.post(
        '/maps/new',
        data={'party_id': 1, 'campaign_id': 1, 'title': 'Drawn', 'kind': 'realm', 'draft': json.dumps(draft)},
    )
    assert drawn.status_code == 302 and '/party/' not in drawn.location
    with app.app_context():
        assert ContentEntry.query.filter_by(title='Rumour').one().body == 'Heard'
        assert PartyPresentation.query.count() == 0
    assert 'Create and show' not in client.get('/materials/new?party_id=1').text


def test_republish_revoke_conflicts_and_membership(setup):
    app, client = setup
    entry_id = create_entry(client)
    assert reveal(client, entry_id).status_code == 302
    assert reveal(client, entry_id, version=0).status_code == 409  # Stale form.
    assert reveal(client, entry_id, version=1).status_code == 302
    assert client.post(f'/materials/{entry_id}/revoke/1', data={'version': 0}).status_code == 409
    assert client.post(f'/materials/{entry_id}/revoke/1', data={'version': 1}).status_code == 302
    login(client, 2)
    assert client.get('/party/1/materials/data').json['entries'] == []
    login(client, 1)
    assert reveal(client, entry_id, version=0).status_code == 302  # Hide deleted the version: revealing starts anew.
    with app.app_context():
        db.session.get(Character, 1).party_id = None
        # A stale subowners list must not grant access.
        db.session.get(Party, 1).subowners = '[2]'
        db.session.commit()
    login(client, 2)
    assert client.get('/party/1/materials/data').status_code == 403
    assert client.get(f'/party/1/materials/{entry_id}').status_code == 403


def test_reveal_goes_to_one_party_at_a_time(setup):
    app, client = setup
    entry_id = create_entry(client)
    assert reveal(client, entry_id, party_id=2, version=5).status_code == 409
    with app.app_context():
        assert PartyPresentation.query.count() == 0
    assert (
        client.post(
            f'/materials/{entry_id}/reveal',
            data={
                'party_ids': ['1', '2'],
                'mode': 'custom',
                'version_1': 0,
                'version_2': 0,
                'title': 'A',
                'body': 'A facts',
            },
        ).status_code
        == 302
    )
    with app.app_context():  # Only the first party submitted: the popup chooses one. Custom text is ignored.
        assert [(p.party_id, p.title) for p in PartyPresentation.query] == [(1, 'SECRET NAME')]
    assert reveal(client, entry_id, party_id=3).status_code == 403


def test_reveal_popup_shows_the_original_and_hides(setup):
    """Reveal to party: one party; it reads the original. There is no party wording to write."""
    app, client = setup
    entry_id = create_entry(client)  # SECRET NAME / SECRET BODY
    page = client.get(f'/campaigns/1/wiki/{entry_id}/').text
    assert (
        f'id="reveal-dialog-{entry_id}"' in page
        and 'name="party_ids"' in page
        and 'class="wiki-reveal-menu"' not in page
    )
    assert 'Party version' not in page and 'Text they see' not in page and 'name="mode" value="everything"' in page
    assert (
        'reveal-dialog' not in client.get(f'/materials/{entry_id}/edit').text
    )  # Revealing is on the reading page only.

    def shown(party_id):
        with app.app_context():
            row = PartyPresentation.query.filter_by(entry_id=entry_id, party_id=party_id).first()
            return row and (row.title, row.body, row.version)

    original = client.post(
        f'/materials/{entry_id}/reveal',
        data={
            'party_ids': '1',
            'version_1': 0,
            'mode': 'custom',
            'return_to': 'article',
            'title': 'ignored',
            'body': 'ignored',
        },
    )
    assert original.location == f'/campaigns/1/wiki/{entry_id}/'
    assert shown(1) == ('SECRET NAME', 'SECRET BODY', 1)  # Custom wording is ignored.
    assert '&#34;status&#34;: &#34;same&#34;' in client.get(f'/campaigns/1/wiki/{entry_id}/').text
    # Editing the original changes what the party reads.
    assert (
        client.post(
            f'/materials/{entry_id}/edit',
            data={'version': 1, 'title': 'The guildmaster', 'body': 'Polite', 'category': 'npc'},
        ).status_code
        == 302
    )
    assert shown(1)[:2] == ('The guildmaster', 'Polite')

    # Hide; the party tree can hide too, and returns to the party.
    version = shown(1)[2]
    assert (
        client.post(f'/materials/{entry_id}/revoke/1', data={'version': version}).location
        == f'/campaigns/1/wiki/{entry_id}/'
    )
    assert shown(1) is None
    assert reveal(client, entry_id, party_id=2, version=0).status_code == 302
    hidden = client.post(f'/materials/{entry_id}/revoke/2', data={'version': 1, 'return_to': 'party'})
    assert hidden.location == '/party/2/wiki/' and shown(2) is None

    # The page form (from the party tree) preselects the party and returns there.
    page = client.get(f'/materials/{entry_id}/reveal?party_id=1&return_to=party').text
    assert 'data-selected="1"' in page and 'name="return_to" value="party"' in page
    assert (
        client.post(
            f'/materials/{entry_id}/reveal',
            data={'party_ids': '1', 'version_1': 0, 'mode': 'everything', 'return_to': 'party'},
        ).location
        == '/party/1/wiki/'
    )
    assert (
        client.post(
            f'/materials/{entry_id}/reveal',
            data={'party_ids': '2', 'version_2': 0, 'mode': 'everything', 'return_to': 'https://evil.example'},
        ).location
        == f'/campaigns/1/wiki/{entry_id}/'
    )


def test_party_wiki_hides_revealed_articles_and_has_no_party_versions(setup):
    """Party wiki, Warden: revealed articles have Hide; their text is edited in the module, not here."""
    app, client = setup
    entry_id = create_entry(client)  # SECRET NAME / SECRET BODY
    assert reveal(client, entry_id).status_code == 302
    html = client.get('/party/1/wiki/').text
    assert 'wiki-badge-warden' not in html and '>Original</span>' not in html and 'Party version' not in html
    assert f'/party/1/materials/{entry_id}/version' not in html
    assert f'action="/materials/{entry_id}/revoke/1"' in html and ' Hide</button>' in html
    assert 'data-confirm="Hide this article from the party?' in html and 'confirm(' not in html  # Modal, not confirm().
    # The old party version address opens the article.
    assert client.get(f'/party/1/materials/{entry_id}/version').location.endswith(f'/party/1/materials/{entry_id}')
    assert client.post(f'/party/1/materials/{entry_id}/version', data={'version': 1, 'title': 'X'}).status_code == 302
    with app.app_context():
        assert PartyPresentation.query.filter_by(entry_id=entry_id, party_id=1).one().title == 'SECRET NAME'
    assert client.get(f'/party/3/materials/{entry_id}/version').status_code == 403  # Someone else's party.


def test_hide_from_the_party_page_confirms_with_a_toast_not_an_error(setup):
    """Hide on an Original card returns to the party page with a notice, not an "Error" alert."""
    app, client = setup
    renderable_party_page(app)
    entry_id = create_entry(client)
    assert reveal(client, entry_id, mode='everything').status_code == 302
    page = client.post(
        f'/materials/{entry_id}/revoke/1', data={'version': 1, 'return_to': 'party'}, follow_redirects=True
    ).text
    assert 'class="toast"' in page and 'Hidden from Party 1.' in page
    assert page.count('Hidden from Party 1.') == 1  # Only the toast: no KW_alert("Error", …) popup.
    with app.app_context():
        assert PartyPresentation.query.filter_by(entry_id=entry_id).count() == 0


def test_hiding_an_article_says_hidden(setup):
    app, client = setup
    renderable_party_page(app)
    entry_id = create_entry(client)
    assert reveal(client, entry_id).status_code == 302
    page = client.post(
        f'/materials/{entry_id}/revoke/1', data={'version': 1, 'return_to': 'party'}, follow_redirects=True
    ).text
    assert 'Hidden from Party 1.' in page and 'party version' not in page
    with app.app_context():
        assert PartyPresentation.query.filter_by(entry_id=entry_id).count() == 0


def test_party_cards_take_their_picture_from_what_the_party_reads(setup):
    app, client = setup
    png = (
        'data:image/png;base64,'
        + 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='
    )
    entry_id = create_entry(client, body='Told without a picture')
    assert reveal(client, entry_id).status_code == 302
    assert '/image"' not in client.get('/party/1/wiki/').text
    assert client.get(f'/party/1/materials/{entry_id}/image').status_code == 404
    assert (
        client.post(
            f'/materials/{entry_id}/edit',
            data={'version': 1, 'title': 'SECRET NAME', 'category': 'npc', 'body': f'Seen: ![sketch]({png})'},
        ).status_code
        == 302
    )
    html = client.get('/party/1/wiki/').text
    assert f'src="/party/1/materials/{entry_id}/image"' in html
    image = client.get(f'/party/1/materials/{entry_id}/image')
    assert image.status_code in (200, 302)  # Stored uploads redirect to their (access-checked) file.
    assert client.get(f'/party/2/materials/{entry_id}/image').status_code == 404  # Not shown to party 2.


def test_map_reveal_shows_points_and_paths_progress(setup):
    app, client = setup
    map_id, _ = create_map(client)  # Two rooms joined by one path.
    root = map_entry_id(app, map_id)
    with app.app_context():
        room = db.session.get(PointcrawlMap, map_id).nodes[0].entry.id
    assert reveal(client, room).status_code == 302
    page = client.get(f'/campaigns/1/wiki/{root}/').text
    assert 'Pins revealed: {points} of 2' in page
    assert '&#34;paths&#34;: 0, &#34;points&#34;: 1' in page  # The campaign's party.
    assert 'Also show the map drawing' not in page  # A revealed map shows its current drawing.
    assert 'Reveal map' in page and 'Also reveal its pins' in page


def test_map_projection_filters_geometry_and_nested_maps(setup):
    app, client = setup
    map_id, graph = create_map(client)
    nested_id, _ = create_map(client, title='SECRET NESTED', nodes=0)
    graph['nodes'][0]['nested_map_id'] = nested_id
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    root_id = map_entry_id(app, map_id)
    nested_root = map_entry_id(app, nested_id)
    reveal(client, root_id, title='Known region')
    reveal(client, graph['nodes'][0]['entry_id'], title='Known entrance')
    # Revealing a path alone must not expose its hidden destination.
    reveal(client, graph['edges'][0]['entry_id'], title='Known path')
    login(client, 2)
    response = client.get(f'/party/1/maps/{map_id}/data')
    assert response.status_code == 200
    assert len(response.json['nodes']) == 1
    assert response.json['nodes'][0]['nested_map_id'] is None
    assert response.json['edges'] == []
    hidden = ('SECRET NESTED', 'SECRET ROOM 1', 'SECRET PASSAGE', 'SECRET KEY')  # Not revealed (or not reachable).
    assert not any(text in response.get_data(as_text=True) for text in hidden)
    assert 'version' not in response.json
    assert client.get(f'/party/1/materials/{graph["edges"][0]["entry_id"]}').status_code == 404
    assert client.get(f'/party/1/maps/{nested_id}/data').status_code == 404
    assert client.get(f'/maps/{map_id}/data').status_code == 403
    assert not any(text in client.get(f'/party/1/maps/{map_id}/').get_data(as_text=True) for text in hidden)
    login(client, 1)
    reveal(client, graph['nodes'][1]['entry_id'], title='Known destination')
    reveal(client, nested_root, title='Known dungeon')
    login(client, 2)
    known = client.get(f'/party/1/maps/{map_id}/data').json
    assert len(known['edges']) == 1
    assert known['edges'][0]['path_type'] == 'hidden'  # The party reads the path as it is.
    assert known['nodes'][0]['nested_map_id'] == nested_id
    login(client, 3)
    assert client.get(f'/party/2/maps/{map_id}/data').status_code == 404


def test_geometry_roundtrip_conflicts_and_new_points_private(setup):
    app, client = setup
    map_id, graph = create_map(client)
    reveal(client, map_entry_id(app, map_id), title='Map')
    reveal(client, graph['nodes'][0]['entry_id'], title='Location')
    graph['nodes'][0]['x'] = 999
    graph['nodes'].append(
        {'id': 'new-added', 'number': 3, 'x': 400, 'y': 400, 'title': 'SECRET NEW', 'body': 'SECRET NEW BODY'}
    )
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    assert response.json['version'] > graph['version']
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 409
    login(client, 2)
    public = client.get(f'/party/1/maps/{map_id}/data').json
    assert len(public['nodes']) == 1
    assert public['nodes'][0]['x'] == 999


@pytest.mark.parametrize(
    'mutation', ['foreign_node', 'foreign_edge', 'foreign_map', 'bad_coordinate', 'duplicate_number', 'bad_endpoint']
)
def test_invalid_graph_is_atomic(setup, mutation):
    app, client = setup
    map_id, graph = create_map(client)
    other_id, other = create_map(client)
    original = json.loads(json.dumps(graph))
    if mutation == 'foreign_node':
        graph['nodes'][0]['id'] = other['nodes'][0]['id']
    if mutation == 'foreign_edge':
        graph['edges'][0]['id'] = other['edges'][0]['id']
    if mutation == 'foreign_map':
        graph['nodes'][0]['nested_map_id'] = map_id
    if mutation == 'bad_coordinate':
        graph['nodes'][0]['x'] = float('nan')
    if mutation == 'duplicate_number':
        graph['nodes'][0]['number'] = graph['nodes'][1]['number']
    if mutation == 'bad_endpoint':
        graph['edges'][0]['target'] = 999999
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400
    assert client.get(f'/maps/{map_id}/data').json == original


def test_remove_map_elements_removes_presentations(setup):
    app, client = setup
    map_id, graph = create_map(client)
    edge_entry = graph['edges'][0]['entry_id']
    reveal(client, edge_entry)
    graph['nodes'] = graph['nodes'][:1]
    graph['edges'] = []
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    with app.app_context():
        assert MapEdge.query.count() == 0
        assert MapNode.query.count() == 1
        assert db.session.get(ContentEntry, edge_entry) is None
        assert PartyPresentation.query.filter_by(entry_id=edge_entry).count() == 0


def test_party_deletion_keeps_campaign_originals(setup):
    """A party in no campaign (from before parties lived in campaigns) can still be deleted on its own."""
    app, client = setup
    entry_id = create_entry(client)
    reveal(client, entry_id, party_id=2)
    assert client.post('/party/delete/2').status_code == 200
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id) is not None
        assert db.session.get(Campaign, 1) is not None
        assert PartyPresentation.query.count() == 0
        assert db.session.get(Party, 2) is None


def test_hiding_from_one_party_and_deleting_campaign_removes_materials(setup):
    app, client = setup
    entry_id = create_entry(client)
    reveal(client, entry_id)
    reveal(client, entry_id, party_id=2)
    assert client.post(f'/materials/{entry_id}/revoke/1', data={'version': 1}).status_code == 302
    with app.app_context():  # Hidden from party 1; party 2 still reads it.
        assert [p.party_id for p in PartyPresentation.query.filter_by(entry_id=entry_id)] == [2]
    login(client, 2)
    assert client.get('/party/1/materials/data').json['entries'] == []
    login(client, 1)
    assert client.post('/campaigns/1/delete', data={'version': 1, 'confirm': 'delete'}).status_code == 302
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id) is None
        assert PartyPresentation.query.filter_by(entry_id=entry_id).count() == 0


def test_xss_and_protocols():
    value = str(render_content('<script>alert(1)</script>\njavascript:alert(1) https://example.com/path'))
    assert '<script>' not in value
    assert '<p>' in value
    assert 'href="javascript:' not in value
    assert 'href="https://example.com/path"' in value


def test_csrf_is_required_and_generated_form_works(setup):
    app, client = setup
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post('/campaigns/', data={'name': 'No token'}).status_code == 400
    page = client.get('/campaigns/').get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page).group(1)
    assert client.post('/campaigns/', data={'name': 'With token', 'csrf_token': token}).status_code == 302


def test_socket_notifications_have_no_content(setup, monkeypatch):
    app, client = setup
    from app import socketio

    calls = []
    monkeypatch.setattr(socketio, 'emit', lambda event, payload, **kw: calls.append((event, payload, kw)))
    entry_id = create_entry(client)
    assert not calls
    reveal(client, entry_id)
    assert [sorted(kw['to']) for event, payload, kw in calls] == [['user_1', 'user_2']]  # One message for all.
    assert all(event == 'campaign_content_changed' and payload == {'party_id': 1} for event, payload, kw in calls)


def test_parallel_session_updates_are_rejected(setup):
    app, client = setup
    entry_id = create_entry(client)
    with app.app_context():
        with Session(db.engine) as first, Session(db.engine) as second:
            a = first.get(ContentEntry, entry_id)
            b = second.get(ContentEntry, entry_id)
            a.title = 'First'
            first.commit()
            b.title = 'Second'
            with pytest.raises(StaleDataError):
                second.commit()


def test_templates_and_tools_handoff(setup):
    app, client = setup
    for path in [
        '/campaigns/',
        '/campaigns/1/wiki/',
        '/materials/new',
        '/materials/import',
        '/materials/generate',
        '/tools/',
    ]:
        response = client.get(path)
        assert response.status_code == 200, (path, response.get_data(as_text=True))
    map_id, _ = create_map(client)
    assert (
        client.get(f'/materials/{map_entry_id(app, map_id)}/edit').location == f'/maps/{map_id}/edit'
    )  # A map, not an article.
    assert client.get(f'/maps/{map_id}/edit').status_code == 200
    assert set(client.get('/maps/tables').json) == {'Dungeon', 'Forest', 'Realm', 'NPCGenerator', 'Names'}


def test_delete_location_cleans_paths_and_conflicts_with_old_map_editor(setup):
    app, client = setup
    map_id, graph = create_map(client)
    edge_id = graph['edges'][0]['entry_id']
    reveal(client, edge_id)
    response = client.post(f'/materials/{graph["nodes"][0]["entry_id"]}/delete', data={'version': 1})
    assert response.status_code == 302
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 409
    with app.app_context():
        assert db.session.get(ContentEntry, edge_id) is None
        assert PartyPresentation.query.filter_by(entry_id=edge_id).count() == 0


def test_moving_a_map_to_another_campaigns_module_keeps_published_knowledge(setup):
    app, client = setup
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Other campaign'))
        db.session.commit()
    map_id, graph = create_map(client, campaign_id=2)
    root_id = map_entry_id(app, map_id)
    reveal(client, root_id, party_id=2, title='Known map')
    reveal(client, graph['nodes'][0]['entry_id'], party_id=2, title='Known place')
    assert (
        client.post(
            f'/materials/{root_id}/edit', data={'version': 1, 'title': 'Moved map', 'body': 'Theme', 'module_id': 'c1'}
        ).status_code
        == 302
    )
    with app.app_context():
        assert all(entry.campaign_id == 1 and entry.module.campaign_id == 1 for entry in ContentEntry.query.all())
    login(client, 3)  # Plays in party 2.
    response = client.get(f'/party/2/maps/{map_id}/data')
    assert response.json['title'] == 'Moved map'  # Still revealed; it reads the edited original.
    assert response.json['nodes'][0]['title'] == 'SECRET ROOM 0'


def nested_draft(kind='dungeon'):
    return {
        'kind': kind,
        'body': 'GENERATED PRIVATE INTERIOR',
        'nodes': [
            {'id': 'new-room-1', 'number': 1, 'x': 100, 'y': 100, 'title': 'Entrance'},
            {'id': 'new-room-2', 'number': 2, 'x': 200, 'y': 100, 'title': 'Treasure'},
        ],
        'edges': [
            {
                'id': 'new-path-1',
                'source': 'new-room-1',
                'target': 'new-room-2',
                'title': 'Secret door',
                'path_type': 'hidden',
            }
        ],
    }


@pytest.mark.parametrize('kind', ['dungeon', 'forest'])
@pytest.mark.parametrize('campaign_id', [1])
def test_map_pois_are_children_not_workspace_locations(setup, kind, campaign_id):
    app, client = setup
    standalone = create_entry(client, campaign_id=campaign_id, category='location', title='Standalone')
    response = client.post(
        '/maps/new',
        data={'campaign_id': campaign_id, 'title': 'Root map', 'kind': kind, 'draft': json.dumps(nested_draft(kind))},
    )
    map_id = graph_from_article(client, response.location)['id']
    graph = client.get(f'/maps/{map_id}/data').json
    root_id = map_entry_id(app, map_id)
    workspace = module_url(app, campaign_id)
    html = client.get(workspace).get_data(as_text=True)
    # Maps are listed apart: the map is not in the article tree, its points are articles there.
    assert f'href="/maps/{map_id}/edit"' in html.split('id="module-articles-title"')[0]
    roots = set(map(int, re.findall(r'data-root-entry-id="(\d+)"', html)))
    assert root_id not in roots and standalone in roots
    assert {n['entry_id'] for n in graph['nodes']} <= roots | set(
        map(int, re.findall(r'data-child-entry-id="(\d+)"', html))
    )
    for node in graph['nodes']:
        page = client.get(f'/materials/{node["entry_id"]}/edit').get_data(as_text=True)
        # Being a point on a map is not a parent: the map is named apart, under Organize.
        on_map = re.search(r'<p class="organize-fact"><span>On map</span>.*?</p>', page, re.S)[0]
        assert f'href="/maps/{map_id}/edit"' in on_map
        assert 'Root map' in on_map
        assert f'/materials/{root_id}/edit' not in re.search(r'<nav class="material-parents".*?</nav>', page, re.S)[0]
    # A detached original still exists and becomes standalone, as before.
    removed_id = graph['nodes'].pop()['entry_id']
    graph['edges'] = []
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    html = client.get(workspace).get_data(as_text=True)
    assert f'data-root-entry-id="{removed_id}"' in html


@pytest.mark.parametrize('kind', ['dungeon', 'forest'])
def test_nested_maps_follow_entrance_in_material_hierarchy(setup, kind):
    from app.lib.campaigns import material_hierarchy

    app, client = setup
    map_id, graph = create_map(client)
    graph['nodes'][0]['nested_draft'] = nested_draft(kind)
    saved = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    child_map_id = saved['nodes'][0]['nested_map_id']
    child_id = map_entry_id(app, child_map_id)
    root_id = map_entry_id(app, map_id)
    with app.app_context():
        tree = material_hierarchy(ContentEntry.query.filter_by(owner_id=1, campaign_id=1).all())
        assert [item['entry'].id for item in tree] == [root_id]
        entrance = tree[0]['children'][0]
        assert entrance['entry'].id == saved['nodes'][0]['entry_id']
        assert entrance['number'] == 1
        assert entrance['entry'].id == child_id
        assert [item['entry'].title for item in entrance['children']] == ['Entrance', 'Treasure', 'Secret door']
    html = client.get(module_url(app)).get_data(as_text=True)
    # The module's Maps list has both maps; its article tree has the entrance (an article with its own map).
    maps_section = html.split('id="module-articles-title"')[0]
    assert f'href="/maps/{map_id}/edit"' in maps_section and f'href="/maps/{child_map_id}/edit"' in maps_section
    assert str(root_id) not in re.findall(r'data-root-entry-id="(\d+)"', html)
    assert str(child_id) in re.findall(r'data-(?:root|child)-entry-id="(\d+)"', html)
    child_page = client.get(f'/materials/{child_id}/edit').get_data(as_text=True)  # Text: an article.
    assert f'href="/maps/{child_map_id}/edit"' in child_page  # Its map.
    map_editor = client.get(f'/maps/{child_map_id}/edit').get_data(as_text=True)
    assert 'organize-fact' not in map_editor and 'Map type' not in map_editor  # Maps are just maps.
    assert 'Edit map' in map_editor and 'Save map' in map_editor and 'name="body"' not in map_editor


def test_legacy_hierarchy_cycles_remain_accessible_and_scoped(setup):
    from app.lib.campaigns import material_hierarchy

    app, client = setup
    first, first_graph = create_map(client, nodes=1)
    second, second_graph = create_map(client, nodes=1)
    with app.app_context():
        a, b = db.session.get(PointcrawlMap, first), db.session.get(PointcrawlMap, second)
        a.nodes[0].nested_map = b
        b.nodes[0].nested_map = a
        # Old/externally written geometry can contain cycles. Do not lose all roots.
        db.session.commit()
        entries = ContentEntry.query.filter_by(owner_id=1, campaign_id=1).all()
        tree = material_hierarchy(entries)

        def flattened(items):
            return [entry_id for item in items for entry_id in [item['entry'].id, *flattened(item['children'])]]

        ids = flattened(tree)
        assert set(ids) == {entry.id for entry in entries}
        assert len(ids) <= len(entries) + 1
        # A scope missing a linked map must never pull its private original in.
        scoped = material_hierarchy([a.entry, a.nodes[0].entry])
        assert set(flattened(scoped)) == {a.entry_id, a.nodes[0].entry_id}
    assert client.get(module_url(app)).status_code == 200


@pytest.mark.parametrize('kind', ['dungeon', 'forest'])
def test_generated_nested_map_is_atomic_private_and_not_duplicated(setup, kind):
    app, client = setup
    map_id, graph = create_map(client)
    root_id = map_entry_id(app, map_id)
    graph['nodes'][0]['nested_draft'] = nested_draft(kind)
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200, response.get_data(as_text=True)
    saved = response.json
    nested_id = saved['nodes'][0]['nested_map_id']
    child = client.get(f'/maps/{nested_id}/data').json
    assert child['kind'] == kind
    assert child['title'] == graph['nodes'][0]['title']
    assert len(child['nodes']) == 2
    assert child['edges'][0]['path_type'] == 'hidden'
    assert child['body'] == graph['nodes'][0]['body'] + '\n\nGENERATED PRIVATE INTERIOR'
    assert map_entry_id(app, nested_id) == saved['nodes'][0]['entry_id']
    child_entry_id = map_entry_id(app, nested_id)
    with app.app_context():
        assert db.session.get(ContentEntry, child_entry_id).campaign_id == 1
        assert PointcrawlMap.query.count() == 2
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(saved)}).status_code == 200
    with app.app_context():
        assert PointcrawlMap.query.count() == 2
    assert f'href="/maps/{nested_id}/edit"' in client.get(f'/materials/{child_entry_id}/edit').get_data(as_text=True)
    assert reveal(client, root_id, title='Region').status_code == 302
    assert reveal(client, saved['nodes'][0]['entry_id'], title='Known dungeon').status_code == 302
    public = client.get('/party/1/materials/data').json['entries']
    root = next(item for item in public if item['id'] == root_id)
    assert root['links'] == [{'id': saved['nodes'][0]['entry_id'], 'title': graph['nodes'][0]['title']}]
    assert client.get(f'/party/1/maps/{nested_id}/data').json['nodes'] == []
    assert reveal(client, child_entry_id, version=1).status_code == 302
    public = client.get('/party/1/materials/data').json['entries']
    root = next(item for item in public if item['id'] == root_id)
    assert {'id': child_entry_id, 'title': graph['nodes'][0]['title']} in root['links']
    assert client.get(f'/party/1/maps/{nested_id}/data').json['nodes'] == []


def test_automatic_map_relations_include_existing_locations_and_follow_removal(setup):
    app, client = setup
    map_id, graph = create_map(client)
    root_id = map_entry_id(app, map_id)
    location_id = graph['nodes'][0]['entry_id']
    html = client.get(f'/materials/{location_id}/edit').get_data(as_text=True)
    assert re.search(r'<span>On map</span>.*?href="/maps/%d/edit"' % map_id, html, re.S)  # Its map, automatically.
    with app.app_context():
        from app.lib.campaigns import map_related_ids

        assert location_id in map_related_ids(db.session.get(ContentEntry, root_id))
    graph['nodes'] = graph['nodes'][1:]
    graph['edges'] = []
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    html = client.get(f'/materials/{location_id}/edit').get_data(as_text=True)
    assert '<span>On map</span>' not in html
    with app.app_context():
        assert location_id not in map_related_ids(db.session.get(ContentEntry, root_id))
    assert client.get(f'/materials/{location_id}/edit').status_code == 200


@pytest.mark.parametrize('mutation', ['bad_kind', 'bad_child', 'recursive', 'existing_link'])
def test_invalid_nested_draft_rolls_back_all_new_materials(setup, mutation):
    app, client = setup
    map_id, graph = create_map(client)
    original = json.loads(json.dumps(graph))
    draft = nested_draft()
    graph['nodes'][0]['nested_draft'] = draft
    if mutation == 'bad_kind':
        draft['kind'] = 'realm'
    elif mutation == 'bad_child':
        draft['edges'][0]['target'] = 'missing'
    elif mutation == 'recursive':
        draft['nodes'][0]['nested_draft'] = nested_draft()
    else:
        graph['nodes'][0]['nested_map_id'] = map_id
    with app.app_context():
        before = ContentEntry.query.count()
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400
    assert client.get(f'/maps/{map_id}/data').json == original
    with app.app_context():
        assert PointcrawlMap.query.count() == 1
        assert ContentEntry.query.count() == before


def test_region_and_nested_maps_use_submitted_campaign_over_url_default(setup):
    app, client = setup
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Other campaign'))
        db.session.commit()
    draft = {
        'nodes': [
            {'id': 'new-forest', 'number': 1, 'x': 0, 'y': 0, 'title': 'Forest', 'nested_draft': nested_draft('forest')}
        ],
        'edges': [],
    }
    response = client.post(
        '/maps/new?campaign_id=1',
        data={'campaign_id': '2', 'title': 'Other region', 'kind': 'realm', 'draft': json.dumps(draft)},
    )
    assert response.status_code == 302
    with app.app_context():
        assert PointcrawlMap.query.count() == 2
        assert all(entry.campaign_id == 2 and entry.module.campaign_id == 2 for entry in ContentEntry.query.all())


def test_delete_campaign_removes_nested_maps_and_its_parties_but_keeps_external_materials(setup, monkeypatch):
    app, client = setup
    map_id, graph = create_map(client)
    graph['drawing'] = drawing()
    graph['nodes'][0]['nested_draft'] = nested_draft()
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    nested_id = response.json['nodes'][0]['nested_map_id']
    root_id = map_entry_id(app, map_id)
    child_id = map_entry_id(app, nested_id)
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Keep campaign'))
        db.session.commit()
    standalone_id = create_entry(client, campaign_id=2, title='Keep standalone')
    other_id, other_graph = create_map(client, campaign_id=2, title='Keep map')
    other_entry_id = map_entry_id(app, other_id)
    with app.app_context():
        doomed_ids = [entry.id for entry in ContentEntry.query.filter_by(campaign_id=1)]
        for entry_id in doomed_ids:
            entry = db.session.get(ContentEntry, entry_id)
            entry.presentations.append(PartyPresentation(party_id=1, title='Known', body='Known body'))
        db.session.add_all(
            [
                ContentLink(source_id=standalone_id, target_id=root_id),
                ContentLink(source_id=root_id, target_id=other_entry_id),
                ContentLink(source_id=standalone_id, target_id=other_entry_id),
            ]
        )
        db.session.commit()
    from app import socketio

    notifications = []
    monkeypatch.setattr(socketio, 'emit', lambda event, payload, **kw: notifications.append((event, payload, kw)))
    preview = client.post('/campaigns/1/delete', data={'version': 1})
    assert preview.status_code == 200
    assert 'Delete campaign?' in preview.get_data(as_text=True)
    assert 'Cancel' in preview.get_data(as_text=True)
    assert client.get(f'/maps/{map_id}/data').status_code == 200
    assert client.post('/campaigns/1/delete', data={'version': 1, 'confirm': 'delete'}).status_code == 302
    with app.app_context():
        assert db.session.get(Campaign, 1) is None
        assert db.session.get(Campaign, 2) is not None
        assert ContentEntry.query.filter(ContentEntry.id.in_(doomed_ids)).count() == 0
        assert PartyPresentation.query.filter(PartyPresentation.entry_id.in_(doomed_ids)).count() == 0
        # The campaign's parties go with it; their characters are kept and leave them.
        assert Party.query.filter_by(campaign_id=1).count() == 0
        assert db.session.get(Character, 1).party_id is None
        assert PointcrawlMap.query.count() == 1
        assert MapNode.query.count() == len(other_graph['nodes'])
        assert MapEdge.query.count() == len(other_graph['edges'])
        assert db.session.get(ContentEntry, standalone_id) is not None
        assert db.session.get(ContentEntry, other_entry_id) is not None
        assert [(link.source_id, link.target_id) for link in ContentLink.query.all()] == [
            (standalone_id, other_entry_id)
        ]
        assert {party.id for party in Party.query} == {2, 3}  # The party in no campaign and the other Warden's.
        assert Character.query.count() == 2
    # Deleted parties are not notified; nobody else was shown anything from this campaign.
    assert {payload['party_id'] for event, payload, kw in notifications} == set()
    assert all(event == 'campaign_content_changed' for event, payload, kw in notifications)
    assert client.get(f'/maps/{map_id}/data').status_code == 404
    assert client.get(f'/maps/{nested_id}/data').status_code == 404
    assert client.get(f'/materials/{child_id}/edit').status_code == 404
    login(client, 2)
    assert client.get('/party/1/materials/data').status_code == 404  # The party went with its campaign.


def test_delete_campaign_checks_owner_and_version_before_removing_contents(setup):
    app, client = setup
    map_id, graph = create_map(client)
    login(client, 2)
    assert client.post('/campaigns/1/delete', data={'version': 1}).status_code == 403
    login(client, 1)
    assert client.post('/campaigns/1/delete', data={'version': 0, 'confirm': 'delete'}).status_code == 409
    assert client.get(f'/maps/{map_id}/data').json == graph
    assert client.get('/campaigns/1/wiki/').status_code == 200


def test_rich_descriptions_preserve_formatting_and_follow_the_original(setup):
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    rich = RICH_PREFIX + '<h2>Clues</h2><p><strong>Secret</strong> <em>history</em></p><ul><li>Door</li></ul>'
    entry_id = create_entry(client, body=rich)
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id).body == rich
    assert reveal(client, entry_id).status_code == 302
    login(client, 2)
    page = client.get(f'/party/1/materials/{entry_id}').get_data(as_text=True)
    assert '<strong>Secret</strong>' in page and '<em>history</em>' in page and '<!--kw-rich-text' not in page
    login(client, 1)
    assert (
        client.post(
            f'/materials/{entry_id}/edit',
            data={
                'version': 1,
                'title': 'Private',
                'body': RICH_PREFIX + '<p><strong>Known clue</strong></p>',
                'category': 'npc',
                'campaign_id': 1,
            },
        ).status_code
        == 302
    )
    login(client, 2)
    page = client.get(f'/party/1/materials/{entry_id}').get_data(as_text=True)
    assert '<strong>Known clue</strong>' in page and '<em>history</em>' not in page  # Edits reach the party.


def test_rich_images_are_stored_and_published_with_the_description(setup):
    import base64
    import io
    from PIL import Image
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(buffer, format='PNG')
    src = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()
    body = RICH_PREFIX + f'<p>Map legend</p><p><img src="{src}" alt="Red token"></p>'
    entry_id = create_entry(client, body=body)
    assert client.get('/party/1/materials/data').json['entries'] == []
    with app.app_context():
        stored = db.session.get(ContentEntry, entry_id).body
    assert reveal(client, entry_id, body=stored).status_code == 302
    page = client.get(f'/party/1/materials/{entry_id}').get_data(as_text=True)
    optimized = re.search(r'src="([^"]+)"', stored).group(1)
    assert optimized.startswith('/material-images/1/')
    assert 'data:image/' not in stored
    assert client.get(optimized).mimetype == 'image/webp'
    assert f'src="{optimized}"' in page
    assert 'alt="Red token"' in page
    invalid = RICH_PREFIX + '<p><img src="data:image/png;base64,bm90YW5pbWFnZQ=="></p>'
    assert (
        client.post(
            f'/materials/{entry_id}/edit',
            data={'version': 1, 'title': 'Bad', 'body': invalid, 'category': 'npc', 'campaign_id': 1},
        ).status_code
        == 400
    )
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id).body == stored


def test_rich_html_sanitization_and_literal_legacy_text(setup):
    from app.lib.rich_content import RICH_PREFIX, content_excerpt

    app, client = setup
    malicious = (
        RICH_PREFIX
        + '<p style="position:fixed" onclick="evil()"><strong>Safe</strong><script>evil()</script><a href="javascript:evil()">bad</a></p>'
    )
    entry_id = create_entry(client, body=malicious)
    with app.app_context():
        body = db.session.get(ContentEntry, entry_id).body
        assert '<strong>Safe</strong>' in body
        assert 'onclick' not in body and 'style=' not in body and '<script' not in body
        assert 'javascript:' not in body
    assert '<strong>literal</strong><br>' in str(render_content('<strong>literal</strong>\nnext'))
    assert content_excerpt(RICH_PREFIX + '<p>First</p><p><strong>Second</strong></p>', 8) == 'First Se'
    unsafe_image = RICH_PREFIX + '<img src="javascript:alert(1)">'
    assert (
        client.post('/materials/new', data={'title': 'Bad image', 'category': 'note', 'body': unsafe_image}).status_code
        == 400
    )


def test_rich_map_notes_locations_and_paths_roundtrip(setup):
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    rich = RICH_PREFIX + '<p><em>Formatted description</em></p>'
    draft = nested_draft()
    draft['nodes'][0]['body'] = rich
    draft['edges'][0]['body'] = rich
    response = client.post(
        '/maps/new',
        data={'campaign_id': 1, 'kind': 'dungeon', 'title': 'Rich map', 'body': rich, 'draft': json.dumps(draft)},
    )
    assert response.status_code == 302
    map_id = graph_from_article(client, response.location)['id']
    graph = client.get(f'/maps/{map_id}/data').json
    assert graph['body'] == ''  # A map has no text of its own; its points and paths do.
    assert graph['nodes'][0]['body'] == rich
    assert graph['edges'][0]['body'] == rich


@pytest.mark.parametrize('rich', [False, True])
def test_description_text_limit_is_independent_of_image_budget(setup, rich):
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    body = 'x' * 50001
    if rich:
        body = RICH_PREFIX + '<p>' + body + '</p>'
    assert (
        client.post('/materials/new', data={'title': 'Too long', 'category': 'note', 'body': body}).status_code == 400
    )
    with app.app_context():
        assert ContentEntry.query.count() == 0


def test_remote_description_images_roundtrip_without_embedding(setup):
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    body = RICH_PREFIX + '<p><img src="https://example.com/image?id=1&amp;size=large" alt="Map"></p>'
    entry_id = create_entry(client, body=body)
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id).body == body
    assert reveal(client, entry_id, body=body).status_code == 302
    page = client.get(f'/party/1/materials/{entry_id}').get_data(as_text=True)
    assert 'src="https://example.com/image?id=1&amp;size=large"' in page


@pytest.mark.parametrize(
    'url',
    [
        'javascript:alert(1)',
        '//example.com/a.png',
        'file:///tmp/a.png',
        'data:image/svg+xml;base64,PHN2Zz4=',
        'https://user:pass@example.com/a.png',
        'https://',
        'https://example.com/white space.png',
    ],
)
def test_description_rejects_unsafe_image_urls(setup, url):
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    response = client.post(
        '/materials/new', data={'title': 'Bad URL', 'category': 'note', 'body': RICH_PREFIX + f'<img src="{url}">'}
    )
    assert response.status_code == 400
    with app.app_context():
        assert ContentEntry.query.count() == 0


def test_uploaded_description_images_are_resized_stripped_and_stable(setup):
    import base64
    import io
    from PIL import Image
    from app.lib.rich_content import RICH_PREFIX, optimize_image

    app, client = setup
    original = Image.new('RGB', (2400, 1200), 'orange')
    exif = Image.Exif()
    exif[274] = 6  # Rotate to portrait before resizing.
    exif[270] = 'Private camera metadata'
    buffer = io.BytesIO()
    original.save(buffer, format='JPEG', exif=exif)
    body = RICH_PREFIX + '<img src="data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode() + '">'
    entry_id = create_entry(client, body=body)
    with app.app_context():
        stored = db.session.get(ContentEntry, entry_id).body
    image_url = re.search(r'src="([^"]+)"', stored).group(1)
    data = client.get(image_url).data
    encoded = 'data:image/webp;base64,' + base64.b64encode(data).decode()
    assert optimize_image(encoded) == encoded  # No repeated lossy encoding.
    assert len(data) < len(buffer.getvalue())
    assert len(data) <= 500 * 1024
    with Image.open(io.BytesIO(data)) as result:
        assert result.format == 'WEBP'
        assert result.size == (800, 1600)
        assert not result.getexif()
        assert not result.info.get('xmp')


def test_description_image_transparency_and_animation_policy(setup):
    import base64
    import io
    from PIL import Image
    from app.lib.rich_content import optimize_image

    app, _ = setup
    for format in ('PNG', 'GIF'):
        buffer = io.BytesIO()
        image = Image.new('RGBA', (20, 20), (255, 0, 0, 0))
        image.putpixel((10, 10), (255, 0, 0, 255))
        kwargs = {'save_all': True, 'append_images': [Image.new('RGBA', (20, 20), 'blue')]} if format == 'GIF' else {}
        image.save(buffer, format=format, **kwargs)
        with app.app_context():
            url = optimize_image(f'data:image/{format.lower()};base64,' + base64.b64encode(buffer.getvalue()).decode())
        with Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))) as result:
            assert not getattr(result, 'is_animated', False)
            assert result.convert('RGBA').getpixel((0, 0))[3] == 0
            assert result.convert('RGBA').getpixel((10, 10))[3] == 255


def test_description_high_detail_image_stays_within_storage_budget(setup):
    import base64
    import io
    from PIL import Image
    from app.lib.rich_content import optimize_image

    app, _ = setup
    buffer = io.BytesIO()
    Image.effect_noise((1600, 1600), 100).convert('RGB').save(buffer, format='JPEG', quality=75)
    assert 500 * 1024 < buffer.tell() <= 2 * 1024 * 1024
    with app.app_context():
        url = optimize_image('data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode())
    assert len(base64.b64decode(url.split(',', 1)[1])) <= 500 * 1024


def description_image(client):
    import base64
    import io
    from PIL import Image
    from app.lib.rich_content import RICH_PREFIX

    buffer = io.BytesIO()
    Image.new('RGB', (20, 20), 'red').save(buffer, format='PNG')
    return RICH_PREFIX + '<img src="data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode() + '">'


def test_material_files_keep_publication_access_and_references(setup):
    from pathlib import Path

    app, client = setup
    entry_id = create_entry(client, body=description_image(client))
    with app.app_context():
        stored = db.session.get(ContentEntry, entry_id).body
    url = re.search(r'src="([^"]+)"', stored).group(1)
    assert client.get(url).status_code == 200
    assert client.get(url).headers['Cache-Control'] == 'private, no-store'
    assert len(list(Path(app.config['MATERIAL_IMAGE_UPLOAD_FOLDER']).rglob('*.webp'))) == 1
    login(client, 2)
    assert client.get(url).status_code == 404
    assert (
        client.post('/materials/new', data={'category': 'note', 'title': 'Stolen', 'body': stored}).status_code == 400
    )
    login(client, 1)
    assert reveal(client, entry_id).status_code == 302
    login(client, 2)
    assert client.get(url).status_code == 200
    login(client, 3)  # A different party cannot see the image.
    assert client.get(url).status_code == 404
    login(client, 1)
    assert client.post(f'/materials/{entry_id}/revoke/1', data={'version': 1}).status_code == 302
    login(client, 2)
    assert client.get(url).status_code == 404  # Hidden again.
    login(client, 1)
    assert reveal(client, entry_id).status_code == 302
    assert (
        client.post(
            f'/materials/{entry_id}/edit',
            data={'version': 1, 'title': 'Changed', 'body': '', 'category': 'npc', 'campaign_id': 1},
        ).status_code
        == 302
    )
    login(client, 2)
    assert client.get(url).status_code == 404  # The party reads the edited article, without the image.
    login(client, 1)
    assert client.get(url).status_code == 404
    assert client.post('/campaigns/1/delete', data={'version': 1, 'confirm': 'delete'}).status_code == 302
    assert client.get(url).status_code == 404
    assert not list(Path(app.config['MATERIAL_IMAGE_UPLOAD_FOLDER']).rglob('*.webp'))


def test_material_image_files_are_removed_when_flushed_request_rolls_back(setup):
    from pathlib import Path

    app, client = setup
    # New map flushes its root before validating the rest of the graph.
    response = client.post(
        '/maps/new',
        data={
            'campaign_id': 1,
            'title': 'Invalid map',
            'kind': 'dungeon',
            'body': description_image(client),
            'draft': '{invalid json',
        },
    )
    assert response.status_code == 400
    with app.app_context():
        assert ContentEntry.query.count() == 0
    assert not list(Path(app.config['MATERIAL_IMAGE_UPLOAD_FOLDER']).rglob('*.webp'))


def test_existing_embedded_descriptions_can_be_migrated_to_files(setup):
    from sqlalchemy import update
    from app.lib.rich_content import RICH_PREFIX

    app, client = setup
    entry_id = create_entry(client)
    legacy = description_image(client)
    with app.app_context():
        # Bypass the ORM hook to simulate data written before filesystem storage.
        db.session.execute(update(ContentEntry).where(ContentEntry.id == entry_id).values(body=legacy))
        db.session.commit()
    result = app.test_cli_runner().invoke(args=['campaigns', 'migrate-images'])
    assert result.exit_code == 0, result.output
    assert 'Migrated 1 descriptions' in result.output
    with app.app_context():
        body = db.session.get(ContentEntry, entry_id).body
    assert body.startswith(RICH_PREFIX)
    assert 'data:image/' not in body
    assert client.get(re.search(r'src="([^"]+)"', body).group(1)).status_code == 200
    repeat = app.test_cli_runner().invoke(args=['campaigns', 'migrate-images'])
    assert repeat.exit_code == 0
    assert 'Migrated 0 descriptions' in repeat.output


def deletion_preview(client, entry_ids, campaign_id=1, versions=None):
    versions = versions or {}
    response = client.post(
        '/materials/bulk-delete',
        data={
            'campaign_id': campaign_id,
            'entry_ids': [str(entry_id) for entry_id in entry_ids],
            **{f'version_{entry_id}': versions.get(entry_id, 1) for entry_id in entry_ids},
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    html = response.get_data(as_text=True)
    return re.search(r'name="deletion_token" value="([^"]+)"', html)[1], {
        int(value) for value in re.findall(r'data-delete-entry-id="(\d+)"', html)
    }


@pytest.mark.parametrize('kind', ['dungeon', 'forest'])
def test_delete_map_removes_nested_contents_and_publications(setup, kind):
    app, client = setup
    map_id, graph = create_map(client)
    graph['nodes'][0]['nested_draft'] = nested_draft(kind)
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    root_id = map_entry_id(app, map_id)
    keep_id = create_entry(client, title='Keep unrelated')
    with app.app_context():
        doomed = [entry.id for entry in ContentEntry.query.filter(ContentEntry.id != keep_id)]
        for entry_id in doomed:
            db.session.add(
                PartyPresentation(entry=db.session.get(ContentEntry, entry_id), party_id=1, title='Known', body='')
            )
        db.session.commit()
    assert client.post(f'/materials/{root_id}/delete', data={'version': 1}).status_code == 302
    with app.app_context():
        assert [e.id for e in ContentEntry.query.all()] == [keep_id]
        assert PointcrawlMap.query.count() == MapNode.query.count() == MapEdge.query.count() == 0
        assert PartyPresentation.query.count() == 0
        assert Campaign.query.count() == 1
        assert Party.query.count() == 3
        assert Character.query.count() == 2


def test_bulk_delete_preview_then_atomic_scoped_delete(setup, monkeypatch):
    from app import socketio
    from app.models import PartyMap

    app, client = setup
    first = create_entry(client, title='Trap')
    second = create_entry(client, title='Lore')
    keep = create_entry(client, title='Campaign material')
    reveal(client, first)
    with app.app_context():
        db.session.add(PartyMap(party_id=1, drawing=drawing()))
        db.session.add(ContentLink(source_id=keep, target_id=first))
        db.session.commit()
    notifications = []
    monkeypatch.setattr(socketio, 'emit', lambda event, payload, **kw: notifications.append(payload))
    token, listed = deletion_preview(client, [first, second], campaign_id=1)
    assert listed == {first, second}
    with app.app_context():
        assert ContentEntry.query.count() == 3  # Preview is read-only.
    response = client.post('/materials/bulk-delete', data={'deletion_token': token})
    assert response.status_code == 302 and re.search(
        r'/campaigns/1/modules/\d+/$', response.location
    )  # Back to the module.
    with app.app_context():
        assert [entry.id for entry in ContentEntry.query.all()] == [keep]
        assert PartyPresentation.query.count() == ContentLink.query.count() == 0
        assert db.session.get(PartyMap, 1).drawing == drawing()
        assert Campaign.query.count() == 1 and Party.query.count() == 3
    assert notifications and {payload['party_id'] for payload in notifications} == {1}


def test_bulk_delete_map_preview_includes_all_descendants_and_paths(setup):
    app, client = setup
    map_id, graph = create_map(client)
    graph['nodes'][0]['nested_draft'] = nested_draft('forest')
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    root_id = map_entry_id(app, map_id)
    token, listed = deletion_preview(
        client, [root_id, graph['nodes'][0]['entry_id']], versions={graph['nodes'][0]['entry_id']: 2}
    )
    with app.app_context():
        assert listed == {entry.id for entry in ContentEntry.query.all()}
    assert client.post('/materials/bulk-delete', data={'deletion_token': token}).status_code == 302
    with app.app_context():
        assert ContentEntry.query.count() == PointcrawlMap.query.count() == 0


def test_pin_an_existing_article_on_any_map(setup):
    """#614: a pin can be one of the campaign's articles, on any map; the article is not copied."""
    from html import unescape as html_unescape

    app, client = setup
    npc = create_entry(client, title='Old Mara')
    path_article = create_entry(client, title='Not pinnable', category='path')
    map_id, graph = create_map(client)
    page = client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    articles = json.loads(html_unescape(re.search(r'data-hex-articles="([^"]+)"', page)[1]))
    assert {'id': npc, 'title': 'Old Mara', 'category': 'npc'} in articles and 'Pin an article' in page
    assert path_article not in {item['id'] for item in articles}
    graph['nodes'].append(
        {
            'id': 'new-mara',
            'entry_id': npc,
            'number': 3,
            'x': 40,
            'y': 40,
            'title': 'Old Mara',
            'body': '',
            'category': 'npc',
        }
    )
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    with app.app_context():
        assert ContentEntry.query.filter_by(title='Old Mara').count() == 1  # Linked, not copied.
        assert {node.entry_id for node in db.session.get(PointcrawlMap, map_id).nodes} >= {npc}
    # A path, a map, or another campaign's article: refused.
    graph = client.get(f'/maps/{map_id}/data').json
    graph['nodes'].append(
        {
            'id': 'new-path',
            'entry_id': path_article,
            'number': 4,
            'x': 0,
            'y': 0,
            'title': 'x',
            'body': '',
            'category': 'path',
        }
    )
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400


def test_delete_a_map_alone_keeps_its_articles(setup):
    """#613: delete a map to replace it, without deleting its articles. Its pins' notes go with it."""
    from app.lib.campaigns import set_world_map, world_map

    app, client = setup
    map_id, graph = create_map(client)
    graph['nodes'].append(
        {'id': 'new-pin', 'number': 3, 'x': 5, 'y': 5, 'title': 'Pin note', 'body': '', 'category': 'map_note'}
    )
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    root_id = map_entry_id(app, map_id)
    with app.app_context():
        set_world_map(db.session.get(Campaign, 1), db.session.get(PointcrawlMap, map_id))
        db.session.commit()
        kept = {
            e.id for e in ContentEntry.query.filter(ContentEntry.category != 'map_note', ContentEntry.id != root_id)
        }
        version = db.session.get(ContentEntry, root_id).version
    assert 'Only the map: keep its articles' in client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    response = client.post(
        '/materials/bulk-delete',
        data={'campaign_id': 1, 'entry_ids': str(root_id), f'version_{root_id}': version, 'keep_articles': '1'},
    )
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and 'Its articles are kept' in html
    token = re.search(r'name="deletion_token" value="([^"]+)"', html)[1]
    with app.app_context():
        assert ContentEntry.query.count() == len(kept) + 2  # The preview changes nothing.
    assert client.post('/materials/bulk-delete', data={'deletion_token': token}).status_code == 302
    with app.app_context():
        assert {e.id for e in ContentEntry.query.all()} == kept  # The rooms and the passage stay.
        assert PointcrawlMap.query.count() == MapNode.query.count() == MapEdge.query.count() == 0
        assert world_map(db.session.get(Campaign, 1)) is None  # A new one can be made.
    for entry_id in kept:  # Editable and readable without their map.
        assert client.get(f'/materials/{entry_id}/edit').status_code == 200
        assert client.get(f'/campaigns/1/wiki/{entry_id}/').status_code == 200
    # Several materials at once can't be deleted "map alone".
    first, second = create_entry(client, title='One'), create_entry(client, title='Two')
    assert (
        client.post(
            '/materials/bulk-delete',
            data={
                'campaign_id': 1,
                'entry_ids': [str(first), str(second)],
                f'version_{first}': 1,
                f'version_{second}': 1,
                'keep_articles': '1',
            },
        ).status_code
        == 400
    )


def test_delete_a_map_alone_keeps_an_article_with_text(setup):
    """An article with text and a map (a generated realm) keeps its text when its map is deleted alone (#613)."""
    app, client = setup
    map_id, _ = create_map(client)
    root_id = map_entry_id(app, map_id)
    with app.app_context():
        entry = db.session.get(ContentEntry, root_id)
        entry.body = 'The realm itself.'
        db.session.commit()
        version = entry.version
    html = client.post(
        '/materials/bulk-delete',
        data={'campaign_id': 1, 'entry_ids': str(root_id), f'version_{root_id}': version, 'keep_articles': '1'},
    ).get_data(as_text=True)
    token = re.search(r'name="deletion_token" value="([^"]+)"', html)[1]
    assert client.post('/materials/bulk-delete', data={'deletion_token': token}).status_code == 302
    with app.app_context():
        entry = db.session.get(ContentEntry, root_id)
        assert entry.body == 'The realm itself.' and entry.pointcrawl is None
        assert PointcrawlMap.query.count() == 0


@pytest.mark.parametrize('change', ['material', 'geometry', 'descendant', 'tampered', 'owner'])
def test_bulk_delete_rejects_changed_preview_without_partial_deletion(setup, change):
    app, client = setup
    map_id, graph = create_map(client)
    root_id = map_entry_id(app, map_id)
    token, _ = deletion_preview(client, [root_id])
    if change in ('material', 'descendant'):
        with app.app_context():
            entry_id = root_id if change == 'material' else graph['nodes'][0]['entry_id']
            db.session.get(ContentEntry, entry_id).title = 'Changed since preview'
            db.session.commit()
    elif change == 'geometry':
        graph['nodes'].append({'id': 'new-after-preview', 'number': 3, 'x': 10, 'y': 20, 'title': 'New room'})
        assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    elif change == 'tampered':
        token = 'changed' + token
    else:
        login(client, 2)
    result = client.post('/materials/bulk-delete', data={'deletion_token': token})
    assert result.status_code == (403 if change == 'owner' else 409)
    with app.app_context():
        assert db.session.get(ContentEntry, root_id) is not None
        assert db.session.get(ContentEntry, graph['nodes'][0]['entry_id']) is not None
        assert PointcrawlMap.query.count() == 1


def test_bulk_delete_validates_selection_scope_versions_and_csrf(setup):
    app, client = setup
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Other campaign'))
        db.session.commit()
    entry_id = create_entry(client)
    unfiled = create_entry(client, campaign_id=2)  # Another campaign.
    data = {'entry_ids': [entry_id, unfiled], f'version_{entry_id}': 1, f'version_{unfiled}': 1}
    assert client.post('/materials/bulk-delete', data=data).status_code == 409
    assert client.post('/materials/bulk-delete', data={'campaign_id': 1}).status_code == 400
    data = {'campaign_id': 1, 'entry_ids': [entry_id], f'version_{entry_id}': 0}
    assert client.post('/materials/bulk-delete', data=data).status_code == 409
    login(client, 2)
    data[f'version_{entry_id}'] = 1
    assert client.post('/materials/bulk-delete', data=data).status_code == 403
    login(client, 1)
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post('/materials/bulk-delete', data=data).status_code == 400
    with app.app_context():
        assert ContentEntry.query.count() == 2


def test_deleting_article_with_map_removes_entrance_and_invalidates_parent_editor(setup):
    app, client = setup
    parent_id, graph = create_map(client)
    graph['nodes'][0]['nested_draft'] = nested_draft()
    saved = client.post(f'/maps/{parent_id}/data', data={'graph': json.dumps(graph)}).json
    nested_id = saved['nodes'][0]['nested_map_id']
    root_id = map_entry_id(app, nested_id)
    token, _ = deletion_preview(client, [root_id], versions={root_id: saved['nodes'][0]['entry_version']})
    assert client.post('/materials/bulk-delete', data={'deletion_token': token}).status_code == 302
    parent = client.get(f'/maps/{parent_id}/data').json
    assert [node['entry_id'] for node in parent['nodes']] == [saved['nodes'][1]['entry_id']]
    assert parent['edges'] == []
    assert parent['nodes'][0]['nested_map_id'] is None
    assert parent['version'] > saved['version']
    assert client.post(f'/maps/{parent_id}/data', data={'graph': json.dumps(saved)}).status_code == 409
    with app.app_context():
        assert PointcrawlMap.query.count() == 1
        assert ContentEntry.query.count() == 2


def test_bulk_delete_handles_cycles_without_following_arbitrary_links(setup):
    app, client = setup
    first, _ = create_map(client, nodes=1)
    second, _ = create_map(client, nodes=1)
    keep = create_entry(client)
    with app.app_context():
        a, b = db.session.get(PointcrawlMap, first), db.session.get(PointcrawlMap, second)
        a.nodes[0].nested_map = b
        b.nodes[0].nested_map = a
        root_id = a.entry_id
        db.session.add(ContentLink(source_id=root_id, target_id=keep))
        db.session.commit()
    token, listed = deletion_preview(client, [root_id])
    assert len(listed) == 4 and keep not in listed
    assert client.post('/materials/bulk-delete', data={'deletion_token': token}).status_code == 302
    with app.app_context():
        assert [entry.id for entry in ContentEntry.query.all()] == [keep]
        assert PointcrawlMap.query.count() == MapNode.query.count() == 0


def test_bulk_delete_location_cleans_connected_paths_and_updates_surviving_map(setup):
    app, client = setup
    map_id, graph = create_map(client)
    location_id = graph['nodes'][0]['entry_id']
    token, listed = deletion_preview(client, [location_id])
    assert listed == {location_id, graph['edges'][0]['entry_id']}
    assert client.post('/materials/bulk-delete', data={'deletion_token': token}).status_code == 302
    saved = client.get(f'/maps/{map_id}/data').json
    assert len(saved['nodes']) == 1 and saved['edges'] == []
    assert saved['version'] > graph['version']
    with app.app_context():
        assert ContentEntry.query.count() == 2


def test_markdown_article_publication_preserves_source_and_safe_rendering(setup):
    app, client = setup
    body = '## A clue\n\n**Bold** and *italic*, ~~gone~~, `code`.\n\n- One\n- Two\n\n> Whisper\n\n| A | B |\n| - | - |\n| 1 | 2 |'
    entry_id = create_entry(client, body=body)
    with app.app_context():
        assert db.session.get(ContentEntry, entry_id).body == body
    assert reveal(client, entry_id, body=body).status_code == 302
    login(client, 2)
    page = client.get(f'/party/1/materials/{entry_id}').text
    for tag in (
        '<h2 id="kw-h-a-clue">A clue</h2>',
        '<strong>Bold</strong>',
        '<em>italic</em>',
        '<del>gone</del>',
        '<code>code</code>',
        '<ul>',
        '<blockquote>',
        '<table>',
    ):
        assert tag in page


def test_markdown_images_use_existing_private_storage_and_access_checks(setup):
    app, client = setup
    body = 'A token\n\n![Token](' + re.search(r'src="([^"]+)"', description_image(client))[1] + ')'
    entry_id = create_entry(client, body=body)
    with app.app_context():
        saved = db.session.get(ContentEntry, entry_id).body
    assert saved.startswith('A token\n\n![Token](/material-images/1/')
    assert 'data:image/' not in saved
    url = re.search(r'\]\(([^)]+)\)', saved)[1]
    assert client.get(url).status_code == 200
    login(client, 2)
    assert client.get(url).status_code == 404


@pytest.mark.parametrize('category', ['bestiary', 'note', 'culture', 'custom'])
def test_new_article_categories_are_created_in_a_module(setup, category):
    app, client = setup
    response = client.post(
        '/materials/new',
        data={'category': category, 'campaign_id': 1, 'title': '**Known** article', 'body': 'A *public* description'},
    )
    assert response.status_code == 302
    with app.app_context():
        entry = ContentEntry.query.one()
        assert entry.campaign_id == 1 and entry.module.campaign_id == 1 and entry.category == category
        assert entry.body == 'A *public* description' and not entry.presentations


@pytest.mark.parametrize('category', ['item', 'relic', 'spellbook'])
def test_items_are_not_articles(setup, category):
    """#476: items, relics and spellbooks are a module's items, not article types."""
    app, client = setup
    response = client.post('/materials/new', data={'category': category, 'campaign_id': 1, 'title': 'Bell', 'body': ''})
    assert response.status_code == 400
    page = client.get('/materials/new?campaign_id=1').get_data(as_text=True)
    assert f'value="{category}"' not in page and f'"value": "{category}"' not in page  # Not in the type picker.


def test_map_inline_card_edits_are_private_and_version_checked(setup):
    app, client = setup
    map_id, graph = create_map(client)
    edge = graph['edges'][0]
    assert reveal(client, edge['entry_id']).status_code == 302
    edge.update(content_changed=True, title='Secret tunnel', body='**Locked** gate', path_type='standard')
    response = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    assert response.status_code == 200
    saved = response.json
    assert saved['edges'][0]['body'] == '**Locked** gate'
    assert saved['edges'][0]['path_type'] == 'standard'
    with app.app_context():  # Edits on the map card reach the party too.
        row = PartyPresentation.query.filter_by(entry_id=edge['entry_id']).one()
        assert (row.title, row.body, row.path_type) == ('Secret tunnel', '**Locked** gate', 'standard')
    saved['edges'][0].update(content_changed=True, entry_version=edge['entry_version'], body='Stale')
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(saved)}).status_code == 409
    assert client.get(f'/maps/{map_id}/data').json['edges'][0]['body'] == '**Locked** gate'


def test_party_tree_uses_published_fields_and_promotes_children_of_hidden_parents(setup):
    app, client = setup
    parent = create_entry(client)
    child = create_entry(client)
    hidden = create_entry(client)
    orphan = create_entry(client)
    with app.app_context():
        db.session.get(ContentEntry, child).parent_id = parent
        db.session.get(ContentEntry, orphan).parent_id = hidden
        db.session.commit()
    with app.app_context():
        for entry_id, title in [
            (parent, 'Published parent'),
            (child, 'Published child'),
            (orphan, 'Published orphan'),
            (hidden, 'Never shown'),
        ]:
            db.session.get(ContentEntry, entry_id).title = title
        db.session.commit()
    for entry_id in (parent, child, orphan):
        assert reveal(client, entry_id).status_code == 302
    login(client, 2)
    html = client.get('/party/1/wiki/').get_data(as_text=True)
    assert f'href="/party/1/materials/{parent}"' in html
    assert 'Published parent' in html and 'Published child' in html and 'Published orphan' in html
    assert 'Never shown' not in html
    assert f'/party/1/materials/{hidden}' not in html
    assert 'campaign-card' not in html  # Players never see the Warden's campaigns.
    assert 'wiki-badge-warden' not in html  # Nor the Warden's Original / Party version labels.
    assert client.get(f'/party/1/materials/{child}/preview').status_code == 200
    assert client.get(f'/party/1/materials/{hidden}/preview').status_code == 404


def renderable_party_page(app):
    """The party page renders character sheets, which need these columns."""
    with app.app_context():
        for character in Character.query.all():
            character.owner_username = f'user{character.owner}'
            character.url_name = f'player{character.id}'
            character.items = '[]'
            character.containers = '[{"id":0,"name":"Main","slots":10}]'
        db.session.commit()


def test_party_page_links_to_the_party_wiki_which_holds_everything(setup):
    """#440: the party page no longer has a Wiki tab; notes and revealed articles are read in the party wiki."""
    app, client = setup
    renderable_party_page(app)
    entry_id = create_entry(client)
    assert reveal(client, entry_id).status_code == 302
    url = '/users/user1/parties/party1/'
    page = client.get(url)
    assert page.status_code == 200
    assert 'id="party-wiki-link"' in page.text and 'href="/party/1/wiki/"' in page.text
    for gone in ('campaign-details', 'SECRET NAME', 'Add party note', 'party-linked-campaigns', 'kw-confirm-dialog'):
        assert gone not in page.text
    assert client.get('/party/1/materials/').location == '/party/1/wiki/'  # Old links to the tab's content.

    wiki = client.get('/party/1/wiki/').text
    assert 'SECRET NAME' in wiki  # The revealed article, as it is.
    assert (
        'id="party-note-dialog"' in wiki
        and 'action="/party/1/notes"' in wiki
        and 'Quick notes for this party only' in wiki
    )
    # No campaign cards at the bottom: the party wiki is the party's notes and what it was shown.
    assert 'party-linked-campaigns' not in wiki and 'href="/campaigns/1/"' not in wiki
    assert f'/party/1/materials/{entry_id}/version' not in wiki and f'/materials/{entry_id}/edit' not in wiki
    # The add-note dialog sits outside the live-refreshed content, so a refresh cannot wipe a draft.
    assert wiki.index('id="party-note-dialog"') < wiki.index('id="party-content-results"')

    login(client, 2)
    assert 'id="party-wiki-link"' in client.get(url).text
    player = client.get('/party/1/wiki/').text
    assert 'SECRET NAME' in player
    for warden_only in (
        'party-linked-campaigns',
        'Quick notes for this party only',
        f'/party/1/materials/{entry_id}/version',
    ):
        assert warden_only not in player
    # Players add party notes too (#651), with their own hint.
    assert 'id="party-note-dialog"' in player and 'action="/party/1/notes"' in player and 'Party notes' in player
    assert 'The party’s own notes' in player

    login(client, 3)
    outsider = client.get(url)
    assert 'id="party-wiki-link"' not in outsider.text
    assert client.get('/party/1/wiki/').status_code == 403

    login(client, 1)
    app.config['FEATURE_TEST_PARTY_IDS'] = set()
    assert 'id="party-wiki-link"' in client.get(url).text


def test_the_campaign_party_is_on_its_home_and_reveals_go_to_it(setup):
    """A campaign has one party: its home shows it, and its articles are revealed to it."""
    app, client = setup
    renderable_party_page(app)
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Other campaign'))
        db.session.get(Party, 2).campaign_id = 2
        db.session.commit()
    gallery = client.get('/campaigns/').text
    assert 'Party: <a href="/users/user1/parties/party1/">Party 1</a>' in gallery
    party_wiki = client.get('/party/1/wiki/').text
    assert 'party-linked-campaigns' not in party_wiki
    assert 'Add party note' in party_wiki and 'Nothing has been revealed yet.' in party_wiki

    entry_id = create_entry(client)
    page = client.get(f'/campaigns/1/wiki/{entry_id}/').text  # Only this campaign's party.
    assert '<option value="1">Party 1</option>' in page and '<option value="2">' not in page
    assert reveal(client, entry_id, party_id=2).status_code == 403  # The party of another campaign.
    assert reveal(client, entry_id).status_code == 302

    home = client.get('/campaigns/1/').text
    assert 'campaign-party' in home and 'Manage revealed' not in home and '/hide/' not in home
    assert 'Open party</a>' not in home and 'articles revealed' not in home  # The party's name opens it.
    assert 'invite' not in home.lower()  # Players join with the join code, from their Characters page.
    assert 'SECRET NAME' in client.get('/party/1/wiki/').text  # The party reads the revealed article.
    assert 'revealed-1-dialog' not in home  # What a party was shown is managed in its party wiki (Hide).


def test_west_marches_campaign_has_several_parties_that_can_move_or_go(setup):
    """Parties are created in a campaign, several at once if wanted; they can be deleted or moved to another campaign."""
    app, client = setup
    response = client.post('/campaigns/1/parties', data={'name': 'West Marches', 'description': 'Weekly'})
    assert response.status_code == 302 and response.location.endswith('/users/user1/parties/west-marches/')
    with app.app_context():
        marches = Party.query.filter_by(name='West Marches').one()
        assert marches.campaign_id == 1 and marches.owner == 1 and marches.join_code and marches.containers
        assert [party.name for party in db.session.get(Campaign, 1).parties] == ['Party 1', 'West Marches']
        marches_id = marches.id
    home = client.get('/campaigns/1/').text
    assert 'id="new-party-dialog"' in home and 'Parties <small>2</small>' in home and 'West Marches' in home
    assert 'Parties: <a' in client.get('/campaigns/').text
    # Articles of the campaign can be revealed to each of its parties.
    entry_id = create_entry(client)
    page = client.get(f'/campaigns/1/wiki/{entry_id}/').text
    assert (
        '<option value="1">Party 1</option>' in page and f'<option value="{marches_id}">West Marches</option>' in page
    )
    assert reveal(client, entry_id, party_id=marches_id).status_code == 302
    # A party moves to another of the Warden's campaigns, and keeps what it was shown.
    with app.app_context():
        db.session.add_all(
            [Campaign(id=2, owner_id=1, name='Other campaign'), Campaign(id=3, owner_id=2, name='Not mine')]
        )
        db.session.commit()
    form = client.get('/party/edit/user1/west-marches').text
    assert (
        'name="campaign_id"' in form
        and 'Other campaign' in form
        and 'Not mine' not in form
        and 'delete-party-button' in form
    )
    assert (
        client.post(
            '/party/edit/user1/west-marches/save', data={'name': 'West Marches', 'description': '', 'campaign_id': '3'}
        ).status_code
        == 400
    )
    assert (
        client.post(
            '/party/edit/user1/west-marches/save', data={'name': 'West Marches', 'description': '', 'campaign_id': '2'}
        ).status_code
        == 200
    )
    with app.app_context():
        assert db.session.get(Party, marches_id).campaign_id == 2
        assert PartyPresentation.query.filter_by(party_id=marches_id).count() == 1
    assert 'Also revealed to parties of other campaigns' in client.get('/campaigns/1/').text
    # Any party can be deleted; its characters stay. A campaign with none offers New party.
    assert client.post(f'/party/delete/{marches_id}').headers['HX-Redirect'] == '/campaigns/2/'
    assert client.post('/party/delete/1').headers['HX-Redirect'] == '/campaigns/1/'
    with app.app_context():
        assert db.session.get(Character, 1).party_id is None
    assert 'No parties yet' in client.get('/campaigns/1/').text
    login(client, 2)
    assert client.post('/campaigns/1/parties', data={'name': 'Mine'}).status_code == 403


def test_old_parties_page_opens_campaigns(setup):
    app, client = setup
    response = client.get('/users/user1/parties/')  # Its Parties view: every party at once.
    assert response.status_code == 302 and response.location.endswith('/campaigns/?view=parties')
    assert '/parties/"' not in client.get('/campaigns/').text.split('navbar-start', 1)[1].split('navbar-end', 1)[0]


def test_players_find_their_parties_in_the_parties_view(setup):
    app, client = setup
    login(client, 2)  # Plays Player A in Party 1 of user1's campaign.
    # The Campaigns view is the player's own campaigns only; the parties they play in are under Parties.
    assert 'Playing in' not in client.get('/campaigns/?view=campaigns').text
    page = client.get('/campaigns/?view=parties').text
    assert 'Playing in' in page and '/users/user1/parties/party1/' in page
    assert 'Secret campaign' not in page  # The Warden's campaign stays private.
    # Only parties they play in: no empty Your parties.
    assert 'id="playing-title"' in page and 'id="running-title"' not in page
    # Their own party without players yet comes after the one they play in.
    assert client.post('/parties/new', data={'name': 'Side table'}).status_code == 302
    page = client.get('/campaigns/?view=parties').text
    assert page.index('id="playing-title"') < page.index('id="running-title"') and 'Side table' in page
    # The Warden's party has players, so it comes first for them.
    login(client, 1)
    page = client.get('/campaigns/?view=parties').text
    assert 'id="running-title"' in page and 'id="playing-title"' not in page


def test_without_any_party_the_parties_view_shows_no_empty_island(setup):
    """Like Playing in, Your parties only shows with parties in it: with none, just the empty line (as Campaigns)."""
    app, client = setup
    with app.app_context():
        db.session.add(User(id=5, username='user5'))
        db.session.commit()
    login(client, 5)
    page = client.get('/campaigns/?view=parties').text
    assert 'No parties yet' in page and 'New party' in page
    assert 'id="running-title"' not in page and 'id="playing-title"' not in page and 'parties-island' not in page
    # Once they have a party, the island is back.
    assert client.post('/parties/new', data={'name': 'First table'}).status_code == 302
    page = client.get('/campaigns/?view=parties').text
    assert 'id="running-title"' in page and 'First table' in page and 'No parties yet' not in page


def test_party_notes_live_only_on_their_party(setup):
    app, client = setup
    renderable_party_page(app)
    url = '/users/user1/parties/party1/'
    assert client.post('/party/1/notes', data={'title': ' '}).status_code == 400
    added = client.post('/party/1/notes', data={'title': 'Told at the table', 'body': 'The ferryman lies'})
    assert added.location == '/party/1/wiki/'
    with app.app_context():
        note = ContentEntry.query.filter_by(title='Told at the table').one()
        note_id, version = note.id, note.version
        assert (note.category, note.campaign_id, note.body) == ('party_note', None, 'The ferryman lies')
        assert [(p.party_id, p.title, p.body, p.published) for p in note.presentations] == [
            (1, 'Told at the table', 'The ferryman lies', True)
        ]

    # In the party wiki: its own Party notes section first, editable by the Warden.
    page = client.get('/party/1/wiki/').text
    section = page.split('id="wiki-party-notes-title"')[1].split('</section>')[0]
    assert 'Told at the table' in section and page.index('wiki-party-notes') < page.index('wiki-cards')
    assert f'/party/1/notes/{note_id}/edit' in page and f'/party/1/notes/{note_id}/delete' not in page
    assert (
        f'/party/1/notes/{note_id}/delete' in client.get(f'/party/1/notes/{note_id}/edit').text
    )  # Delete: in the editor.
    assert 'Told at the table' not in client.get(url).text  # Not on the party page itself.
    login(client, 2)
    player = client.get('/party/1/wiki/').text
    assert 'Party notes' in player and 'Told at the table' in player and 'No party notes yet.' not in player
    assert 'Nothing has been revealed yet.' not in player  # The notes are something.
    login(client, 1)
    wiki = client.get(f'/party/1/materials/{note_id}').text
    assert 'Party note' in wiki and f'href="/party/1/notes/{note_id}/edit"' in wiki and 'Private original' not in wiki
    assert 'Told at the table' in client.get('/party/1/wiki/').text

    # Never in Campaigns: no list, wiki, link picker or editor shows it.
    for path in ('/campaigns/', '/materials/', '/materials/wiki/', '/materials/reference-catalog'):
        assert 'Told at the table' not in client.get(path).text, path
    for path in (f'/materials/{note_id}/edit', f'/materials/wiki/{note_id}/', f'/materials/{note_id}/reveal'):
        assert client.get(path).status_code == 404, path
    assert client.post(f'/materials/{note_id}/move', data={'campaign_id': 1, 'version': version}).status_code == 404

    assert client.get(f'/party/1/notes/{note_id}/edit').status_code == 200
    assert client.post(f'/party/1/notes/{note_id}/edit', data={'title': 'T', 'version': version + 3}).status_code == 409
    assert (
        client.post(
            f'/party/1/notes/{note_id}/edit', data={'title': 'Ferryman', 'body': 'He lies', 'version': version}
        ).status_code
        == 302
    )
    with app.app_context():
        note = db.session.get(ContentEntry, note_id)
        assert (
            (note.title, note.body)
            == (note.presentations[0].title, note.presentations[0].body)
            == ('Ferryman', 'He lies')
        )
    assert client.get(f'/party/2/notes/{note_id}/edit').status_code == 404  # Only through its own party.
    assert client.post('/party/3/notes', data={'title': 'x'}).status_code == 403  # Someone else's party.

    assert client.post(f'/party/1/notes/{note_id}/delete').location == '/party/1/wiki/'
    with app.app_context():
        assert db.session.get(ContentEntry, note_id) is None and PartyPresentation.query.count() == 0


def test_deleting_a_party_deletes_its_notes(setup):
    app, client = setup
    client.post('/party/1/notes', data={'title': 'Gone with the party'})
    with app.app_context():
        from app.lib.campaigns import delete_party_notes

        delete_party_notes(1)
        db.session.commit()
        assert ContentEntry.query.filter_by(category='party_note').count() == 0


def test_new_campaign_has_a_name_and_its_empty_party(setup):
    app, client = setup
    response = client.post('/campaigns/create', data={'kind': 'campaign', 'name': 'Fresh start'})
    assert response.status_code == 302
    with app.app_context():
        created = Campaign.query.filter_by(owner_id=1, name='Fresh start').one()
        assert [party.name for party in created.parties] == ['Fresh start'] and not created.modules
        assert created.parties[0].members in (None, '[]')
    assert response.location.endswith(f'/campaigns/{created.id}/')
    assert client.post('/campaigns/', data={'name': 'Second'}).status_code == 302
    # Create a party (#501): checked by default in the dialog; unchecked, the campaign starts without one.
    page = client.get('/campaigns/').text
    assert 'name="create_party" value="1" checked' in page
    client.post('/campaigns/', data={'name': 'With party', 'party_field': '1', 'create_party': '1'})
    client.post('/campaigns/', data={'name': 'No party', 'party_field': '1'})
    with app.app_context():
        assert len(Campaign.query.filter_by(name='With party').one().parties) == 1
        assert Campaign.query.filter_by(name='No party').one().parties == []


def test_notes_are_written_in_modules_not_on_the_campaigns_page(setup):
    app, client = setup
    assert client.post('/campaigns/create', data={'kind': 'note', 'name': 'Session zero notes'}).status_code == 400
    page = client.get('/materials/new?module_id=c1&category=note').get_data(as_text=True)
    assert 'data-selected-category="note"' in page and '<option value="c1" data-campaign="1">' in page
    response = client.post(
        '/materials/new', data={'module_id': 'c1', 'category': 'note', 'title': 'Session zero', 'body': 'x'}
    )
    assert response.status_code == 302
    with app.app_context():
        note = ContentEntry.query.filter_by(title='Session zero').one()
        assert note.campaign_id == 1 and note.module.title == 'Secret campaign'


def test_create_new_rejects_bad_kind_and_blank_name_and_requires_csrf(setup):
    app, client = setup
    assert client.post('/campaigns/create', data={'kind': 'map', 'name': 'x'}).status_code == 400
    assert client.post('/campaigns/create', data={'kind': 'note', 'name': '   '}).status_code == 400
    assert client.post('/campaigns/create', data={'kind': 'campaign'}).status_code == 400
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post('/campaigns/create', data={'kind': 'campaign', 'name': 'No token'}).status_code == 400
    # Signed out, without the session's token: the CSRF check refuses it before sign-in is asked for.
    assert app.test_client().post('/campaigns/create', data={'kind': 'campaign', 'name': 'x'}).status_code == 400


def test_new_article_form_ignores_unsafe_category_hint(setup):
    app, client = setup
    for hint in ('map', 'overview', 'bogus'):
        page = client.get(f'/materials/new?category={hint}&title=Hello').get_data(as_text=True)
        assert 'data-selected-category="custom"' in page and 'value="Hello"' in page


def test_campaigns_page_only_lists_campaigns(setup):
    app, client = setup
    page = client.get('/campaigns/').get_data(as_text=True)
    for gone in ('Unfiled articles', 'Import adventure', 'Free adventures', 'name="kind"', 'Randomly generate setting'):
        assert gone not in page
    assert 'New campaign' in page and 'create-dialog' in page and 'name="name"' in page
    assert client.get('/materials/').location.endswith('/campaigns/')
    assert client.get('/materials/wiki/').location.endswith('/campaigns/')
    assert client.post('/materials/new', data={'category': 'note', 'title': 'Loose note'}).status_code == 400


def test_lobby_has_no_manage_revealed_and_hiding_is_in_the_party_wiki(setup):
    app, client = setup
    first, second = create_entry(client, title='First'), create_entry(client, title='Second')
    reveal(client, first)
    reveal(client, second)
    home = client.get('/campaigns/1/').text
    assert 'Manage revealed' not in home and 'Hide everything' not in home
    assert client.post('/campaigns/1/hide/1').status_code == 404  # No "hide everything" any more.
    wiki = client.get('/party/1/wiki/').text
    assert f'action="/materials/{first}/revoke/1"' in wiki  # Hide, one by one, in the party wiki.
    hidden = client.post(f'/materials/{first}/revoke/1', data={'version': 1, 'return_to': 'campaign'})
    assert hidden.location.endswith('/campaigns/1/')
    with app.app_context():
        assert [row.entry_id for row in PartyPresentation.query.filter_by(party_id=1)] == [second]


def test_party_members_edit_the_wardens_party_notes_but_do_not_delete_them(setup):
    app, client = setup
    picture = description_image(client)
    assert (
        client.post('/party/1/notes', data={'title': 'Rumour', 'body': f'Heard at the inn. {picture}'}).status_code
        == 302
    )
    with app.app_context():
        note = ContentEntry.query.filter_by(category='party_note').one()
        note_id, version, body = note.id, note.version, note.body
    login(client, 2)  # Plays in party 1.
    wiki = client.get('/party/1/wiki/').text
    assert f'href="/party/1/notes/{note_id}/edit"' in wiki and f'/party/1/notes/{note_id}/delete' not in wiki
    editor = client.get(f'/party/1/notes/{note_id}/edit').text
    assert 'name="title"' in editor and 'Delete note' not in editor and 'can read and edit' in editor
    # The Warden's picture stays in the note when the player saves it.
    saved = client.post(
        f'/party/1/notes/{note_id}/edit',
        data={'version': version, 'title': 'Rumour (checked)', 'body': body + '\n\nIt was true.'},
    )
    assert saved.location == '/party/1/wiki/'
    with app.app_context():
        note = db.session.get(ContentEntry, note_id)
        assert note.title == 'Rumour (checked)' and note.body.endswith('It was true.')
        assert PartyPresentation.query.filter_by(entry_id=note_id).one().title == 'Rumour (checked)'
    assert client.post(f'/party/1/notes/{note_id}/delete').status_code == 403
    login(client, 3)  # Party 2's player: not their party.
    assert client.get(f'/party/1/notes/{note_id}/edit').status_code == 403
    assert client.get(f'/party/2/notes/{note_id}/edit').status_code == 404
    login(client, 1)
    assert client.post(f'/party/1/notes/{note_id}/delete').status_code == 302


def test_players_add_party_notes_that_say_who_wrote_them(setup):
    """#651: in a West Marches game the players keep notes on what they found, for the whole party, and they may be
    wrong. Any member adds a party note; it says which player wrote it, apart from the Warden's. The writer and the
    Warden delete it; the other players edit it, as any party note."""
    app, client = setup
    with app.app_context():
        db.session.add(Character(id=3, owner=4, party_id=1, name='Player C', background='Test'))
        db.session.get(Party, 1).members = json.dumps([1, 3])  # A second player in party 1.
        db.session.commit()
    assert client.post('/party/1/notes', data={'title': 'Warden rumour'}).status_code == 302
    login(client, 2)
    added = client.post('/party/1/notes', data={'title': 'The north cave', 'body': 'Goblins, maybe.'})
    assert added.location == '/party/1/wiki/'
    with app.app_context():
        note = ContentEntry.query.filter_by(title='The north cave').one()
        # Kept by the Warden, like a pin's note, with its writer beside it.
        assert (note.owner_id, note.created_by, note.category, note.campaign_id) == (1, 2, 'party_note', None)
        warden_note = ContentEntry.query.filter_by(title='Warden rumour').one()
        assert warden_note.created_by is None
        note_id, warden_id = note.id, warden_note.id

    def card(page, title):
        section = page.split('id="wiki-party-notes-title"')[1].split('</section>')[0]
        return next(item for item in section.split('class="wiki-card"')[1:] if title in item)

    wiki = client.get('/party/1/wiki/').text
    assert 'Player note by user2' in card(wiki, 'The north cave')
    assert 'wiki-badge-player' not in card(wiki, 'Warden rumour')
    page = client.get(f'/party/1/materials/{note_id}').text
    assert 'Player note by user2' in page and f'/party/1/notes/{note_id}/delete' in page  # Their own: Delete.
    assert f'/party/1/notes/{warden_id}/delete' not in client.get(f'/party/1/materials/{warden_id}').text
    assert 'Delete note' in client.get(f'/party/1/notes/{note_id}/edit').text
    # Another player of the party reads and edits it, but does not delete it.
    login(client, 4)
    assert 'Player note by user2' in card(client.get('/party/1/wiki/').text, 'The north cave')
    assert f'/party/1/notes/{note_id}/delete' not in client.get(f'/party/1/materials/{note_id}').text
    assert 'Delete note' not in client.get(f'/party/1/notes/{note_id}/edit').text
    assert client.post(f'/party/1/notes/{note_id}/delete').status_code == 403
    # Someone outside the party adds none.
    login(client, 3)
    assert client.post('/party/1/notes', data={'title': 'Not my party'}).status_code == 403
    # The Warden sees who wrote it; its writer deletes it.
    login(client, 1)
    assert 'Player note by user2' in card(client.get('/party/1/wiki/').text, 'The north cave')
    assert f'/party/1/notes/{note_id}/delete' in client.get(f'/party/1/materials/{note_id}').text
    login(client, 2)
    assert client.post(f'/party/1/notes/{note_id}/delete').location == '/party/1/wiki/'
    with app.app_context():
        assert db.session.get(ContentEntry, note_id) is None
        assert db.session.get(ContentEntry, warden_id) is not None


def test_party_backgrounds_are_set_on_the_party_page(setup):
    """The Warden sets a party's backgrounds under Manage party, saved in place; the lobby has none (its
    Contents lists the modules' backgrounds, not a party's choice)."""
    app, client = setup
    renderable_party_page(app)
    lobby = client.get('/campaigns/1/').text
    assert 'party-backgrounds' not in lobby and 'Offer the official' not in lobby
    page = client.get('/users/user1/parties/party1/').text
    assert 'id="party-backgrounds-form"' in page and 'Offer the official Cairn backgrounds' in page
    assert (
        page.index('class="party-manage"') < page.index('id="party-backgrounds-button"') < page.index('id="characters"')
    )
    assert page.index('<dialog class="create-dialog backgrounds-dialog"') < page.index('id="party-backgrounds-form"')
    response = client.post('/party/1/backgrounds', data={}, headers={'Accept': 'application/json'})
    assert response.status_code == 200
    assert response.json['fallback'] is True and response.json['customized'] is True
    assert 'Aurifex' in response.json['offered']  # No module backgrounds: the official ones are still offered.
    response = client.post('/party/1/backgrounds', data={'official': '1'}, headers={'Accept': 'application/json'})
    assert response.json['fallback'] is False and response.json['customized'] is False
    login(client, 2)  # A member sees no button, no settings, and cannot change them.
    member_page = client.get('/users/user1/parties/party1/').text
    assert 'id="party-backgrounds-button"' not in member_page and 'id="party-backgrounds-form"' not in member_page
    assert client.post('/party/1/backgrounds', data={}).status_code == 403


def test_module_cards_open_for_editing_and_read_as_wiki(setup):
    """#476: a module's card (picture and title) opens its page to edit it; Read opens it as a wiki."""
    app, client = setup
    create_entry(client)
    with app.app_context():
        from app.models import Module

        module_id = Module.query.filter_by(campaign_id=1).one().id
    lobby = client.get('/campaigns/1/').text
    cards = lobby[
        lobby.index('class="campaign-module-cards"') : lobby.index(
            '</ul>', lobby.index('class="campaign-module-cards"')
        )
    ]
    assert cards.count(f'href="/campaigns/1/modules/{module_id}/"') == 2  # Its picture and title.
    assert (
        f'href="/campaigns/1/modules/{module_id}/wiki/"><i class="fa-solid fa-book-open" aria-hidden="true"></i> Read</a>'
        in cards
    )
    assert '> Edit</a>' not in cards and '> Export</a>' in cards


# ----- Party map: fog and pins (#467) -----


def test_party_map_button_lists_or_opens_revealed_maps(setup):
    app, client = setup
    renderable_party_page(app)
    assert 'id="party-map-link"' in client.get('/users/user1/parties/party1/').text
    # Nothing revealed: the Warden gets the campaign a World Map from here (#482).
    empty = client.get('/party/1/map/').text
    assert 'has no World Map yet' in empty and 'Draw a new World Map' in empty and 'Randomly generate a realm' in empty
    map_id, graph = create_map(client)
    assert client.get(f'/party/1/map/{map_id}/').status_code == 404  # Not revealed yet.
    reveal(client, map_entry_id(app, map_id))
    assert client.get('/party/1/map/').location.endswith(f'/party/1/map/{map_id}/')  # One map: open it.
    second_id, _ = create_map(client, title='Second map')
    reveal(client, map_entry_id(app, second_id))
    page = client.get('/party/1/map/').text
    assert f'/party/1/map/{map_id}/' in page and f'/party/1/map/{second_id}/' in page
    login(client, 2)  # A member.
    view = client.get(f'/party/1/map/{map_id}/').text
    assert 'x-data="partyMap"' in view and 'Add pin' in view and 'Cover all' not in view  # No fog tools for players.
    login(client, 3)  # Not in party 1.
    assert client.get(f'/party/1/map/{map_id}/').status_code == 403


def test_warden_uncovers_fog_per_party(setup):
    import json as json_module

    app, client = setup
    map_id, graph = create_map(client)
    reveal(client, map_entry_id(app, map_id))
    assert 'Cover all' in client.get(f'/party/1/map/{map_id}/').text
    post = lambda operation, version: client.post(
        f'/party/1/map/{map_id}/fog',
        data={'payload': json_module.dumps({'operation': operation, 'fog_version': version})},
    )
    covered = post({'id': 'a1', 'type': 'hide_all'}, 0)
    assert covered.status_code == 200 and covered.json['fog']['enabled'] and covered.json['fog_version'] == 1
    brush = {'id': 'a2', 'type': 'reveal', 'radius': 50, 'points': [[10, 10], [40, 20]]}
    assert post(brush, 1).json['fog']['strokes'][0]['type'] == 'reveal'
    assert post(brush, 2).json['fog_version'] == 2  # A retried operation is applied once.
    assert post({'id': 'a3', 'type': 'undo'}, 0).status_code == 409  # Stale version.
    login(client, 2)
    state = client.get(f'/party/1/map/{map_id}/state').json
    assert state['fog']['enabled'] and len(state['fog']['strokes']) == 1  # Players get the party's fog.
    assert post({'id': 'b1', 'type': 'disable'}, 2).status_code == 403  # Only the Warden.


def test_every_fog_brush_on_the_party_map_is_accepted(setup):
    """#513: cover all, reveal a part, then hide a part of it. The Hide brush sent 'hide', which the fog
    (shared with the whiteboard) does not know; it refused the stroke with "Could not save"."""
    import json as json_module

    app, client = setup
    map_id, _ = create_map(client)
    reveal(client, map_entry_id(app, map_id))
    page = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    brushes = re.findall(r"setFogTool\('([a-z]+)'\)", page)
    assert brushes == ['reveal', 'cover']
    post = lambda operation, version: client.post(
        f'/party/1/map/{map_id}/fog',
        data={'payload': json_module.dumps({'operation': operation, 'fog_version': version})},
    )
    assert post({'id': 'c0', 'type': 'hide_all'}, 0).status_code == 200
    for version, brush in enumerate(brushes, start=1):
        response = post({'id': f'c{version}', 'type': brush, 'radius': 60, 'points': [[100, 100], [140, 120]]}, version)
        assert response.status_code == 200, brush
    assert [stroke['type'] for stroke in response.json['fog']['strokes']] == ['reveal', 'cover']


def test_the_map_editor_leads_to_each_partys_fog_and_back(setup):
    """#514: fog is per party, on the party's map. The editor says so and links there; the party map links back."""
    app, client = setup
    map_id, _ = create_map(client)
    editor = client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    fog = editor[editor.index('class="map-fog-links"') :]
    assert 'reveal this map to a party' in fog and f'/party/1/map/{map_id}/' not in fog
    reveal(client, map_entry_id(app, map_id))
    fog = client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    fog = fog[fog.index('class="map-fog-links"') : fog.index('</section>', fog.index('class="map-fog-links"'))]
    assert f'href="/party/1/map/{map_id}/"' in fog and 'Party 1' in fog
    party_map = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    assert f'href="/maps/{map_id}/edit"' in party_map
    login(client, 2)  # A player: the party map, without the way into the Warden's editor.
    assert f'/maps/{map_id}/edit' not in client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(
        as_text=True
    )


def test_party_members_add_pins_and_only_the_warden_deletes_them(setup):
    app, client = setup
    map_id, graph = create_map(client)
    reveal(client, map_entry_id(app, map_id))
    login(client, 2)
    added = client.post(
        f'/party/1/map/{map_id}/pins', data={'x': '120.5', 'y': '-40', 'title': 'Our camp', 'body': 'Safe *here*'}
    )
    assert added.status_code == 200
    pin = added.json['pins'][0]
    assert (pin['x'], pin['y'], pin['title']) == (120.5, -40.0, 'Our camp') and '<em>here</em>' in pin['html']
    with app.app_context():
        note = db.session.get(ContentEntry, pin['note_id'])
        assert note.category == 'party_note' and note.owner_id == 1 and note.presentations[0].party_id == 1
    assert 'Our camp' in client.get('/party/1/wiki/').text  # Pins are party notes.
    assert client.get(pin['edit_url']).status_code == 200  # Members edit them.
    assert client.post(f'/party/1/map/{map_id}/pins', data={'x': 'nan', 'y': '0', 'title': 'Bad'}).status_code == 400
    assert client.post(f"/party/1/map/{map_id}/pins/{pin['id']}/delete").status_code == 403
    login(client, 3)  # Another party's player.
    assert client.post(f'/party/1/map/{map_id}/pins', data={'x': '0', 'y': '0', 'title': 'Nope'}).status_code == 403
    assert client.get(f'/party/2/map/{map_id}/state').status_code == 404  # Not revealed to party 2.
    login(client, 1)
    assert client.post(f"/party/1/map/{map_id}/pins/{pin['id']}/delete").json['pins'] == []
    with app.app_context():
        assert db.session.get(ContentEntry, pin['note_id']) is None


def test_module_parts_are_counted_apart(setup):
    """A module packs parts (maps, articles, backgrounds): a map is never counted as an article."""
    from app.lib.modules import module_counts, part_badges

    app, client = setup
    create_entry(client)
    create_map(client, nodes=2)
    with app.app_context():
        from app.models import Module

        counts = module_counts(Module.query.first())
        assert counts == {
            'maps': 1,
            'articles': 4,
            'backgrounds': 0,
            'items': 0,
            'monsters': 0,
            'jobs': 0,
        }  # The note, two rooms and their path.
        assert part_badges(counts) == ['1 map', '4 articles']
    assert '1 map · 4 articles' in client.get('/campaigns/1/').text


def test_the_database_counts_a_module_s_parts_as_the_pages_list_them(setup):
    from app.lib.campaigns import article_entries, map_only
    from app.lib.modules import module_counts
    from app.models import Module

    app, client = setup
    for nodes in (0, 1, 2):
        create_map(client, nodes=nodes)
    with app.app_context():
        maps = PointcrawlMap.query.order_by(PointcrawlMap.id).all()
        module = maps[0].entry.module
        for pointcrawl, body in zip(maps, (' \r\n\t\x0b\xa0\u2003', 'A map with a story', '')):
            pointcrawl.entry.body = body
        # A point that leads to another map: an article with a map.
        maps[1].nodes[0].entry_id = maps[2].entry_id
        db.session.add_all(
            ContentEntry(owner_id=1, campaign_id=1, module_id=module.id, title=category, category=category, body=body)
            for category, body in (('map_note', 'By the well'), ('custom', ''), ('npc', 'Ada'))
        )
        db.session.commit()
        entries = list(module.entries)
        assert [map_only(pointcrawl.entry) for pointcrawl in maps] == [True, False, False]
        counts = module_counts(module)
        assert counts['maps'] == sum(1 for entry in entries if entry.pointcrawl) == 3
        assert counts['articles'] == len(article_entries(entries)) == len(entries) - 2
        assert module_counts(Module(id=99, title='Empty')) == dict.fromkeys(counts, 0)


def test_map_pins_are_map_notes_kept_apart_from_articles(setup):
    """A pin added on a map is a map note: saved with the map, not listed with the articles, gone with its pin."""
    app, client = setup
    map_id, graph = create_map(client, nodes=0, kind='freeform')
    graph['nodes'].append(
        {
            'id': 'new-pin-1',
            'number': 1,
            'x': 120,
            'y': 80,
            'title': 'Old well',
            'body': 'Something hums below.',
            'category': 'map_note',
            'content_changed': True,
        }
    )
    saved = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    assert [(n['title'], n['category'], n['x']) for n in saved['nodes']] == [('Old well', 'map_note', 120)]
    page = client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    assert 'Add pin' in page and 'map-pins-title' in page
    for gone in ('Center drawing', 'Select / resize', 'How to draw', 'Add path', 'Map type'):
        assert gone not in page
    module = client.get(module_url(app)).get_data(as_text=True)
    assert 'Old well' not in module.split('id="module-articles-title"')[1]  # Not an article.
    assert '1 pin<' in module.split('id="module-articles-title"')[0]  # "1 pin", not "1 pins" (#482).
    assert 'Reveal with the map' in page
    saved['nodes'] = []
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(saved)}).status_code == 200
    with app.app_context():
        assert ContentEntry.query.filter_by(title='Old well').count() == 0  # Its note went with the pin.


def test_party_notes_hold_a_drawing_below_their_text(setup):
    """A party note can have a sketch: drawn in its editor (members too), read below its text in the party wiki."""
    app, client = setup
    assert client.post('/party/1/notes', data={'title': 'Cellar layout', 'body': 'Two doors.'}).status_code == 302
    with app.app_context():
        note = ContentEntry.query.filter_by(title='Cellar layout').one()
        note_id, version = note.id, note.version
    editor = client.get(f'/party/1/notes/{note_id}/edit').get_data(as_text=True)
    assert 'class="note-sketch"' in editor and 'data-form="party-note-form"' in editor and 'Add pin' not in editor
    form = {
        'version': version,
        'title': 'Cellar layout',
        'body': 'Two doors.',
        'drawing': json.dumps(drawing('THE CELLAR')),
    }
    assert client.post(f'/party/1/notes/{note_id}/edit', data=form).status_code == 302
    with app.app_context():
        assert db.session.get(ContentEntry, note_id).drawing['elements'][0]['text'] == 'THE CELLAR'
    login(client, 2)  # A member reads it below the text.
    page = client.get(f'/party/1/materials/{note_id}').get_data(as_text=True)
    assert 'class="note-sketch"' in page and 'THE CELLAR' in page and 'data-editing="false"' in page
    with app.app_context():
        version = db.session.get(ContentEntry, note_id).version
    bad = {'version': version, 'title': 'Cellar layout', 'body': 'Two doors.', 'drawing': '{broken'}
    assert client.post(f'/party/1/notes/{note_id}/edit', data=bad).status_code == 400
    no_change = {'version': version, 'title': 'Cellar layout', 'body': 'Two doors, one locked.'}
    assert client.post(f'/party/1/notes/{note_id}/edit', data=no_change).status_code == 302
    with app.app_context():
        assert db.session.get(ContentEntry, note_id).drawing['elements'][0]['text'] == 'THE CELLAR'  # Kept.


def test_top_bar_marks_the_current_section(setup):
    """The top bar (#476): the brand, and the section the page belongs to marked as current."""
    app, client = setup
    page = client.get('/campaigns/').text
    nav = page[page.index('id="navbar"') : page.index('</nav>', page.index('id="navbar"'))]
    assert 'class="navbar-brand"' in nav and 'id="nav-mobile-button"' in nav
    assert re.search(
        r'href="/campaigns/\?view=campaigns" class="navbar-item navbar-section"\s+aria-current="page"', nav
    )
    assert nav.count('aria-current="page"') == 1
    # Parties are a section of their own: the Parties view and a party's pages mark it.
    parties = client.get('/campaigns/?view=parties').text
    parties_nav = parties[parties.index('id="navbar"') : parties.index('</nav>', parties.index('id="navbar"'))]
    assert re.search(
        r'href="/campaigns/\?view=parties" class="navbar-item navbar-section"\s+aria-current="page"', parties_nav
    )
    assert parties_nav.count('aria-current="page"') == 1
    tools = client.get('/tools/').text
    tools_nav = tools[tools.index('id="navbar"') : tools.index('</nav>', tools.index('id="navbar"'))]
    assert re.search(r'href="/tools/" class="navbar-item navbar-section"\s+aria-current="page"', tools_nav)


def test_new_campaign_opens_its_own_dialog(setup):
    """New campaign opens the New campaign dialog (its own ref), never another dialog; "No campaigns yet" adds no
    second button."""
    app, client = setup
    login(client, 3)  # No campaigns.
    page = client.get('/campaigns/').text
    assert 'id="new-campaign-dialog"' in page and 'x-ref="createDialog"' in page and 'class="create-card' not in page
    assert '@click="$refs.createDialog.showModal()"' in page
    assert 'No campaigns yet. A campaign holds' in page and page.count('New campaign</button>') == 1


# Image maps (#506): a picture with pins. Its drawing is one locked image; pins, reveal and fog work as on any map.


def image_drawing(width=1600, height=1000):
    import base64
    import io
    from PIL import Image

    picture = io.BytesIO()
    Image.new('RGB', (8, 5), color='tan').save(picture, format='WEBP')
    return {
        'elements': [
            {
                'id': 'map-image',
                'type': 'image',
                'x': 0,
                'y': 0,
                'width': width,
                'height': height,
                'fileId': 'coast',
                'locked': True,
            }
        ],
        'files': {
            'coast': {
                'mimeType': 'image/webp',
                'dataURL': 'data:image/webp;base64,' + base64.b64encode(picture.getvalue()).decode(),
            }
        },
    }


def create_image_map(client, title='Coast of Vald'):
    response = client.post(
        '/maps/new',
        data={
            'campaign_id': 1,
            'title': title,
            'kind': 'image',
            'draft': json.dumps({'nodes': [], 'edges': [], 'drawing': image_drawing()}),
        },
    )
    assert response.status_code == 302, response.get_data(as_text=True)
    graph = graph_from_article(client, response.location)
    return graph['id'], client.get(f"/maps/{graph['id']}/data").json


def test_an_image_map_is_a_locked_picture_with_pins_shown_to_the_party(setup):
    app, client = setup
    map_id, graph = create_image_map(client)
    assert graph['kind'] == 'image'
    [picture] = graph['drawing']['elements']
    assert (
        picture['type'] == 'image'
        and picture['locked'] is True
        and (picture['width'], picture['height']) == (1600, 1000)
    )
    with app.app_context():
        entry = db.session.get(PointcrawlMap, map_id).entry
        assert entry.category == 'topography'  # Not a Realm, Dungeon or Forest article: just a map.
    # A pin, in the picture's coordinates.
    graph['nodes'].append(
        {
            'id': 'new-pin-1',
            'number': 1,
            'title': 'The keep',
            'body': 'Burned.',
            'category': 'map_note',
            'x': 1085,
            'y': 447,
            'reveal': True,
            'content_changed': True,
        }
    )
    graph = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    assert [(node['x'], node['y']) for node in graph['nodes']] == [(1085, 447)]
    assert reveal(client, map_entry_id(app, map_id)).status_code == 302
    login(client, 2)
    shown = client.get(f'/party/1/maps/{map_id}/data').json
    assert shown['kind'] == 'image' and shown['drawing']['elements'][0]['type'] == 'image'
    assert [node['title'] for node in shown['nodes']] == ['The keep']
    page = client.get(f'/party/1/maps/{map_id}/', follow_redirects=True).get_data(as_text=True)
    assert 'party-map-frame' in page and 'x-data="partyMap"' in page


def test_an_image_map_keeps_its_players_version_under_its_picture_for_the_party(setup):
    """#519: an image map's players' version is a second picture under the map's own, the same size; it is saved with
    the map and reaches the party with it (each party's fog shows it where it covers)."""
    app, client = setup
    response = client.post(
        '/maps/new',
        data={
            'campaign_id': 1,
            'title': 'Coast of Vald',
            'kind': 'image',
            'draft': json.dumps({'nodes': [], 'edges': [], 'drawing': image_drawing()}),
        },
    )
    editor = client.get(response.location, follow_redirects=True).get_data(as_text=True)
    assert (
        'map-players-pick' in editor and 'chooseImage($event, true)' in editor and 'id="players-map-remove"' in editor
    )
    graph = graph_from_article(client, response.location)
    map_id = graph['id']
    graph = client.get(f'/maps/{map_id}/data').json
    drawing = image_drawing()
    players = {**drawing['elements'][0], 'id': 'players-map', 'fileId': 'coast-players'}
    graph['drawing'] = {
        'elements': [players, drawing['elements'][0]],
        'files': {**drawing['files'], 'coast-players': drawing['files']['coast']},
    }
    graph = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    assert [element['id'] for element in graph['drawing']['elements']] == ['players-map', 'map-image']
    assert reveal(client, map_entry_id(app, map_id)).status_code == 302
    login(client, 2)
    shown = client.get(f'/party/1/maps/{map_id}/data').json
    assert [element['id'] for element in shown['drawing']['elements']] == ['players-map', 'map-image']
    assert set(shown['drawing']['files']) == {'coast', 'coast-players'}


def test_a_pin_opens_its_article_from_the_party_map(setup):
    """#571: a revealed pin's article opens for the party from its map (it isn't listed in the party's wiki, so its
    page wasn't found); a pin that wasn't revealed stays hidden."""
    app, client = setup
    map_id, graph = create_image_map(client)
    graph['nodes'] += [
        {
            'id': 'new-pin-1',
            'number': 1,
            'title': 'The keep',
            'body': 'Burned.',
            'category': 'map_note',
            'x': 1085,
            'y': 447,
            'reveal': True,
            'content_changed': True,
        },
        {
            'id': 'new-pin-2',
            'number': 2,
            'title': 'The vault',
            'body': 'Sealed.',
            'category': 'map_note',
            'x': 200,
            'y': 300,
            'reveal': False,
            'content_changed': True,
        },
    ]
    graph = client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).json
    assert reveal(client, map_entry_id(app, map_id)).status_code == 302
    keep, vault = (
        next(node['entry_id'] for node in graph['nodes'] if node['title'] == title)
        for title in ('The keep', 'The vault')
    )
    with app.app_context():
        version = db.session.get(ContentEntry, keep).version
    assert reveal(client, keep, version=version).status_code == 302
    for user in (1, 2):  # The Warden, and a player.
        login(client, user)
        page = client.get(f'/party/1/materials/{keep}')
        assert page.status_code == 200 and 'Burned.' in page.get_data(as_text=True)
        assert client.get(f'/party/1/materials/{vault}').status_code == 404
    assert 'The keep' not in client.get('/party/1/wiki/').get_data(as_text=True)  # Still not listed in the wiki.


def test_an_image_map_is_listed_as_an_image_and_unknown_kinds_are_refused(setup):
    from app.lib.campaign_wiki import wiki_maps

    app, client = setup
    map_id, _ = create_image_map(client)
    with app.app_context():
        entry = db.session.get(PointcrawlMap, map_id).entry
        assert [item['kind_label'] for item in wiki_maps([entry], lambda item: '')] == ['Image']
    assert client.post('/maps/new', data={'campaign_id': 1, 'title': 'X', 'kind': 'picture'}).status_code == 400
    assert 'value="image"' in client.get('/maps/new?campaign_id=1', follow_redirects=True).get_data(as_text=True)


def test_maps_offer_the_clean_view_toggles(setup):
    """Clean view (Discord feedback): the map editor shows or hides Excalidraw's drawing tools and its zoom and undo;
    a map being read, its controls."""
    app, client = setup
    map_id, _ = create_map(client)
    editor = client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    assert "toggleCanvasUI('drawing')" in editor and "toggleCanvasUI('zoom')" in editor and 'Zoom and undo' in editor
    reveal(client, map_entry_id(app, map_id))
    party_map = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    assert "toggleCanvasUI('zoom')" in party_map and 'Map controls' in party_map
    assert "toggleCanvasUI('drawing')" not in party_map  # Nothing to draw with on a map being read.


def test_a_map_has_one_toolbar_and_full_screen_takes_both(setup):
    """Discord feedback: the map's tools in one bar on top of the map, like the whiteboard's, which Full screen takes
    along; on a party's map the Warden's fog is its second row."""
    app, client = setup
    map_id, _ = create_map(client)
    editor = client.get(f'/maps/{map_id}/edit').get_data(as_text=True)
    frame = editor[editor.index('class="map-frame" x-ref="frame"') : editor.index('</iframe>')]
    for control in (
        'startPin()',
        "toggleCanvasUI('drawing')",
        "toggleCanvasUI('zoom')",
        'fullscreen()',
        'class="pointcrawl-canvas"',
    ):
        assert control in frame, control
    reveal(client, map_entry_id(app, map_id))
    party_map = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    frame = party_map[party_map.index('class="map-frame" x-ref="frame"') : party_map.index('</iframe>')]
    assert (
        'startPin()' in frame and 'fullscreen()' in frame and 'map-bar-fog' in frame and "setFogTool('cover')" in frame
    )
    # The fog row hides like the whiteboard's Warden tools: Fog tools in the bar, × on the row (the Warden's only).
    assert "toggleCanvasUI('fog')" in frame and 'x-show="canvasUI.fog"' in frame and 'Hide fog tools' in frame
    login(client, 2)
    player = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    assert "toggleCanvasUI('fog')" not in player and 'map-bar-fog' not in player


def test_a_maps_toolbar_has_a_key_to_its_paths(setup):
    """#650: a dungeon's paths are solid, dashed or dotted, and nothing said what each meant. The map's toolbar has
    a key, for the Warden and for players, on maps that have paths."""
    app, client = setup
    map_id, _ = create_map(client)
    reveal(client, map_entry_id(app, map_id))
    pages = [client.get(f'/maps/{map_id}/edit').get_data(as_text=True)]
    login(client, 2)
    pages.append(client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True))
    for page in pages:
        frame = page[page.index('class="map-frame" x-ref="frame"') : page.index('</iframe>')]
        key = frame[frame.index('class="map-bar-more map-legend"') : frame.index('</details>')]
        assert 'x-show="graph.edges?.length"' in key
        # The words of the article's Path type, in the order of its menu, each beside its line.
        places = [key.index(word) for word in ('Standard', 'Hidden', 'Conditional')]
        assert places == sorted(places)
        assert key.count('class="path-sample"') == 3 and 'stroke-dasharray' in key


def test_the_party_map_lists_the_maps_pins_it_was_shown_with_the_partys(setup):
    """#525: the Pins list had only the party's own pins; the map's pins (placed by the Warden) could be clicked on the
    map but weren't listed. Both are listed now, from the same data: the map's pins shown to the party, never the others."""
    app, client = setup
    map_id, graph = create_map(client)
    with app.app_context():
        rooms = {node.entry.title: node.entry_id for node in db.session.get(PointcrawlMap, map_id).nodes}
    reveal(client, map_entry_id(app, map_id))
    reveal(client, rooms['SECRET ROOM 0'])  # One pin shown; the other stays hidden.
    login(client, 2)
    assert (
        client.post(f'/party/1/map/{map_id}/pins', data={'x': 40, 'y': 60, 'title': 'Our camp', 'body': ''}).status_code
        == 200
    )
    page = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    shown = json.loads(unescape(re.search(r'data-graph="([^"]+)"', page)[1]))
    state = json.loads(unescape(re.search(r'data-state="([^"]+)"', page)[1]))
    assert [node['title'] for node in shown['nodes']] == ['SECRET ROOM 0'] and 'SECRET ROOM 1' not in page
    assert [pin['title'] for pin in state['pins']] == ['Our camp']
    pins = page[
        page.index('id="party-map-pins-title"') : page.index('</section>', page.index('id="party-map-pins-title"'))
    ]
    assert 'x-for="item in pinList"' in pins and '@click="selectListed(item)"' in pins
    assert 'x-show="item.kind === \'map\'">Warden</span>' in pins and 'x-show="!pinList.length"' in pins


def test_deleting_a_campaign_can_keep_its_parties(setup, monkeypatch):
    """Discord feedback: deleting a campaign also deleted its parties. Keep its parties (checked by default) leaves them
    without a campaign, as Remove party does: their characters, storage and notes stay; what they were shown of the
    campaign goes with it."""
    app, client = setup
    map_id, graph = create_map(client)
    reveal(client, map_entry_id(app, map_id))
    assert client.post('/party/1/notes', data={'title': 'Rumours', 'body': 'The mill burns.'}).status_code in (200, 302)
    login(client, 2)
    assert (
        client.post(f'/party/1/map/{map_id}/pins', data={'x': 1, 'y': 2, 'title': 'Our camp', 'body': ''}).status_code
        == 200
    )
    login(client, 1)
    page = client.post('/campaigns/1/delete', data={'version': 1}).get_data(as_text=True)
    box = page[page.index('name="keep_parties"') - 40 : page.index('</label>', page.index('name="keep_parties"'))]
    assert 'type="checkbox"' in box and 'checked' in box and 'Party 1' in box
    from app import socketio

    notified = []
    monkeypatch.setattr(socketio, 'emit', lambda event, payload, **kw: notified.append(kw.get('to') or kw.get('room')))
    assert (
        client.post('/campaigns/1/delete', data={'version': 1, 'confirm': 'delete', 'keep_parties': '1'}).status_code
        == 302
    )
    with app.app_context():
        assert db.session.get(Campaign, 1) is None and db.session.get(PointcrawlMap, map_id) is None
        party = db.session.get(Party, 1)
        assert party is not None and party.campaign_id is None
        assert db.session.get(Character, 1).party_id == 1 and json.loads(party.members) == [1]
        notes = [e.title for e in ContentEntry.query.filter_by(category='party_note')]
        assert 'Rumours' in notes and 'Our camp' in notes  # The pin's note stays, without its map.
        assert MapPin.query.count() == 0 and PartyPresentation.query.filter_by(party_id=1).count() == 2  # The notes.
    assert notified  # The party's members hear that what they were shown is gone.
    assert 'Party 1' in client.get('/campaigns/?view=parties').get_data(as_text=True)


def test_a_campaign_without_parties_asks_nothing_about_them(setup):
    app, client = setup
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Empty campaign'))
        db.session.commit()
    page = client.post('/campaigns/2/delete', data={'version': 1}).get_data(as_text=True)
    assert 'Delete campaign?' in page and 'keep_parties' not in page


def test_campaign_settings_ask_whether_to_keep_the_parties(setup):
    """The lobby's Delete campaign (the one Wardens use) keeps the parties unless Keep its parties is unchecked, and its
    confirmation says which."""
    from html import unescape as plain

    app, client = setup
    with app.app_context():
        db.session.add(Campaign(id=2, owner_id=1, name='Empty campaign'))
        db.session.commit()
    page = client.get('/campaigns/1/').get_data(as_text=True)
    form = page[
        page.index('class="campaign-danger-zone"') - 200 : page.index(
            '</form>', page.index('class="campaign-danger-zone"')
        )
    ]
    # Kept by default (a hidden field), and asked in the confirmation (its template).
    assert '<input type="hidden" name="keep_parties" value="1">' in form
    assert (
        '<template data-confirm-extra>' in form
        and 'name="keep_parties" value="1" checked' in form
        and 'Keep its parties' in form
    )
    assert 'Its parties are kept, without a campaign.' in plain(form)
    assert 'and its parties are permanently deleted. Characters are kept and leave their party.' in plain(
        form
    )  # Unchecked.
    empty = client.get('/campaigns/2/').get_data(as_text=True)
    form = empty[
        empty.index('class="campaign-danger-zone"') - 200 : empty.index(
            '</form>', empty.index('class="campaign-danger-zone"')
        )
    ]
    assert (
        'keep_parties' not in form
        and 'Its adventures, articles, drawings and backgrounds are permanently deleted.' in plain(form)
    )
    # The form as sent with the box checked keeps the party.
    assert (
        client.post('/campaigns/1/delete', data={'version': 1, 'confirm': 'delete', 'keep_parties': '1'}).status_code
        == 302
    )
    with app.app_context():
        assert db.session.get(Party, 1).campaign_id is None


def test_a_party_pin_keeps_the_colour_its_maker_chose(setup):
    """#533: Add pin > Title > Colour. A colour that isn't one of the few is the default red, as are older pins."""
    app, client = setup
    map_id, graph = create_map(client)
    reveal(client, map_entry_id(app, map_id))
    login(client, 2)
    colours = []
    for title, colour in (('Camp', 'green'), ('Ford', 'chartreuse'), ('Mill', None)):
        data = {'x': 1, 'y': 2, 'title': title, 'body': '', **({'color': colour} if colour else {})}
        response = client.post(f'/party/1/map/{map_id}/pins', data=data)
        assert response.status_code == 200
        colours = [pin['color'] for pin in response.get_json()['pins']]
    assert colours == ['green', 'red', 'red']
    with app.app_context():
        assert [pin.color for pin in MapPin.query.order_by(MapPin.id)] == ['green', 'red', 'red']
        db.session.query(MapPin).update({'color': None})  # A pin from before colours.
        db.session.commit()
    state = client.get(f'/party/1/map/{map_id}/state').get_json()
    assert [pin['color'] for pin in state['pins']] == ['red', 'red', 'red']
    page = client.get(f'/party/1/map/{map_id}/', follow_redirects=True).get_data(as_text=True)
    assert 'class="pin-colors"' in page and 'x-model="draft.color"' in page


def test_an_empty_characters_page_says_how_to_start(setup):
    """With no characters the page says what to do, not just two buttons over a blank page."""
    app, client = setup
    login(client, 4)  # No characters.
    page = client.get('/users/user4/characters/').text
    assert 'No characters yet. Create one, or import a character from a file.' in page
    assert 'Have a join code from your Warden?' in page
