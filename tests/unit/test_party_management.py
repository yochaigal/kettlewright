import re

import pytest

from app.models import Character, Party, PartyRoll, User, db
from tests.helpers import login


@pytest.fixture
def party_setup(app_with_babel):
    with app_with_babel.app_context():
        db.session.add_all([User(id=1, username='warden'), User(id=2, username='other')])
        db.session.add(
            Party(
                id=1,
                owner=1,
                name='Party',
                party_url='party',
                members='[1]',
                items='[]',
                containers='[{"id":0,"name":"Main","slots":10}]',
                join_code='join-secret',
            )
        )
        db.session.add(
            Character(
                id=1,
                owner=2,
                owner_username='other',
                url_name='member',
                name='Member',
                background='Test',
                party_id=1,
                items='[]',
                image_url='default-portrait.webp',
                containers='[]',
            )
        )
        db.session.commit()
    # Return outside the app context: requests made inside one share Flask-Login's cached user.
    return app_with_babel, app_with_babel.test_client()


def test_owner_can_remove_member_but_others_cannot(party_setup):
    app, client = party_setup
    path = '/party/remove-char/1/warden/party'
    assert client.post(path).status_code == 302
    login(client, 2)
    assert client.post(path).status_code == 403
    with app.app_context():
        assert db.session.get(Character, 1).party_id == 1
    login(client, 1)
    assert client.get(path).status_code == 405
    assert client.post(path).status_code == 200
    with app.app_context():
        assert db.session.get(Character, 1).party_id is None


def test_delete_requires_owner_post_and_clears_members(party_setup):
    app, client = party_setup
    login(client, 2)
    assert client.post('/party/delete/1').status_code == 403
    login(client, 1)
    with app.app_context():
        db.session.add(PartyRoll(party_id=1, character_name='Member', result='4 (d6)'))
        db.session.commit()
    assert client.get('/party/delete/1').status_code == 405
    assert client.post('/party/delete/1').status_code == 200
    with app.app_context():
        assert db.session.get(Party, 1) is None
        assert db.session.get(Character, 1).party_id is None
        assert PartyRoll.query.count() == 0


def test_the_warden_invites_players_and_manages_the_party(party_setup):
    app, client = party_setup
    login(client, 1)
    page = client.get('/users/warden/parties/party/').get_data(as_text=True)
    assert 'id="join-code-button"' in page
    assert 'id="party-invitation"' not in page
    assert 'Warden' in page
    assert page.index('id="inventory-container"') < page.index('id="party-roll-history"')
    # The party's actions say what they do on every screen: no label hidden on phones, no bare icons.
    side = page[page.index('class="party-side"') : page.index('class="party-stage"')]
    assert 'mobile-hidden' not in side
    invite = side.index('id="join-code-button"')
    assert side.index('Roll dice') < side.index('class="party-links"') < invite < side.index('Invite players')
    # What is set up now and then waits under Manage party.
    assert invite < side.index('<details class="party-manage">') < side.index('id="party-edit-button"')
    assert 'Latest 20 rolls' in page
    assert 'id="clear-roll-history"' in page
    login(client, 2)
    page = client.get('/users/warden/parties/party/').get_data(as_text=True)
    assert 'join-secret' not in page
    for warden_only in ('join-code-button', 'party-manage', 'party-edit-button', 'warden-dice-button'):
        assert warden_only not in page, warden_only
    assert 'id="party-roll-history"' in page
    assert 'id="clear-roll-history"' not in page
    with app.app_context():
        db.session.get(Character, 1).party_id = None
        db.session.commit()
    page = client.get('/users/warden/parties/party/').get_data(as_text=True)
    assert 'id="party-roll-history"' not in page


def test_each_reader_gets_their_own_sections(party_setup):
    """The sidebar lists the sections; on phones a bar has the most used ones and the rest are under More."""
    app, client = party_setup

    def sections(user_id):
        login(client, user_id)
        page = client.get('/users/warden/parties/party/').get_data(as_text=True)
        tabs = re.findall(r'class="party-nav-item" id="([\w-]+)-tab" role="tab"', page)
        panels = re.findall(r'<div id="([\w-]+)" class="party-tab-panel', page)
        assert sorted(tabs) == sorted(panels)  # Every section has its panel, and the other way round.
        bar = re.findall(r'data-party-tab="([\w-]+)-tab"', page)
        assert set(bar) <= set(tabs)
        return tabs, bar, 'id="party-more"' in page

    tabs, bar, more = sections(1)
    assert tabs == ['characters', 'procedures', 'monsters', 'journal', 'roll-history']
    assert bar == ['characters', 'procedures', 'journal'] and more
    tabs, bar, more = sections(2)
    assert tabs == ['characters', 'journal', 'roll-history'] and bar == tabs and more
    with app.app_context():
        db.session.get(Character, 1).party_id = None
        db.session.commit()
    assert sections(2) == (['characters'], [], False)  # An outsider: one section, so no bar.


def test_the_description_opens_the_characters_section(party_setup):
    app, client = party_setup
    login(client, 1)
    url = '/users/warden/parties/party/'
    assert 'class="party-about"' not in client.get(url).get_data(as_text=True)
    with app.app_context():
        db.session.get(Party, 1).description = 'They keep the **marsh road** lit.'
        db.session.commit()
    page = client.get(url).get_data(as_text=True)
    characters = page[page.index('<div id="characters"') :]
    assert characters.index('<strong>marsh road</strong>') < characters.index('id="party-members"')
