import json
import re
from unittest.mock import patch

import pytest
from app.models import Character, Companion, Party, User, db
from app.lib.companions import catalog, import_pet, new_hireling, pet_data

CONTAINERS = '[{"id":0,"name":"Main","slots":10}]'


@pytest.fixture
def world(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=i, username=f'keeper{i}') for i in range(1, 5)])
        db.session.add(
            Party(
                id=1,
                owner=1,
                owner_username='keeper1',
                name='Expedition',
                party_url='expedition',
                members='[1,2]',
                subowners='[2,3]',
                items='[]',
                containers=CONTAINERS,
            )
        )
        for i in (1, 2):
            db.session.add(
                Character(
                    id=i,
                    name=f'Hero{i}',
                    owner=i + 1,
                    owner_username=f'keeper{i + 1}',
                    url_name=f'hero{i}',
                    background='Prowler',
                    party_id=1,
                    items='[]',
                    containers=CONTAINERS,
                    hp=3,
                    hp_max=6,
                    strength=8,
                    strength_max=11,
                    dexterity=9,
                    dexterity_max=12,
                    willpower=10,
                    willpower_max=13,
                )
            )
        db.session.commit()
        h = new_hireling(db.session.get(Party, 1), 'Bodyguard')
        h.id = 1
        db.session.add(h)
        pet = import_pet(pet_data(catalog('pet')['Hollow Wolf'], db.session.get(Character, 1)))
        pet.id = 2
        pet.character_id = 1
        db.session.add_all([h, pet])
        db.session.commit()
    clients = {}
    for i in range(1, 5):
        client = app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = str(i)
            session['_fresh'] = True
        clients[i] = client
    return app, clients


def test_hireling_rolls_and_all_marketplace_roles(app_with_babel):
    with app_with_babel.app_context():
        templates = catalog('hireling')
        assert len(templates) == 12
        assert {t['name']: t['daily_cost'] for t in templates} == {
            'Alchemist': 30,
            'Animal Handler': 5,
            'Blacksmith': 15,
            'Bodyguard': 10,
            'Local Guide': 5,
            'Lockpick': 10,
            'Navigator': 10,
            'Sailor': 5,
            'Scholar': 20,
            'Tracker': 5,
            'Trapper': 5,
            'Veteran Bodyguard': 20,
        }
        for template in templates:
            with patch('app.lib.companions.randint', return_value=4) as roll:
                h = new_hireling(Party(name='Test'), template['name'])
            assert roll.call_count == 10
            assert h.hp == h.hp_max == 4
            assert h.strength == h.dexterity == h.willpower == 12
            assert h.daily_cost == template['daily_cost']
            assert any(it['name'] == 'Rations' for it in json.loads(h.items))


@pytest.mark.parametrize('user,status', [(1, 204), (2, 204), (3, 204), (4, 403)])
def test_shared_hireling_permissions(world, user, status):
    _, clients = world
    assert clients[user].post('/companions/1/stat', data=dict(stat='hp', value=0)).status_code == status


def test_restricted_hireling_and_stale_member(world):
    app, clients = world
    with app.app_context():
        db.session.get(Companion, 1).shared = False
        db.session.commit()
    assert clients[2].post('/companions/1/stat', data=dict(stat='hp', value=0)).status_code == 403
    assert clients[1].post('/companions/1/stat', data=dict(stat='hp', value=0)).status_code == 204
    with app.app_context():
        db.session.get(Companion, 1).shared = True
        db.session.get(Character, 1).party_id = None
        db.session.commit()
    assert clients[2].post('/companions/1/stat', data=dict(stat='hp', value=0)).status_code == 403


def test_pet_is_only_editable_by_owner(world):
    _, clients = world
    for uid in (1, 3, 4):
        assert clients[uid].post('/companions/2/stat', data=dict(stat='hp', value=0)).status_code == 403
    assert clients[2].post('/companions/2/stat', data=dict(stat='hp', value=0)).status_code == 204
    assert clients[2].post('/companions/2/stat', data=dict(stat='hp', value=6)).status_code == 400


def test_pages_and_creation(world):
    app, clients = world
    assert clients[1].get('/parties/1/hirelings/add').status_code == 200
    assert clients[2].get('/characters/1/pets/add').status_code == 200
    assert clients[1].get('/companions/1').status_code == 200
    assert clients[2].get('/companions/2').status_code == 200
    assert b'party-hirelings' in clients[1].get('/users/keeper1/parties/expedition/').data
    assert b'character-pets' in clients[2].get('/users/keeper2/characters/hero1/').data
    assert clients[4].get('/companions/1').status_code == 403
    assert clients[2].post('/parties/1/hirelings/add', data=dict(template='Alchemist')).status_code == 403
    assert clients[1].post('/parties/1/hirelings/add', data=dict(template='Alchemist', name='Ada')).status_code == 302
    assert (
        clients[2].post('/characters/1/pets/add', data=dict(template='Raven Familiar', name='Ink')).status_code == 302
    )
    assert clients[2].post('/hirelings/1/pets/add', data=dict(template='Custom', name='Cat')).status_code == 404
    with app.app_context():
        assert Companion.query.filter_by(name='Ada').one().daily_cost == 30
        assert Companion.query.filter_by(name='Ink').one().strength == 3


def test_csrf_and_delete(world):
    app, clients = world
    app.config['WTF_CSRF_ENABLED'] = True
    for path in ('/companions/1/delete', '/companions/1/stat', '/companions/1/inventory', '/companions/1/transfer'):
        assert clients[2].post(path).status_code == 400
    html = clients[1].get('/companions/1').get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)[1]
    assert clients[1].post('/companions/1/delete', data={'csrf_token': token}).status_code == 302
    with app.app_context():
        assert db.session.get(Companion, 1) is None
        assert db.session.get(Companion, 2) is not None


def test_transfers_keep_metadata_and_enforce_capacity_and_ownership(world):
    app, clients = world
    item = dict(
        id='relic',
        name='Relic',
        tags=['charges', 'petty'],
        charges=1,
        max_charges=3,
        armor_active=False,
        description='Magic',
        location=0,
    )
    with app.app_context():
        db.session.get(Character, 1).items = json.dumps([item])
        db.session.commit()
    transfer = dict(direction='in', source_item='character:1|relic', location=0)
    assert clients[3].post('/companions/1/transfer', data=transfer).status_code == 403
    assert clients[2].post('/companions/1/transfer', data=transfer).status_code == 302
    with app.app_context():
        assert json.loads(db.session.get(Character, 1).items) == []
        assert item in json.loads(db.session.get(Companion, 1).items)
    assert (
        clients[2]
        .post('/companions/1/transfer', data=dict(direction='out', destination='character:1|0', item_id='relic'))
        .status_code
        == 302
    )
    with app.app_context():
        assert json.loads(db.session.get(Character, 1).items) == [item]
        item['tags'] = ['bulky']
        db.session.get(Character, 1).items = json.dumps([item])
        db.session.get(Companion, 1).containers = '[{"id":0,"name":"Main","slots":0}]'
        db.session.commit()
    assert clients[2].post('/companions/1/transfer', data=transfer).status_code == 400
    with app.app_context():
        assert len(json.loads(db.session.get(Character, 1).items)) == 1


def test_manual_familiars_and_nightmare(app_with_babel):
    with app_with_babel.app_context():
        c = Character(
            name='Witch',
            hp=2,
            hp_max=6,
            strength=9,
            strength_max=12,
            dexterity=11,
            dexterity_max=11,
            willpower=8,
            willpower_max=13,
        )
        nightmare = import_pet(pet_data(catalog('pet')['Living Nightmare'], c))
        raven = import_pet(pet_data(catalog('pet')['Raven Familiar'], c))
        assert nightmare.hp == 2 and nightmare.hp_max == 6
        assert nightmare.strength == 9 and nightmare.strength_max == 12
        assert raven.hp == 8 and raven.willpower == 13


def test_pet_export_import_and_print(world):
    app, clients = world
    with app.app_context():
        c = db.session.get(Character, 1)
        data = json.loads(c.toJSON())
        assert data['pets'][0]['name'] == 'Hollow Wolf'
        form = {k: json.dumps(v) if isinstance(v, (list, bool)) else v for k, v in data.items() if v is not None}
    form['gold'] = 0
    assert clients[2].post('/new_from_json/', data=form).status_code == 302
    with app.app_context():
        imported = Character.query.order_by(Character.id.desc()).first()
        assert imported.pets[0].export() == data['pets'][0]
    html = clients[2].get('/users/keeper2/characters/hero1/print/').data
    assert b'Hollow Wolf' in html


def test_invalid_pet_import():
    for data in (
        [],
        dict(name='A', hp=-1),
        dict(name='A', hp=5, hp_max=3),
        dict(name='A', hp=True),
        dict(name='A', items={}),
    ):
        with pytest.raises((ValueError, TypeError)):
            import_pet(data)


def test_inventory_containers_and_cascade(world):
    app, clients = world
    url = '/companions/1/inventory'
    assert clients[2].post(url, data=dict(action='container', name='Cart', slots=4)).status_code == 302
    assert (
        clients[2]
        .post(url, data=dict(action='item', name='Shield', tags='1 Armor', location=1, armor_active='on'))
        .status_code
        == 302
    )
    assert clients[2].post(url, data=dict(action='delete-container', container_id=1)).status_code == 400
    assert clients[2].post(url, data=dict(action='delete-container', container_id=0)).status_code == 400
    assert clients[4].post(url, data=dict(action='container', name='Bad', slots=1)).status_code == 403
    with app.app_context():
        c = db.session.get(Character, 1)
        db.session.delete(c)
        db.session.commit()
        assert db.session.get(Companion, 2) is None
        assert db.session.get(Companion, 1) is not None


def test_full_main_inventory_has_no_available_hp_until_item_is_on_pet(world):
    app, clients = world
    with app.app_context():
        c = db.session.get(Character, 1)
        c.items = json.dumps([dict(id=str(i), name='Gear', tags=[], location=0) for i in range(10)])
        c.hp = c.hp_max = 5
        pet = db.session.get(Companion, 2)
        pet.containers = '[{"id":0,"name":"Main","slots":3}]'
        db.session.commit()
        assert c.hpValue() == [0, 5]
    response = clients[2].post(
        '/companions/2/transfer', data=dict(direction='in', source_item='character:1|0', location=0)
    )
    assert response.status_code == 302
    with app.app_context():
        c = db.session.get(Character, 1)
        assert c.hp == 5
        assert c.occupiedMainSlots() == 9
        assert c.hpValue() == [5, 5]


def test_hireling_cart_load_and_removal(world):
    app, clients = world
    path = '/companions/1/inventory'
    assert clients[2].post(path, data=dict(action='container', name='Cart', slots=4, load=2)).status_code == 302
    with app.app_context():
        c = db.session.get(Companion, 1)
        held = [it for it in json.loads(c.items) if 'carrying' in it]
        assert len(held) == 1 and held[0]['tags'] == ['bulky']
    assert clients[2].post(path, data=dict(action='delete-container', container_id=1)).status_code == 302
    with app.app_context():
        assert not any('carrying' in it for it in json.loads(db.session.get(Companion, 1).items))


def test_generator_keeps_background_gear_and_creates_starting_pet(app_with_babel):
    from system.cairn.web.char_utils import generate_character

    with app_with_babel.test_request_context('/'):
        character, raw = generate_character('Outrider')
        data = json.loads(raw)
        assert len(data['pets']) == 1
        assert data['pets'][0]['name'] == character.table2.option['pets'][0]
        assert data['items'] == character.items
        assert data['containers'] == character.containers


def test_manual_pets_have_published_stats(app_with_babel):
    with app_with_babel.test_request_context('/'):
        c = Character(name='Maker', background='Aurifex')
        pet = import_pet(pet_data(catalog('pet')['Homunculus'], c))
        assert pet.hp == 3 and pet.strength == 4
        assert pet.dexterity == 13 and pet.willpower == 5


def test_notes_never_create_pets(world):
    app, clients = world
    with app.app_context():
        c = db.session.get(Character, 2)
        c.notes = catalog('pet')['Homunculus']['notes']
        db.session.commit()
    assert clients[3].get('/users/keeper3/characters/hero2/').status_code == 200
    assert clients[3].post('/characters/2/pets/recover').status_code == 404
    with app.app_context():
        assert not db.session.get(Character, 2).pets


def test_hirelings_have_unique_item_ids(app_with_babel):
    with app_with_babel.app_context():
        party = Party(name='Test')
        first = new_hireling(party, 'Bodyguard')
        second = new_hireling(party, 'Bodyguard')
        assert not {i['id'] for i in json.loads(first.items)} & {i['id'] for i in json.loads(second.items)}


@pytest.fixture
def item_editor(world):
    app, clients = world
    original = dict(id='gear', name='Shield', tags=['1 Armor'], armor_active=False, location=0)
    with app.app_context():
        db.session.get(Character, 1).items = json.dumps([original])
        db.session.get(Companion, 2).containers = CONTAINERS
        other = import_pet(pet_data(catalog('pet')['Horse'], db.session.get(Character, 2)))
        other.character_id = 2
        other.name = 'Other players horse'
        db.session.add(other)
        db.session.commit()
    data = dict(
        edit_item_name='Updated shield',
        edit_item_tags='2 Armor,uses',
        edit_item_uses='2',
        edit_item_charges='',
        edit_item_max_charges='',
        edit_item_description='Edited before moving',
        edit_item_armor_active='on',
        edit_item_container='companion:2:0',
    )
    return app, clients, original, data


ITEM_URL = '/charedit/inplace-inventory/keeper2/hero1/item-edit/gear'


def test_existing_selector_only_offers_own_pets_and_hirelings(item_editor):
    app, clients, _, _ = item_editor
    html = clients[2].get(ITEM_URL).get_data(as_text=True)
    assert html.count('name="edit_item_container"') == 1
    assert 'Main (Pet: Hollow Wolf)</option>' in html
    assert ' — Hero1' not in html
    assert 'Other players horse' not in html
    assert 'value="companion:1:0"' in html
    warden = clients[1].get('/party/inventory/1/item-edit/none?mode=create').get_data(as_text=True)
    assert 'value="companion:' not in warden
    with app.app_context():
        db.session.get(Party, 1).items = json.dumps([dict(id='gear', name='Gear', tags=[], location=0)])
        db.session.commit()
    warden = clients[1].get('/party/inventory/1/item-edit/gear').get_data(as_text=True)
    assert 'Other players horse' in warden
    assert 'Main (Pet: Hollow Wolf)</option>' in warden


@pytest.mark.parametrize('user,source', [(2, 'character'), (1, 'character'), (1, 'party'), (2, 'party')])
def test_existing_editor_moves_item_with_edits_and_cancel_restores_it(item_editor, user, source):
    app, clients, original, data = item_editor
    url = ITEM_URL
    cancel = '/charedit/keeper2/hero1/cancel'
    if source == 'party':
        with app.app_context():
            db.session.get(Party, 1).items = json.dumps([original])
            db.session.commit()
        url = '/party/inventory/1/item-edit/gear'
        cancel = '/party/edit/keeper1/expedition/cancel'
    response = clients[user].post(url + '/save', data=data)
    assert response.status_code == 200
    assert 'HX-Retarget' not in response.headers
    with app.app_context():
        obj = db.session.get(Party if source == 'party' else Character, 1)
        assert json.loads(obj.items) == []
        item = json.loads(db.session.get(Companion, 2).items)[0]
        assert item['name'] == 'Updated shield' and item['uses'] == 2
        assert item['armor_active'] is True
        assert item['description'] == 'Edited before moving'
    if user == 1 and source == 'character':
        return  # The character's full editor remains owner-only.
    assert (
        clients[user]
        .post(cancel, data=dict(old_items=json.dumps([original]), old_containers=CONTAINERS, old_gold=0))
        .status_code
        == 200
    )
    with app.app_context():
        obj = db.session.get(Party if source == 'party' else Character, 1)
        assert json.loads(obj.items) == [original]
        assert json.loads(db.session.get(Companion, 2).items) == []


@pytest.mark.parametrize('failure', ['full', 'foreign', 'missing', 'outsider', 'csrf', 'stale_party'])
def test_editor_transfer_failure_is_atomic(item_editor, failure):
    app, clients, original, data = item_editor
    client = clients[2]
    with app.app_context():
        if failure == 'full':
            db.session.get(Companion, 2).containers = '[{"id":0,"name":"Main","slots":1}]'
            data['edit_item_tags'] = 'bulky'
        elif failure == 'foreign':
            data['edit_item_container'] = (
                f'companion:{Companion.query.filter_by(name="Other players horse").one().id}:0'
            )
        elif failure == 'missing':
            data['edit_item_container'] = 'companion:2:99'
        elif failure == 'outsider':
            client = clients[4]
        elif failure == 'csrf':
            app.config['WTF_CSRF_ENABLED'] = True
        else:
            db.session.get(Party, 1).members = '[2]'
            data['edit_item_container'] = 'companion:1:0'
        db.session.commit()
        pet_items = db.session.get(Companion, 2).items
    response = client.post(ITEM_URL + '/save', data=data)
    if failure in ('outsider', 'csrf'):
        assert response.status_code == (403 if failure == 'outsider' else 400)
    else:
        assert response.headers.get('HX-Retarget') == '#add-edit-item-modal-error-text'
    with app.app_context():
        assert json.loads(db.session.get(Character, 1).items) == [original]
        assert db.session.get(Companion, 2).items == pet_items


def test_companion_uses_character_sheet_and_shared_inventory_modals(world):
    app, clients = world
    client = clients[2]
    page = client.get('/companions/1').get_data(as_text=True)
    assert 'view-character-sheet' in page and 'slot-inventory' in page
    assert '<h3>Pets</h3>' not in page and 'Add pet' not in page
    assert 'Receive item' not in page and 'Give item' not in page
    assert client.get('/companions/1?mode=edit').location == '/companions/1'
    assert 'companion-edit-form' not in page and 'sheet-stat-form' in page
    assert 'companion-access-container' not in page
    assert 'name="shared"' in clients[1].get('/companions/1/section/access').get_data(as_text=True)
    with app.app_context():
        c = db.session.get(Companion, 1)
        original_items, original_containers = c.items, c.containers
        item = json.loads(c.items)[0]
    base = '/companions/1/inventory'
    response = client.get(f'{base}/item-edit/{item["id"]}')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'data-tag="bulky"' in html
    assert 'name="edit_item_container"' in html
    assert f'{base}/item-edit/{item["id"]}/save' in html
    data = dict(
        edit_item_name='Gift',
        edit_item_tags='uses',
        edit_item_uses='2',
        edit_item_charges='',
        edit_item_max_charges='',
        edit_item_description='Remember me',
        edit_item_container='recipient:character:1|0',
    )
    response = client.post(f'{base}/item-edit/{item["id"]}/save', data=data)
    assert response.status_code == 200 and 'HX-Retarget' not in response.headers
    with app.app_context():
        assert json.loads(db.session.get(Character, 1).items)[0]['name'] == 'Gift'
    assert (
        client.post(
            '/companions/1/cancel', data=dict(old_items=original_items, old_containers=original_containers)
        ).status_code
        == 302
    )
    with app.app_context():
        assert json.loads(db.session.get(Character, 1).items) == []
        assert json.loads(db.session.get(Companion, 1).items) == json.loads(original_items)
    assert client.get(base + '/container-edit/None?mode=create').status_code == 200
    assert (
        client.post(
            base + '/container-edit/None/save', data=dict(mode='create', name='Cart', slots=4, carried_by=0, load=1)
        ).status_code
        == 200
    )
    with app.app_context():
        assert json.loads(db.session.get(Companion, 1).containers)[-1]['name'] == 'Cart'
    assert client.post(base + '/container-edit/1/delete', data={'delete-items': ''}).status_code == 200


def test_companion_shared_modal_enforces_csrf(world):
    app, clients = world
    app.config['WTF_CSRF_ENABLED'] = True
    path = '/companions/1/inventory/item-edit/None/save?mode=create'
    data = dict(
        edit_item_name='Tool',
        edit_item_tags='',
        edit_item_uses='',
        edit_item_charges='',
        edit_item_max_charges='',
        edit_item_description='',
        edit_item_container='0',
    )
    assert clients[2].post(path, data=data).status_code == 400
    page = clients[2].get('/companions/1/inventory/item-edit/None?mode=create').get_data(as_text=True)
    data['csrf_token'] = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)[1]
    assert clients[2].post(path, data=data).status_code == 200


def test_character_edit_opens_the_sheet_with_its_pets(world):
    _, clients = world
    # The retired full-page editor sends its owner to the sheet, where the pets are.
    response = clients[2].get('/charedit/keeper2/hero1')
    assert response.status_code == 302 and response.location.endswith('/users/keeper2/characters/hero1/')
    page = clients[2].get(response.location).get_data(as_text=True)
    assert 'id="character-pets"' in page
    assert 'href="/companions/2"' in page


def test_companion_has_one_name_field_and_keeps_its_role_on_save(world):
    app, clients = world
    page = clients[2].get('/companions/1/section/name').get_data(as_text=True)
    assert page.count('name="name"') == 1
    assert 'name="role"' not in page
    assert 'companion-notes' in clients[2].get('/companions/1').get_data(as_text=True)
    with app.app_context():
        c = db.session.get(Companion, 1)
        data = {
            key: getattr(c, key)
            for key in (
                'name',
                'attack',
                'notes',
                'gold',
                'armor',
                'daily_cost',
                'hp',
                'hp_max',
                'strength',
                'strength_max',
                'dexterity',
                'dexterity_max',
                'willpower',
                'willpower_max',
            )
        }
    data['name'] = 'Renamed Hireling'
    assert clients[2].post('/companions/1', data=data).status_code == 302
    with app.app_context():
        assert db.session.get(Companion, 1).role == 'Bodyguard'


@pytest.fixture
def companion_sockets(world):
    from app import socketio

    app, clients = world
    sockets = {uid: socketio.test_client(app, flask_test_client=client) for uid, client in clients.items()}
    yield sockets
    for client in sockets.values():
        if client.is_connected():
            client.disconnect()


@pytest.mark.parametrize(
    'companion_id,user_id,allowed',
    [
        (1, 1, True),
        (1, 2, True),
        (1, 3, True),
        (1, 4, False),
        (2, 1, False),
        (2, 2, True),
        (2, 3, False),
        (2, 4, False),
    ],
)
def test_companion_roll_permissions_and_attribution(
    world, companion_sockets, monkeypatch, companion_id, user_id, allowed
):
    from app.models import PartyRoll

    app, clients = world
    monkeypatch.setattr('app.lib.character_rolls.secrets.randbelow', lambda sides: sides - 1)
    result = companion_sockets[user_id].emit(
        'roll_dice',
        {
            'companion_id': companion_id,
            'character_id': None,
            'party_id': 1,
            'dice': 'd6+d8',
            'roll': '999',
        },
        callback=True,
    )
    with app.app_context():
        if allowed:
            assert result == {'result': '6, 8 (d6+d8)', 'values': [6, 8], 'sides': [6, 8]}
            saved = PartyRoll.query.one()
            name = db.session.get(Companion, companion_id).name
            assert saved.character_name == name
            assert saved.party_id == 1 and saved.result == result['result']
        else:
            assert 'error' in result
            assert PartyRoll.query.count() == 0
    for uid, socket in companion_sockets.items():
        events = socket.get_received()
        if allowed and uid != 4:
            assert events == [
                {'name': 'dice_rolled', 'args': [f'{name} rolled a 6, 8 (d6+d8)'], 'namespace': '/'},
                {'name': 'roll_history_changed', 'args': [{'party_id': 1}], 'namespace': '/'},
            ]
        else:
            assert events == []
    if user_id != 4 or companion_id == 2:
        html = clients[user_id].get(f'/companions/{companion_id}').get_data(as_text=True)
        assert ('id="character-dice-button"' in html) == allowed
        assert ('KW_rollDiceCallback(' in html) == allowed
        if allowed:
            assert f'const companion_id = "{companion_id}"' in html
            assert 'let party_id = "1"' in html
            assert 'const character_id =' not in html


@pytest.mark.parametrize('change', ['restricted', 'left', 'removed'])
def test_hireling_roll_permissions_rechecked_after_page_load(world, companion_sockets, change):
    from app.models import PartyRoll

    app, clients = world
    assert b'character-dice-button' in clients[2].get('/companions/1').data
    with app.app_context():
        if change == 'restricted':
            db.session.get(Companion, 1).shared = False
        elif change == 'left':
            db.session.get(Character, 1).party_id = None
        else:
            db.session.get(Party, 1).members = '[2]'
        db.session.commit()
    for socket in companion_sockets.values():
        socket.get_received()
    result = companion_sockets[2].emit(
        'roll_dice',
        {
            'companion_id': 1,
            'party_id': 1,
            'dice': 'd20',
        },
        callback=True,
    )
    assert 'error' in result
    assert all(socket.get_received() == [] for socket in companion_sockets.values())
    with app.app_context():
        assert PartyRoll.query.count() == 0
    # The warden keeps control even when player access is revoked.
    result = companion_sockets[1].emit(
        'roll_dice',
        {
            'companion_id': 1,
            'party_id': 1,
            'dice': 'd20',
        },
        callback=True,
    )
    assert 1 <= result['values'][0] <= 20


@pytest.mark.parametrize(
    'payload',
    [
        {'companion_id': 999, 'dice': 'd6'},
        {'companion_id': 1, 'party_id': 999, 'dice': 'd6'},
        {'companion_id': 2, 'party_id': 999, 'dice': 'd6'},
        {'companion_id': 1, 'character_id': 1, 'dice': 'd6'},
        {'companion_id': 1, 'dice': '3d6'},
        {'companion_id': 1, 'roll': '20 (d20)'},
    ],
)
def test_invalid_companion_rolls_are_not_saved_or_broadcast(world, companion_sockets, payload):
    from app.models import PartyRoll

    app, _ = world
    result = companion_sockets[2].emit('roll_dice', payload, callback=True)
    assert 'error' in result
    assert all(socket.get_received() == [] for socket in companion_sockets.values())
    with app.app_context():
        assert PartyRoll.query.count() == 0


@pytest.mark.parametrize('membership', ['standalone', 'stale'])
def test_pet_roll_without_current_party(world, companion_sockets, membership):
    from app.models import PartyRoll

    app, clients = world
    with app.app_context():
        if membership == 'standalone':
            db.session.get(Character, 1).party_id = None
        else:
            db.session.get(Party, 1).members = '[2]'
        db.session.commit()
    for socket in companion_sockets.values():
        socket.get_received()
    html = clients[2].get('/companions/2').get_data(as_text=True)
    assert 'let party_id = "None"' in html
    result = companion_sockets[2].emit(
        'roll_dice',
        {
            'companion_id': 2,
            'party_id': 'None',
            'dice': 'd20',
        },
        callback=True,
    )
    assert 1 <= result['values'][0] <= 20
    assert all(socket.get_received() == [] for socket in companion_sockets.values())
    with app.app_context():
        assert PartyRoll.query.count() == 0


def test_companion_portrait_upload_and_shared_cleanup(world, tmp_path):
    from io import BytesIO
    from PIL import Image
    from app.lib.portraits import delete_unreferenced_portrait

    app, clients = world
    app.config['PORTRAIT_UPLOAD_FOLDER'] = str(tmp_path)
    image = BytesIO()
    Image.new('RGB', (300, 400), 'blue').save(image, 'PNG')
    image.seek(0)
    response = clients[1].post('/companions/1/portrait', data={'portrait-file': (image, 'avatar.png')})
    assert response.status_code == 200
    with app.app_context():
        hireling = db.session.get(Companion, 1)
        assert hireling.custom_image
        saved = hireling.image_url
        assert saved in response.get_data(as_text=True)
        db.session.get(Character, 1).image_url = saved
        db.session.commit()
        delete_unreferenced_portrait(saved)
        assert len(list(tmp_path.iterdir())) == 1
    assert clients[2].post('/companions/2/portrait', data={'custom-url': saved}).status_code == 200
    clients[1].post('/companions/1/portrait', data={'selected-portrait': 'default-portrait.webp'})
    with app.app_context():
        db.session.get(Character, 1).image_url = None
        db.session.commit()
        delete_unreferenced_portrait(saved)
        assert len(list(tmp_path.iterdir())) == 1
    clients[2].post('/companions/2/portrait', data={'selected-portrait': 'default-portrait.webp'})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    'data',
    [
        {'custom-url': 'javascript:alert(1)'},
        {'custom-url': '//example.com/test.png'},
        {'custom-url': 'https://user:pass@example.com/test.png'},
        {'selected-portrait': '../../secret'},
    ],
)
def test_companion_portrait_rejects_invalid_references(world, data):
    app, clients = world
    with app.app_context():
        before = db.session.get(Companion, 1).image_url  # A new hireling's random portrait (#529).
    response = clients[1].post('/companions/1/portrait', data=data)
    assert b'role="alert"' in response.data
    with app.app_context():
        assert db.session.get(Companion, 1).image_url == before


def test_companion_portrait_permissions_csrf_and_pet_roundtrip(world):
    app, clients = world
    assert clients[4].get('/companions/1/portrait').status_code == 403
    assert (
        clients[1].post('/companions/2/portrait', data={'custom-url': 'https://example.com/pet.png'}).status_code == 403
    )
    assert (
        clients[2].post('/companions/2/portrait', data={'custom-url': 'https://example.com/pet.png'}).status_code == 200
    )
    with app.app_context():
        pet = db.session.get(Companion, 2)
        restored = import_pet(pet.export())
        assert restored.image_url == pet.image_url
        assert restored.custom_image is True
    app.config['WTF_CSRF_ENABLED'] = True
    assert clients[1].post('/companions/1/portrait').status_code == 400


@pytest.mark.parametrize('companion_id,user,kind', [(1, 1, 'hireling'), (2, 2, 'pet')])
def test_companion_json_export(world, companion_id, user, kind):
    app, clients = world
    response = clients[user].get(f'/companions/{companion_id}/export')
    assert response.status_code == 200
    assert response.mimetype == 'application/json'
    assert 'attachment;' in response.headers['Content-Disposition']
    assert 'no-store' in response.headers['Cache-Control']
    data = response.get_json()
    assert data['kind'] == kind
    assert not {'id', 'party_id', 'character_id', 'hireling_id', 'owner', 'shared'} & data.keys()
    with app.app_context():
        c = db.session.get(Companion, companion_id)
        assert data['name'] == c.name
        assert data['items'] == json.loads(c.items)
        assert data['containers'] == json.loads(c.containers)
        assert data['hp'] == c.hp
        if kind == 'hireling':
            assert data['daily_cost'] == c.daily_cost
            assert data['pets'] == []
        else:
            assert import_pet(data).name == c.name


def test_companion_export_permissions_and_uploaded_portrait(world):
    app, clients = world
    assert clients[4].get('/companions/1/export').status_code == 403
    assert clients[1].get('/companions/2/export').status_code == 403
    with app.app_context():
        c = db.session.get(Companion, 1)
        c.shared = False
        c.image_url = '/portraits/' + 'a' * 64 + '.webp'
        c.custom_image = True
        db.session.commit()
    assert clients[2].get('/companions/1/export').status_code == 403
    data = clients[1].get('/companions/1/export').get_json()
    assert data['image_url'].startswith('http://localhost/portraits/')


def test_convert_hireling_preserves_sheet_party_and_pets(world):
    app, clients = world
    with app.app_context():
        c = db.session.get(Companion, 1)
        c.name = 'Hero1'
        c.notes = 'A trusted guide.'
        c.attack = 'Spear (d8)'
        c.gold = 37
        c.armor = 1
        c.image_url = 'https://example.com/hireling.png'
        c.custom_image = True
        pet = import_pet(pet_data(catalog('pet')['Raven Familiar'], c))
        c.pets.append(pet)
        db.session.commit()
        pet_id = pet.id
        exported = c.export()
        armor = c.armorValue()
    saved = clients[1].get('/companions/1/export').get_json()
    assert saved['pets'][0]['role'] == 'Raven Familiar'
    assert 'hireling_id' not in saved['pets'][0]
    response = clients[1].post('/companions/1/convert', data={'owner_id': '2'})
    assert response.status_code == 302
    assert response.location.endswith('/users/keeper2/characters/hero1-1/')
    assert clients[2].get(response.location).status_code == 200
    with app.app_context():
        assert db.session.get(Companion, 1) is None
        character = Character.query.filter_by(url_name='hero1-1').one()
        assert character.owner == 2
        assert character.owner_username == 'keeper2'
        assert character.background == 'Bodyguard'
        assert character.gold == 37
        assert character.image_url == exported['image_url']
        assert character.custom_image is True
        assert character.party_id == 1
        assert json.loads(db.session.get(Party, 1).members) == [1, 2, character.id]
        assert json.loads(character.items)[:-1] == exported['items']
        assert character.armorValue() == armor
        assert json.loads(character.containers) == exported['containers']
        for stat in ('hp', 'strength', 'dexterity', 'willpower'):
            assert getattr(character, stat) == exported[stat]
            assert getattr(character, stat + '_max') == exported[stat + '_max']
        assert character.notes == 'A trusted guide.\n\nAttack: Spear (d8)\n\nDaily cost: 10 gp/day'
        pet = db.session.get(Companion, pet_id)
        assert pet is not None
        assert pet.character_id == character.id
        assert pet.hireling_id is None
        assert [p.id for p in character.pets] == [pet_id]
    assert clients[1].post('/companions/1/convert', data={'owner_id': '2'}).status_code == 404


@pytest.mark.parametrize('user', [2, 3, 4])
def test_only_keeper_can_convert(world, user):
    _, clients = world
    assert clients[user].get('/companions/1/convert').status_code == 403
    assert clients[user].post('/companions/1/convert', data={'owner_id': str(user)}).status_code == 403


def test_conversion_owner_selection_and_csrf(world):
    app, clients = world
    assert clients[1].post('/companions/2/convert', data={'owner_id': '1'}).status_code == 400
    assert clients[1].post('/companions/1/convert', data={'owner_id': '4'}).status_code == 400
    with app.app_context():
        db.session.get(Character, 1).party_id = None
        db.session.commit()
    assert clients[1].post('/companions/1/convert', data={'owner_id': '2'}).status_code == 400
    app.config['WTF_CSRF_ENABLED'] = True
    assert clients[1].post('/companions/1/convert', data={'owner_id': '1'}).status_code == 400
    html = clients[1].get('/companions/1/convert').get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)[1]
    assert clients[1].post('/companions/1/convert', data={'owner_id': '1', 'csrf_token': token}).status_code == 302


@pytest.mark.parametrize('field,value', [('hp', None), ('name', 'A' * 65), ('notes', 'N' * 2000)])
def test_conversion_reports_incompatible_data_without_loss(world, field, value):
    app, clients = world
    with app.app_context():
        setattr(db.session.get(Companion, 1), field, value)
        db.session.commit()
    response = clients[1].post('/companions/1/convert', data={'owner_id': '1'})
    assert response.status_code == 400
    assert b'role="alert"' in response.data
    with app.app_context():
        assert Character.query.count() == 2
        assert getattr(db.session.get(Companion, 1), field) == value
        assert json.loads(db.session.get(Party, 1).members) == [1, 2]


def post_companion_import(client, kind, data, parent, **fields):
    from io import BytesIO

    return client.post(
        '/companions/import/' + kind,
        data={
            'json_file': (BytesIO(json.dumps(data).encode()), 'creature.json'),
            'parent': parent,
            **fields,
        },
    )


@pytest.mark.parametrize('parent', ['character:1', 'hireling:1'])
def test_pet_file_roundtrip_with_explicit_parent(world, parent):
    app, clients = world
    data = clients[2].get('/companions/2/export').get_json()
    original = dict(data)
    data.update(id=2, character_id=2, hireling_id=999, party_id=999, shared=False)
    response = post_companion_import(clients[2], 'pet', data, parent)
    assert response.status_code == 302
    assert clients[2].get(response.location + '/export').get_json() == original
    with app.app_context():
        imported = db.session.get(Companion, int(response.location.rsplit('/', 1)[1]))
        assert imported.id != 2 and imported.party_id is None
        assert imported.character_id == (1 if parent == 'character:1' else None)
        assert imported.hireling_id == (1 if parent == 'hireling:1' else None)
        assert db.session.get(Companion, 2).character_id == 1
    assert clients[2].get(response.location).status_code == 200


def test_hireling_import_preserves_nested_pets_and_uses_selected_party(world):
    app, clients = world
    with app.app_context():
        db.session.add(Party(id=2, owner=1, owner_username='keeper1', name='Second', party_url='second', members='[]'))
        pet = import_pet(db.session.get(Companion, 2).export())
        pet.hireling_id = 1
        db.session.get(Companion, 1).image_url = 'default-portrait.webp'
        pet.image_url = 'default-portrait.webp'
        db.session.add(pet)
        db.session.commit()
    data = clients[1].get('/companions/1/export').get_json()
    data.update(party_id=999, character_id=1, id=1, shared=True)
    response = post_companion_import(clients[1], 'hireling', data, 'party:2')
    assert response.status_code == 302
    exported = clients[1].get(response.location + '/export').get_json()
    assert exported == {
        key: value for key, value in data.items() if key not in ('party_id', 'character_id', 'id', 'shared')
    }
    with app.app_context():
        imported = db.session.get(Companion, int(response.location.rsplit('/', 1)[1]))
        assert imported.party_id == 2 and imported.shared is False
        assert len(imported.pets) == 1 and imported.pets[0].character_id is None
        assert imported.pets[0].hireling_id == imported.id
        assert len(db.session.get(Companion, 1).pets) == 1
    assert b'Hollow Wolf' in clients[1].get(response.location).data


@pytest.mark.parametrize(
    'user,kind,parent',
    [
        (1, 'pet', 'character:1'),
        (2, 'pet', 'character:2'),
        (4, 'pet', 'hireling:1'),
        (2, 'hireling', 'party:1'),
        (1, 'hireling', 'character:1'),
        (2, 'pet', 'party:1'),
        (1, 'hireling', 'party:999'),
        (2, 'pet', ''),
    ],
)
def test_import_rejects_unauthorized_or_wrong_parent(world, user, kind, parent):
    app, clients = world
    data = clients[2].get('/companions/2/export').get_json()
    assert post_companion_import(clients[user], kind, data, parent).status_code == 403
    with app.app_context():
        assert Companion.query.count() == 2


def test_import_parent_options_follow_current_permissions(world):
    app, clients = world
    page = clients[2].get('/new_from_json/').get_data(as_text=True)
    assert 'value="character:1"' in page and 'value="hireling:1"' in page
    assert 'value="character:2"' not in page
    assert b'value="party:1"' not in clients[2].get('/new_from_json/').data
    for shared, members, party_id in ((False, '[1,2]', 1), (True, '[2]', 1), (True, '[1,2]', None)):
        with app.app_context():
            db.session.get(Companion, 1).shared = shared
            db.session.get(Party, 1).members = members
            db.session.get(Character, 1).party_id = party_id
            db.session.commit()
        assert b'value="hireling:1"' not in clients[2].get('/new_from_json/').data
        data = clients[2].get('/companions/2/export').get_json()
        assert post_companion_import(clients[2], 'pet', data, 'hireling:1').status_code == 403


def test_import_is_a_dialog_on_characters_that_opens_again_with_what_went_wrong(world):
    app, clients = world
    page = clients[2].get('/users/keeper2/characters/').get_data(as_text=True)
    assert 'id="import-dialog"' in page and "getElementById('import-dialog').showModal()" in page  # The Import button.
    assert "getElementById('import-dialog').showModal();</script>" not in page  # Closed at first.
    assert 'action="/new_from_json/"' in page and 'value="character:1"' in page
    page = clients[2].get('/new_from_json/').get_data(as_text=True)  # The old page's address opens the dialog.
    assert 'class="character-card"' in page and "getElementById('import-dialog').showModal();</script>" in page
    response = post_companion_import(clients[2], 'pet', {'kind': 'hireling', 'name': 'Bad'}, 'character:1')
    page = response.get_data(as_text=True)
    assert response.status_code == 400 and "getElementById('import-dialog').showModal();</script>" in page
    error = page[page.index('data-server-error>') :]
    assert 'valid pet export' in error[: error.index('</p>')]


@pytest.mark.parametrize(
    'change',
    [
        {'kind': 'hireling'},
        {'name': ''},
        {'hp': 999999},
        {'armor': None},
        {'gold': None},
        {'items': [{'id': 'bad', 'location': 100}]},
        {'containers': [{'id': 0, 'slots': -1}]},
        {'image_url': 'javascript:alert(1)', 'custom_image': True},
        {'pets': [{}]},
        {'pets': None},
    ],
)
def test_invalid_import_is_atomic_and_keeps_destination(world, change):
    app, clients = world
    data = clients[2].get('/companions/2/export').get_json()
    data.update(change)
    response = post_companion_import(clients[2], 'pet', data, 'character:1')
    assert response.status_code == 400
    assert b'role="alert"' in response.data
    assert b'value="character:1" selected' in response.data
    with app.app_context():
        assert Companion.query.count() == 2


def test_import_invalid_nested_pet_rolls_back_entire_hireling(world):
    app, clients = world
    data = clients[1].get('/companions/1/export').get_json()
    data['pets'] = [clients[2].get('/companions/2/export').get_json(), {'name': ''}]
    assert post_companion_import(clients[1], 'hireling', data, 'party:1').status_code == 400
    data['pets'] = []
    data['daily_cost'] = -1
    assert post_companion_import(clients[1], 'hireling', data, 'party:1').status_code == 400
    with app.app_context():
        assert Companion.query.count() == 2


def test_import_upload_errors_and_csrf(world):
    from io import BytesIO

    app, clients = world
    for content in (b'{broken', b'\xff', b' ' * (2 * 1024 * 1024 + 1)):
        response = clients[2].post(
            '/companions/import/pet', data={'parent': 'character:1', 'json_file': (BytesIO(content), 'bad.json')}
        )
        assert response.status_code == 400 and b'role="alert"' in response.data
    assert clients[2].post('/companions/import/pet', data={'parent': 'character:1'}).status_code == 400
    app.config['WTF_CSRF_ENABLED'] = True
    data = clients[2].get('/companions/2/export').get_json()
    assert post_companion_import(clients[2], 'pet', data, 'character:1').status_code == 400
    page = clients[2].get('/new_from_json/').get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)[1]
    assert post_companion_import(clients[2], 'pet', data, 'character:1', csrf_token=token).status_code == 302
    assert clients[2].post('/companions/import/dragon', data={'csrf_token': token}).status_code == 404


@pytest.mark.parametrize('cid,user', [(1, 1), (1, 2), (2, 2)])
def test_companion_inline_sections_preserve_unrelated_fields(world, cid, user):
    app, clients = world
    response = clients[user].post(
        f'/companions/{cid}/section/name', data={'name': 'New name', 'notes': 'Must not replace notes', 'shared': ''}
    )
    assert response.status_code == 200 and b'New name' in response.data
    assert b'character-inline-form' not in response.data
    assert response.headers['Cache-Control'] == 'no-store'
    with app.app_context():
        c = db.session.get(Companion, cid)
        assert c.name == 'New name' and c.notes != 'Must not replace notes'
        assert c.shared
    assert clients[user].post(f'/companions/{cid}/section/notes', data={'notes': '**Saved** notes'}).status_code == 200
    with app.app_context():
        assert db.session.get(Companion, cid).name == 'New name'
        assert db.session.get(Companion, cid).notes == '**Saved** notes'
    canceled = clients[user].get(f'/companions/{cid}/section/notes?view=1')
    assert b'<strong>Saved</strong>' in canceled.data and b'<textarea' not in canceled.data


@pytest.mark.parametrize(
    'section,data',
    [
        ('name', {'name': ' '}),
        ('role', {'role': 'x' * 101}),
        ('attack', {'attack': 'x' * 201}),
        ('notes', {'notes': 'x' * 10001}),
        ('daily_cost', {'daily_cost': '-1'}),
    ],
)
def test_inline_validation_retains_draft_without_writing(world, section, data):
    app, clients = world
    with app.app_context():
        original = db.session.get(Companion, 1).export()
    response = clients[1].post('/companions/1/section/' + section, data=data)
    assert response.status_code == 200 and b'role="alert"' in response.data
    assert b'character-inline-form' in response.data
    with app.app_context():
        assert db.session.get(Companion, 1).export() == original


def test_inline_access_and_visibility_boundaries(world):
    app, clients = world
    assert clients[1].post('/companions/1/section/access', data={}).status_code == 200
    for suffix in ('section/name', 'section/access', 'stats', 'containers/0'):
        assert clients[4].get('/companions/1/' + suffix).status_code == 403
    assert clients[2].post('/companions/1/section/name', data={'name': 'forbidden'}).status_code == 403
    assert clients[1].get('/companions/2/section/name').status_code == 403
    assert clients[2].get('/companions/2/section/daily_cost').status_code == 404
    assert clients[1].get('/companions/1/section/items').status_code == 404
    readonly = clients[2].get('/companions/1').get_data(as_text=True)
    for token in ('sheet-stat-form', 'character-inline-trigger', 'Confirm deletion', 'data-move-item='):
        assert token not in readonly
    assert clients[1].post('/companions/1/section/access', data={'shared': 'on'}).status_code == 200
    assert clients[2].post('/companions/1/section/access', data={}).status_code == 403
    assert clients[2].get('/companions/1/section/name').status_code == 200


def test_sheet_stats_clamp_and_clear_nullable_pairs(world):
    app, clients = world
    client = clients[2]
    url = '/companions/2/sheet-stat'
    assert client.post(url, data={'stat': 'hp_max', 'value': 3}).status_code == 204
    with app.app_context():
        c = db.session.get(Companion, 2)
        assert c.hp <= c.hp_max == 3
    assert client.post(url, data={'stat': 'hp', 'value': 4}).status_code == 400
    assert client.post(url, data={'stat': 'hp_max', 'value': ''}).status_code == 204
    with app.app_context():
        c = db.session.get(Companion, 2)
        assert c.hp is None and c.hp_max is None
    assert client.post(url, data={'stat': 'hp', 'value': 5}).status_code == 204
    assert client.post(url, data={'stat': 'gold', 'value': 17}).status_code == 204
    assert client.post(url, data={'stat': 'armor', 'value': 2}).status_code == 204
    for field, value in [('gold', ''), ('armor', 4), ('hp', -1), ('party_id', 1), ('hp_max', 100001)]:
        assert client.post(url, data={'stat': field, 'value': value}).status_code == 400
    with app.app_context():
        c = db.session.get(Companion, 2)
        assert c.hp == c.hp_max == 5 and c.gold == 17 and c.armor == 2
    assert clients[1].post(url, data={'stat': 'hp_max', 'value': 2}).status_code == 403
    # The compact party-card endpoint still edits current values only.
    assert client.post('/companions/2/stat', data={'stat': 'hp_max', 'value': 7}).status_code == 400


def test_inline_endpoints_require_csrf_and_deletion_stays_available(world):
    app, clients = world
    app.config['WTF_CSRF_ENABLED'] = True
    for suffix, data in [
        ('section/name', {'name': 'X'}),
        ('sheet-stat', {'stat': 'gold', 'value': 9}),
        ('inventory/move', {'item_id': 'x', 'slot': 0}),
        ('inventory/item-edit/x/uses', {'uses': 0}),
        ('delete', {}),
    ]:
        assert clients[2].post('/companions/1/' + suffix, data=data).status_code == 400
    page = clients[2].get('/companions/2').get_data(as_text=True)
    assert 'Delete pet' in page and 'Confirm deletion' in page
    assert 'companion-edit-form' not in page
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)[1]
    assert clients[2].post('/companions/2/delete', data={'csrf_token': token}).status_code == 302
    with app.app_context():
        assert db.session.get(Companion, 2) is None


def test_companion_slot_inventory_placement_uses_and_armor_refresh(world):
    app, clients = world
    client = clients[2]
    base = '/companions/1/inventory'
    data = dict(
        edit_item_name='Test shield',
        edit_item_tags='1 Armor,uses',
        edit_item_uses='3',
        edit_item_charges='',
        edit_item_max_charges='',
        edit_item_description='',
        edit_item_container='0',
        edit_item_slot='8',
        slot_container='0',
        edit_item_armor_active='on',
        inventory_context='sheet',
    )
    response = client.post(base + '/item-edit/None/save?mode=create', data=data)
    assert response.status_code == 200 and response.headers['HX-Trigger'] == 'refresh-stats'
    with app.app_context():
        c = db.session.get(Companion, 1)
        item = next(it for it in json.loads(c.items) if it['name'] == 'Test shield')
        assert item['slot'] == 8
        item_id = item['id']
    assert client.post(base + '/move', data={'item_id': item_id, 'slot': 6}).status_code == 200
    assert client.post(base + f'/item-edit/{item_id}/uses', data={'uses': 1}).status_code == 200
    assert clients[4].post(base + '/move', data={'item_id': item_id, 'slot': 0}).status_code == 403
    assert client.post(base + f'/item-edit/{item_id}/uses', data={'uses': 4}).status_code == 400
    with app.app_context():
        c = db.session.get(Companion, 1)
        item = next(it for it in json.loads(c.items) if it['id'] == item_id)
        assert item['slot'] == 6 and item['uses'] == 1 and item['max_uses'] == 3
    assert b'slot-inventory' in client.get('/companions/1/containers/0').data
    assert client.post(base + '/0/item-delete/' + item_id).headers['HX-Trigger'] == 'refresh-stats'


def test_hireling_delete_cascades_pets_and_nested_sheets_require_membership(world):
    app, clients = world
    with app.app_context():
        pet = import_pet(db.session.get(Companion, 2).export())
        pet.hireling_id = 1
        db.session.add(pet)
        db.session.commit()
        pet_id = pet.id
    for suffix in ('', '/stats', '/containers/0', '/section/notes'):
        assert clients[4].get(f'/companions/{pet_id}' + suffix).status_code == 403
    assert clients[4].post('/companions/1/delete').status_code == 403
    assert clients[1].post('/companions/1/delete').status_code == 302
    with app.app_context():
        assert db.session.get(Companion, 1) is None
        assert db.session.get(Companion, pet_id) is None
        assert db.session.get(Companion, 2) is not None
