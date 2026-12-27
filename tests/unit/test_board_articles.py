"""The Warden's articles beside the whiteboard: list, search, read and reveal (app/lib/board_articles.py)."""

import json

import pytest

from app.lib.board_articles import NOTE, note_text
from app.lib.campaign_parties import create_campaign, create_party
from app.lib.rich_content import render_content
from app.models import Character, ContentEntry, Module, PartyPresentation, User, db
from tests.helpers import clients_for, login


@pytest.fixture
def board(app_with_babel):
    """Warden 1 runs a campaign with a party; 2 plays in it; 3 runs another campaign."""
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=i, username=f'user{i}', email=f'{i}@example.com') for i in (1, 2, 3)])
        db.session.flush()
        campaign, other = (create_campaign(owner, 'The Marsh', with_party=False) for owner in (1, 3))
        db.session.flush()
        party = create_party(campaign, 'Lamplighters')
        module = Module(campaign=campaign, title='The Drowned Mill')
        db.session.add(module)
        db.session.flush()

        def entry(owner, home, title, body, **more):
            item = ContentEntry(owner_id=owner, campaign_id=home.id, title=title, body=body, **more)
            db.session.add(item)
            db.session.flush()
            return item

        mill = entry(
            1, campaign, 'The Mill', 'Its wheel turns. See [[Miller Osk]].', category='location', module_id=module.id
        )
        osk = entry(
            1,
            campaign,
            'Miller Osk',
            'He hides a **silver key** in the flour.',
            category='npc',
            module_id=module.id,
            parent_id=mill.id,
        )
        foreign = entry(3, other, 'Silver key', 'Not yours.', category='npc')
        db.session.add(
            Character(id=1, name='Ada', background='Scout', owner=2, party_id=party.id, items='[]', containers='[]')
        )
        party.members = json.dumps([1])
        db.session.add(PartyPresentation(entry=mill, party_id=party.id, title=mill.title, body=mill.body))
        db.session.commit()
        ids = dict(party=party.id, mill=mill.id, osk=osk.id, foreign=foreign.id)
    return app, ids


def test_the_campaigns_articles_are_listed_with_what_the_party_has_seen(board):
    app, ids = board
    data = login(app.test_client(), 1).get(f'/party/{ids["party"]}/shared-map/articles').get_json()
    (section,) = data['sections']
    assert section['title'] == 'The Drowned Mill'
    assert [(i['title'], i['depth'], i['revealed']) for i in section['items']] == [
        ('The Mill', 0, True),
        ('Miller Osk', 1, False),
    ]


def test_search_finds_titles_first_and_then_the_text_with_its_words(board):
    app, ids = board
    warden = login(app.test_client(), 1)
    search = lambda q: warden.get(f'/party/{ids["party"]}/shared-map/articles', query_string={'q': q}).get_json()[
        'results'
    ]
    assert [i['id'] for i in search('mill')] == [ids['osk'], ids['mill']]  # Starts with it, then has it.
    (found,) = search('SILVER key')
    assert found['id'] == ids['osk'] and 'silver key in the flour' in found['snippet']  # Never another campaign's.
    assert search('griffin') == []


def test_an_article_is_read_with_its_links_and_what_is_in_it(board):
    app, ids = board
    warden = login(app.test_client(), 1)
    data = warden.get(f'/party/{ids["party"]}/shared-map/articles/{ids["mill"]}').get_json()
    assert f'/wiki/{ids["osk"]}/' in data['html'] and [i['id'] for i in data['inside']] == [ids['osk']]
    assert data['revealed'] is True and data['edit_url'] == f'/materials/{ids["mill"]}/edit'
    assert warden.get(f'/party/{ids["party"]}/shared-map/articles/{ids["foreign"]}').status_code == 404


def test_the_warden_reveals_and_hides_from_the_board(board):
    app, ids = board
    url = f'/party/{ids["party"]}/shared-map/articles/{ids["osk"]}/reveal'
    clients = clients_for(app, [1, 2])
    page = f'/party/{ids["party"]}/materials/{ids["osk"]}'
    assert clients[2].get(page).status_code == 404
    assert clients[1].post(url, json={'revealed': 'yes'}).status_code == 400
    for _again in range(2):  # Twice is the same as once.
        assert clients[1].post(url, json={'revealed': True}).get_json() == {'id': ids['osk'], 'revealed': True}
    assert clients[2].get(page).status_code == 200
    assert clients[1].post(url, json={'revealed': False}).status_code == 200
    assert clients[2].get(page).status_code == 404


def test_players_and_other_wardens_get_none_of_it(board):
    app, ids = board
    base = f'/party/{ids["party"]}/shared-map/articles'
    for client in clients_for(app, [2, 3]).values():
        assert client.get(base).status_code == 403
        assert client.get(f'{base}?q=key').status_code == 403
        assert client.get(f'{base}/{ids["osk"]}').status_code == 403
        assert client.post(f'{base}/{ids["osk"]}/reveal', json={'revealed': True}).status_code == 403
    board_page = f'/party/{ids["party"]}/shared-map'
    assert 'id="board-docs"' in login(app.test_client(), 1).get(board_page).get_data(as_text=True)
    player = login(app.test_client(), 2).get(board_page)
    assert player.status_code == 200 and 'board-docs' not in player.get_data(as_text=True)


def test_a_party_without_a_campaign_has_no_articles(board):
    app, ids = board
    with app.app_context():
        alone = create_party(None, 'Loose Ends', owner_id=1)
        db.session.commit()
        party_id = alone.id
    warden = login(app.test_client(), 1)
    assert warden.get(f'/party/{party_id}/shared-map/articles').get_json() == {'sections': []}
    assert warden.get(f'/party/{party_id}/shared-map/articles/{ids["mill"]}').status_code == 404
    assert 'This party is in no campaign' in warden.get(f'/party/{party_id}/shared-map').get_data(as_text=True)


def test_an_article_comes_with_its_text_for_a_note(board):
    app, ids = board
    warden = login(app.test_client(), 1)
    data = warden.get(f'/party/{ids["party"]}/shared-map/articles/{ids["osk"]}').get_json()
    assert data['note'] == 'He hides a silver key in the flour.'
    page = warden.get(f'/party/{ids["party"]}/shared-map').get_data(as_text=True)
    assert (
        page.count(f'"articlesUrl": "/party/{ids["party"]}/shared-map/articles"') == 2
    )  # The panel's and the board's.
    player = login(app.test_client(), 2).get(f'/party/{ids["party"]}/shared-map').get_data(as_text=True)
    assert '"articlesUrl": null' in player


def test_a_notes_text_keeps_its_lines_and_is_cut_at_a_word(app_with_babel):
    body = '# Traps\n\nMind the *step*.\nIt creaks.\n\n- one\n- two\n\n| d4 | What |\n|---|---|\n| 1 | Rats & mice |'
    assert note_text(str(render_content(body))) == (
        'Traps\n\nMind the step.\nIt creaks.\n\n• one\n• two\n\nd4  What\n1  Rats & mice'
    )
    long = note_text('<p>' + 'word ' * 500 + '</p>')
    assert len(long) <= NOTE + 1 and long.endswith('word…')
    assert note_text('') == ''
