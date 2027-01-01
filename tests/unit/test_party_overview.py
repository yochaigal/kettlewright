import json
import re
from contextlib import suppress

import pytest
from sqlalchemy import text

from app import socketio
from app.lib import live_card
from app.models import Character, Party, User, db
from tests.helpers import cards_in, party_page


@pytest.fixture
def overview(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=i, username=f'user{i}') for i in range(1, 5)])
        db.session.add(
            Party(
                id=1,
                owner=1,
                name='Party',
                party_url='party',
                members='[1, 2]',
                subowners='[2, 3]',
                items='[]',
                containers='[{"id":0,"name":"Main","slots":10}]',
            )
        )
        for i in (1, 2):
            db.session.add(
                Character(
                    id=i,
                    owner=i + 1,
                    owner_username=f'user{i + 1}',
                    url_name=f'hero{i}',
                    name=f'Hero{i}',
                    background='Test',
                    party_id=1,
                    items='[]',
                    containers='[{"id":0,"name":"Main","slots":10}]',
                    hp=6,
                    hp_max=8,
                    strength=12,
                    strength_max=14,
                    dexterity=10,
                    dexterity_max=12,
                    willpower=9,
                    willpower_max=11,
                )
            )
        db.session.commit()
    clients = {}
    sockets = {}
    for i in range(1, 5):
        client = app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = str(i)
            session['_fresh'] = True
        clients[i] = client
        sockets[i] = socketio.test_client(app, flask_test_client=client)
    yield app, clients, sockets
    for socket in sockets.values():
        socket.disconnect()


STAT_URL = '/party/1/members/1/stat'


def news(socket):
    """What this connection has been told of its party: one change."""
    (told,) = socket.get_received()
    assert told['name'] == 'party_members_changed'
    return told['args'][0]


@pytest.mark.parametrize('user_id', [1, 2])
@pytest.mark.parametrize('stat,value', [('hp', 0), ('strength', 8), ('dexterity', 7), ('willpower', 6)])
def test_warden_and_character_owner_can_edit(overview, user_id, stat, value):
    app, clients, sockets = overview
    assert clients[user_id].post(STAT_URL, data={'stat': stat, 'value': value}).status_code == 204
    with app.app_context():
        character = db.session.get(Character, 1)
        assert getattr(character, stat) == value
        assert character.hp_max == 8
        assert db.session.get(Character, 2).hp == 6
    for recipient in (1, 2, 3):
        change = news(sockets[recipient])
        (card,) = change.pop('cards')
        assert change == {'party_id': 1, 'characters': [1], 'members': False}
        assert card['id'] == 1 and card['stats'][stat][0] == value
    assert sockets[4].get_received() == []


def test_other_players_and_outsiders_cannot_edit(overview):
    app, clients, sockets = overview
    assert app.test_client().post(STAT_URL, data={'stat': 'hp', 'value': 0}).status_code == 302
    for user_id in (3, 4):
        assert clients[user_id].post(STAT_URL, data={'stat': 'hp', 'value': 0}).status_code == 403
    assert clients[1].get(STAT_URL).status_code == 405
    with app.app_context():
        assert db.session.get(Character, 1).hp == 6
    assert all(socket.get_received() == [] for socket in sockets.values())


@pytest.mark.parametrize(
    'data',
    [
        {'stat': 'hp', 'value': -1},
        {'stat': 'hp', 'value': 9},
        {'stat': 'hp', 'value': '1.5'},
        {'stat': 'hp', 'value': ''},
        {'stat': 'hp'},
        {'stat': 'hp_max', 'value': 20},
        {'stat': 'owner', 'value': 1},
        {'stat': 'dead', 'value': 1},
    ],
)
def test_invalid_stats_do_not_write_or_broadcast(overview, data):
    app, clients, sockets = overview
    assert clients[1].post(STAT_URL, data=data).status_code == 400
    with app.app_context():
        assert db.session.get(Character, 1).hp == 6
        assert db.session.get(Character, 1).hp_max == 8
    assert all(socket.get_received() == [] for socket in sockets.values())


@pytest.mark.parametrize(
    'path,user_id,snapshot',
    [
        (STAT_URL, 1, '/party/1/members'),
        ('/charedit/user2/hero1/stat', 2, '/charedit/user2/hero1/stats'),
    ],
)
def test_csrf_is_required_and_valid_token_works(overview, path, user_id, snapshot):
    app, clients, _ = overview
    app.config['WTF_CSRF_ENABLED'] = True
    assert clients[user_id].post(path, data={'stat': 'hp', 'value': 0}).status_code == 400
    html = clients[user_id].get(snapshot).get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
    assert clients[user_id].post(path, data={'stat': 'hp', 'value': 0, 'csrf_token': token}).status_code == 204


def test_stale_membership_cannot_edit_or_display_character(overview):
    app, clients, sockets = overview
    with app.app_context():
        db.session.get(Character, 1).party_id = None
        db.session.commit()
    assert clients[1].post(STAT_URL, data={'stat': 'hp', 'value': 0}).status_code == 404
    assert b'Hero1' not in clients[1].get('/party/1/members').data
    assert sockets[2].get_received() == []
    assert news(sockets[1]) == {'party_id': 1, 'characters': [1], 'members': True}


def test_member_snapshot_and_controls(overview):
    app, clients, _ = overview
    assert app.test_client().get('/party/1/members').status_code == 302
    for user_id, count in ((1, 8), (2, 4), (3, 4), (4, 0)):
        response = clients[user_id].get('/party/1/members')
        assert response.status_code == 200
        assert response.headers['Cache-Control'] == 'no-store'
        assert response.data.count(b'class="quick-stat-form"') == count
    page = clients[1].get('/users/user1/parties/party/').get_data(as_text=True)
    assert 'data-members-url="/party/1/members"' in page
    edit = clients[1].get('/party/edit/user1/party').get_data(as_text=True)
    assert 'src="/static/images/portraits/default-portrait.webp?v=' in edit


def test_hp_is_drawn_as_a_share_of_its_maximum(overview):
    app, clients, _ = overview
    bars = re.compile(r'class="party-member-stat is-hp"[^>]* style="--hp: (\d+)%"')
    page = clients[1].get('/party/1/members').get_data(as_text=True)
    assert bars.findall(page) == ['75', '75']  # 6 of 8. The other stats have no bar.
    with app.app_context():
        db.session.get(Character, 1).hp = 0
        db.session.get(Character, 2).hp_max = 0
        db.session.commit()
    page = clients[2].get('/party/1/members').get_data(as_text=True)
    assert bars.findall(page) == ['0']  # Without a maximum there is no share to draw.
    assert page.count('class="party-member-stat is-hp"') == 2


def test_rest_and_inventory_changes_refresh_overview(overview):
    app, clients, sockets = overview
    assert clients[2].post('/charedit/rest/user2/hero1').status_code == 200
    assert sockets[1].get_received()[0]['name'] == 'party_members_changed'
    assert b'value="8"' in clients[1].get('/party/1/members').data
    with app.app_context():
        db.session.get(Character, 1).items = json.dumps([{'name': 'Shield', 'tags': ['1 Armor'], 'location': 0}])
        db.session.commit()
    assert sockets[1].get_received()[0]['name'] == 'party_members_changed'
    assert b'Armor</span><span>1' in clients[1].get('/party/1/members').data


def test_rollback_does_not_broadcast_or_leak_into_next_commit(overview):
    app, _, sockets = overview
    with app.app_context():
        db.session.get(Character, 1).hp = 0
        db.session.flush()
        db.session.rollback()
        db.session.get(User, 1).username = 'renamed'
        db.session.commit()
    assert all(socket.get_received() == [] for socket in sockets.values())


@pytest.mark.parametrize('stat', ['hp', 'strength', 'dexterity', 'willpower'])
@pytest.mark.parametrize('editor', [1, 2])
def test_character_sheet_quick_edit_allows_owner_and_warden_and_broadcasts(overview, stat, editor):
    app, clients, sockets = overview
    path = '/charedit/user2/hero1/stat'
    data = {'stat': stat, 'value': 0}
    assert app.test_client().post(path, data=data).status_code == 302
    for user_id in (3, 4):
        assert clients[user_id].post(path, data=data).status_code == 403
    assert clients[editor].post(path, data=data).status_code == 204
    with app.app_context():
        assert getattr(db.session.get(Character, 1), stat) == 0
    assert sockets[1].get_received()[0]['name'] == 'party_members_changed'
    assert sockets[4].get_received() == []


def test_character_quick_edit_also_works_without_a_party(overview):
    app, clients, _ = overview
    with app.app_context():
        db.session.get(Character, 1).party_id = None
        db.session.commit()
    saved = clients[2].post('/charedit/user2/hero1/stat', data={'stat': 'hp', 'value': 3})
    assert saved.status_code == 204 and cards_in(saved)[1]['hp'] == 3
    page = clients[2].get('/users/user2/characters/hero1/').get_data(as_text=True)
    assert page.count('class="sheet-stat-form"') == 12
    assert 'id="character-quick-hp"' in page
    for client in (app.test_client(), clients[1]):
        page = client.get('/users/user2/characters/hero1/').get_data(as_text=True)
        assert 'class="quick-stat-form"' not in page
        assert 'id="hp-view-text"' in page


def test_character_snapshot_preserves_effective_hp_and_rest_editor(overview):
    app, clients, _ = overview
    with app.app_context():
        db.session.get(Character, 1).panicked = True
        db.session.commit()
    snapshot = clients[2].get('/charedit/user2/hero1/stats')
    assert snapshot.headers['Cache-Control'] == 'no-store'
    assert b'Available HP: 0' in snapshot.data
    assert b'value="6"' in snapshot.data
    assert clients[3].post('/charedit/rest/user2/hero1').status_code == 403
    assert clients[1].post('/charedit/rest/user2/hero1').status_code == 200
    rest = clients[2].post('/charedit/rest/user2/hero1')
    assert rest.data.count(b'class="sheet-stat-form"') == 12
    assert b'/charedit/user2/hero1/stats' in rest.data
    assert b'value="8"' in rest.data


def test_the_party_page_s_other_sections_come_when_their_tabs_are_opened(overview):
    _, clients, _ = overview
    page = clients[1].get('/users/user1/parties/party/').get_data(as_text=True)
    assert 'id="party-members"' in page  # Characters, the one on show.
    # What each one shows, and not the others'.
    marks = {
        'procedures': 'class="wilderness-tiles"',
        'monsters': 'class="monster-roster"',
        'journal': 'id="party-journal"',
        'roll-history': 'id="party-roll-history"',
    }
    for name, mark in marks.items():
        panel = page.split(f'<div id="{name}" class="party-tab-panel', 1)[1].split('class="party-tab-panel', 1)[0]
        assert f'data-section="/party/1/section/{name}"' in panel
        response = clients[1].get(f'/party/1/section/{name}')
        assert response.headers['Cache-Control'] == 'no-store'
        shown = response.get_data(as_text=True)
        assert '<html' not in shown
        for other in marks.values():
            assert other not in page and (other in shown) == (other == mark), (name, other)


def test_who_may_open_each_section_of_the_party_page(overview):
    app, clients, _ = overview
    warden, member, stranger = clients[1], clients[2], clients[4]
    for name, for_the_party in (('procedures', 403), ('monsters', 403), ('journal', 200), ('roll-history', 200)):
        url = f'/party/1/section/{name}'
        assert warden.get(url).status_code == 200, name
        assert member.get(url).status_code == for_the_party, name
        assert stranger.get(url).status_code == 403, name
        assert app.test_client().get(url).status_code == 302, name
    assert warden.get('/party/1/section/jobs').status_code == 404  # Outside a campaign there is no job board.
    assert warden.get('/party/1/section/nothing').status_code == 404
    assert warden.get('/party/99/section/journal').status_code == 404


def test_initial_party_page_filters_private_rolls_and_warden_controls(overview):
    from app.models import PartyRoll

    app, clients, sockets = overview
    with app.app_context():
        db.session.add_all(
            [
                PartyRoll(party_id=1, character_name='Hero1', result='public-roll'),
                PartyRoll(party_id=1, character_name='user1', result='private-warden-roll', private_user_id=1),
            ]
        )
        db.session.commit()
    for user_id in (1, 2, 3, 4):
        html = party_page(clients[user_id], '/users/user1/parties/party/')
        assert ('private-warden-roll' in html) == (user_id == 1)
        assert ('id="warden-dice"' in html) == (user_id == 1)
        assert ('public-roll' in html) == (user_id in (1, 2, 3))


def test_tools_only_lists_owned_parties(overview):
    app, clients, sockets = overview
    with app.app_context():
        db.session.add(Party(id=2, owner=4, name='Secret other party', party_url='other'))
        db.session.commit()
    owner_html = clients[1].get('/tools/').get_data(as_text=True)
    assert 'id="warden-roll-party"' in owner_html
    assert '<option value="1">Party</option>' in owner_html
    assert 'Secret other party' not in owner_html
    assert 'id="tools-attach-dialog"' in owner_html
    assert 'value="/parties/1/monsters"' in owner_html
    assert 'id="tools-monster-search"' in owner_html
    assert 'id="tools-bestiary-panel"' not in owner_html
    player_html = clients[2].get('/tools/').get_data(as_text=True)
    assert '<option value="1">' not in player_html
    anonymous_html = app.test_client().get('/tools/').get_data(as_text=True)
    assert 'id="warden-dice"' not in anonymous_html
    assert 'id="tools-attach-dialog"' not in anonymous_html
    assert 'id="tools-monster-search"' in anonymous_html
    for key in ('setting', 'seeds', 'bestiary', 'spellbooks', 'characters'):
        assert f'id="{key}-tab"' in owner_html
        assert f'id="{key}-tab"' in anonymous_html
    assert 'id="category-buttons"' not in anonymous_html


def test_warden_roll_accepts_csrf_from_rendered_form(overview):
    app, clients, sockets = overview
    app.config['WTF_CSRF_ENABLED'] = True
    response = clients[1].get('/users/user1/parties/party/')
    assert response.headers['Cache-Control'] == 'no-store'
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', response.get_data(as_text=True))[1]
    result = clients[1].post('/warden/roll', data={'party_id': 1, 'kind': 'fate', 'csrf_token': token})
    assert result.status_code == 200
    assert 1 <= result.json['values'][0] <= 6


def test_tools_attach_uses_catalog_template_and_rendered_csrf(overview):
    from app.lib.monsters import localized_monster_catalog
    from app.models import Companion

    app, clients, _ = overview
    app.config['WTF_CSRF_ENABLED'] = True
    page = clients[1].get('/tools/').text
    templates = json.loads(re.search(r'<script id="tools-monster-catalog"[^>]*>(.*?)</script>', page, re.S)[1])
    with app.test_request_context('/'):
        assert templates == localized_monster_catalog()
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)[1]
    response = clients[1].post('/parties/1/monsters', data={'template': 'creeping-vines', 'csrf_token': token})
    assert response.status_code == 302
    companion_id = int(response.location.rsplit('/', 1)[1])
    with app.app_context():
        monster = db.session.get(Companion, companion_id)
        assert monster.party_id == 1 and monster.kind == 'monster'
        assert monster.role == templates['creeping-vines']['name']
        assert monster.hp == templates['creeping-vines']['hp']


def test_a_party_change_names_every_character_and_who_came(overview):
    app, clients, sockets = overview
    with app.app_context():
        db.session.get(Character, 1).hp = 1
        db.session.flush()  # Two writes in one save: one event, with both.
        db.session.get(Character, 2).hp = 2
        db.session.commit()
    change = news(sockets[1])
    assert [(card['id'], card['hp']) for card in change.pop('cards')] == [(1, 1), (2, 2)]
    assert change == {'party_id': 1, 'characters': [1, 2], 'members': False}
    with app.app_context():
        db.session.get(Party, 1).members = '[2]'
        db.session.commit()
    assert news(sockets[1]) == {'party_id': 1, 'characters': [], 'members': True}


def carrying(*names, **more):
    return json.dumps([{'id': name, 'name': name, 'tags': [], 'location': 0, **more} for name in names])


@pytest.mark.parametrize(
    'change',
    [
        {'hp': 3},
        {'hp_max': 12, 'strength': 4, 'dexterity_max': 18},
        {'hp_max': 0},
        {'gold': 250},
        {'items': carrying('Sword', tags=['d8', '1 Armor'])},
        {'items': carrying(*'abcdefghij')},  # A full inventory: no HP.
        {'panicked': True, 'items': carrying('Sword', tags=['d8'])},
        {'deprived': True, 'dead': True, 'gold': 5},
        {'notes': 'Owes Hero2 a drink', 'scars': 'A limp'},  # Only on the sheet.
    ],
)
def test_the_news_of_a_change_brings_the_numbers_that_every_page_shows(overview, change):
    app, clients, sockets = overview
    with app.app_context():
        for field, value in change.items():
            setattr(db.session.get(Character, 1), field, value)
        db.session.commit()
    (card,) = news(sockets[1])['cards']

    # The party page, for someone who only reads this character's.
    page = clients[3].get('/party/1/members').get_data(as_text=True)
    member = page.split('data-character-id="1"')[1].split('</article>')[0]
    assert f'data-state="{card["state"]}"' in member
    shown = re.findall(r'data-stat="(\w+)".*?</span>\s*<span[^>]*>([^<]*)</span>\s*</div>', member, re.S)
    texts = {key: text for key, (_, _, text) in card['stats'].items()}
    assert dict(shown) == {**texts, 'armor': card['armor'], 'gold': str(card['gold'])}
    share = re.search(r'--hp: (\d+)%', member)
    most = card['stats']['hp'][1]
    assert share is None if most == 0 else int(share[1]) == round(100 * card['hp'] / most)
    with app.test_request_context():
        assert f'>{live_card.free_slots()[card["free"]]}</p>' in member

    # Its sheet.
    sheet = clients[2].get('/charedit/user2/hero1/stats').get_data(as_text=True)
    assert f'data-state="{card["state"]}"' in sheet
    inputs = {key: int(value) for key, value in re.findall(r'id="character-quick-(\w+)"[^>]* value="(\d+)"', sheet)}
    numbers = {key: value for key, (value, _, _) in card['stats'].items()}
    most = {f'{key}_max': value for key, (_, value, _) in card['stats'].items()}
    assert inputs == {**numbers, **most, 'gold': card['gold']}
    assert f'</i> {card["armor"]}</p>' in sheet

    # The whiteboard: its tokens, and its dice roller.
    actors = clients[2].get('/party/1/shared-map/actors').json
    for kind in ('stats', 'rollActors'):
        (known,) = [actor for actor in actors[kind] if actor['id'] == '1']
        assert card['board'][kind].items() <= known.items()
    (token,) = [actor for actor in actors['stats'] if actor['id'] == '1']
    assert token['state'] == card['state']


@pytest.mark.parametrize('change', [{'name': 'Heroine'}, {'hp': 1, 'image_url': 'knight.webp'}, {'party_id': None}])
def test_a_page_has_to_ask_for_what_the_news_does_not_say(overview, change):
    app, _, sockets = overview
    with app.app_context():
        db.session.get(Character, 2).hp = 5
        for field, value in change.items():
            setattr(db.session.get(Character, 1), field, value)
        db.session.flush()
        db.session.get(Character, 1).hp = 2  # Two writes in one save.
        db.session.commit()
    change = news(sockets[1])
    assert change['characters'] == [1, 2] and 'cards' not in change


def test_the_news_has_what_someone_else_saved_meanwhile(overview):
    app, _, sockets = overview
    with app.app_context():
        character = db.session.get(Character, 1)
        assert character.hp == 6
        db.session.execute(text('UPDATE characters SET hp = 2 WHERE id = 1'))  # As another worker does.
        character.gold = 30
        db.session.commit()
    (card,) = news(sockets[1])['cards']
    assert card['stats']['hp'] == [2, 8, '2/8'] and card['gold'] == 30


def test_the_news_has_no_numbers_that_were_undone(overview):
    """A Discord command that fails halfway is undone, and the rest of that save goes on."""
    app, _, sockets = overview
    with app.app_context():
        with suppress(ValueError), db.session.begin_nested():
            db.session.get(Character, 1).hp = 0
            db.session.flush()
            raise ValueError
        db.session.get(Character, 1).gold = 7
        db.session.commit()
    (card,) = news(sockets[1])['cards']
    assert (card['hp'], card['gold']) == (6, 7)


def test_whoever_changes_a_character_has_its_numbers_in_the_answer(overview):
    _, clients, sockets = overview
    for value, (user, url) in enumerate([(1, STAT_URL), (2, '/charedit/user2/hero1/stat')]):
        card = cards_in(clients[user].post(url, data={'stat': 'hp', 'value': value}))[1]
        assert card['stats']['hp'] == [value, 8, f'{value}/8']
        (told,) = news(sockets[3])['cards']
        del told['board']  # Its items' names can make it long, and only the whiteboard has a use for it.
        assert card == told


def test_an_answer_has_no_numbers_when_they_are_not_all_or_too_many(app):
    cards = {character: {'id': character, 'board': {}} for character in (1, 2, 3)}
    for saves, told in [
        ([{1: cards[1]}], [1]),
        ([{1: cards[1]}, {2: cards[2]}], [1, 2]),
        ([cards], []),
        ([{1: cards[1], 2: None}], []),
        ([{1: None}, {1: cards[1]}], []),
    ]:
        with app.test_request_context():
            for saved in saves:
                live_card.keep(saved)
            answer = live_card.headers()
        assert [
            card['id'] for card in json.loads(answer.get('HX-Trigger', '{"character-cards": []}'))['character-cards']
        ] == told


def test_an_open_wiki_page_checks_that_its_reader_still_may_read_it(overview):
    app, clients, sockets = overview
    url = '/party/1/wiki/access'
    assert [clients[user].get(url).status_code for user in (1, 2, 3, 4)] == [204, 204, 204, 403]
    assert f'data-access-url="{url}"' in clients[2].get('/party/1/wiki/').text
    with app.app_context():
        db.session.get(Character, 1).party_id = None  # Leaves the party.
        db.session.commit()
    assert clients[2].get(url).status_code == 403
    assert app.test_client().get(url).status_code == 302
