"""Characters whose stored inventory is older or odder than the editor makes it today still open (#600)."""

import json

import pytest

from app.models import Character, User, db
from tests.helpers import login
from tests.unit.test_character_markdown import make_character

MAIN = {'id': 0, 'name': 'Main', 'slots': 10}
# An item as an older editor saved it: tagged 'charges', with no count (#600).
SPEAR = {
    'id': 'spear',
    'name': 'Lightning Spear',
    'bulky,d8': [],
    'location': 0,
    'description': '',
    'tags': ['bulky', 'charges', 'd8'],
}

ODD = {
    'charges without a count': dict(items=json.dumps([SPEAR])),
    'uses without a count': dict(items=json.dumps([{'id': 'r', 'name': 'Rations', 'tags': ['uses'], 'location': 0}])),
    'tags missing': dict(items=json.dumps([{'id': 'x', 'name': 'X', 'tags': None, 'location': 0}])),
    'name missing': dict(items=json.dumps([{'id': 'x', 'name': None, 'tags': [], 'location': 0}])),
    'location missing': dict(items=json.dumps([{'id': 'x', 'name': 'X', 'tags': [], 'location': None}])),
    'a null item': dict(items=json.dumps([None])),
    'blank main slots': dict(containers=json.dumps([{**MAIN, 'slots': ''}])),
    'null main slots': dict(containers=json.dumps([{**MAIN, 'slots': None}])),
    'container without an id': dict(containers=json.dumps([{'name': 'Main', 'slots': 10}])),
    'container items null': dict(containers=json.dumps([{**MAIN, 'items': None}])),
    'no containers': dict(containers='[]'),
}


@pytest.fixture
def owner(app_with_babel):
    with app_with_babel.app_context():
        user = User(username='odd-owner')
        db.session.add(user)
        db.session.commit()
        return user.id


@pytest.mark.parametrize('case', list(ODD))
def test_characters_page_and_sheet_open(app_with_babel, owner, case):
    with app_with_babel.app_context():
        db.session.add(make_character(owner, url_name='fine'))
        db.session.add(make_character(owner, url_name='odd', **ODD[case]))
        db.session.commit()
    client = login(app_with_babel.test_client(), owner)

    assert client.get('/users/odd-owner/characters/').status_code == 200
    assert client.get('/users/odd-owner/characters/odd/').status_code == 200


def test_charges_without_a_count_show_as_zero_and_can_go_up(app_with_babel, owner):
    with app_with_babel.app_context():
        db.session.add(make_character(owner, url_name='odd', items=json.dumps([SPEAR])))
        db.session.commit()
    client = login(app_with_babel.test_client(), owner)

    assert '0/0' in client.get('/users/odd-owner/characters/odd/').get_data(as_text=True)
    response = client.post(
        '/charedit/inplace-inventory/odd-owner/odd/item-edit/spear/amount?action=minus&property=charges'
    )
    assert response.status_code == 200
    with app_with_babel.app_context():
        spear = json.loads(Character.query.filter_by(url_name='odd').one().items)[0]
        assert (spear['charges'], spear['max_charges']) == (0, 0)


def test_characters_page_lists_one_without_a_creation_date(app_with_babel, owner):
    with app_with_babel.app_context():
        db.session.add(make_character(owner, url_name='fine'))
        undated = make_character(owner, url_name='undated')
        db.session.add(undated)
        db.session.commit()
        undated.created_at = None
        db.session.commit()
    client = login(app_with_babel.test_client(), owner)

    assert client.get('/users/odd-owner/characters/').status_code == 200


def test_blank_main_slots_count_as_the_default_size(app_with_babel, owner):
    with app_with_babel.app_context():
        character = make_character(owner, url_name='odd', containers=json.dumps([{**MAIN, 'slots': ''}]))
        assert character.mainCapacity() == 10


@pytest.mark.parametrize('stored, read', [('', 0), ('104', 104), ('50gp', 50), ('lots', 0)])
def test_gold_saved_as_text_reads_as_a_number(app_with_babel, owner, stored, read):
    # SQLite keeps text it can't convert in an INTEGER column; older code left such gold behind (#600).
    with app_with_babel.app_context():
        db.session.add(make_character(owner, url_name='odd'))
        db.session.commit()
        db.session.execute(db.text("UPDATE characters SET gold = :gold WHERE url_name = 'odd'"), {'gold': stored})
        db.session.commit()
        db.session.expire_all()
        assert Character.query.filter_by(url_name='odd').one().gold == read
    client = login(app_with_babel.test_client(), owner)

    assert client.get('/users/odd-owner/characters/').status_code == 200
    assert client.get('/users/odd-owner/characters/odd/').status_code == 200


def test_an_item_with_a_numeric_id_is_changed_in_place_not_copied(app_with_babel, owner):
    from app.lib.inventory import Inventory

    rope = {'id': 7, 'name': 'Rope', 'tags': ['uses'], 'uses': 2, 'location': 0, 'description': ''}
    with app_with_babel.app_context():
        character = make_character(owner, url_name='odd', items=json.dumps([rope]))
        db.session.add(character)
        db.session.commit()
        inventory = Inventory(character)
        inventory.change_amount('7', 'minus', 'uses')
        inventory.update_item('7', 'Frayed rope', 'uses', 1, None, None, 0, '')
        assert [(i['name'], i['uses']) for i in json.loads(character.items)] == [('Frayed rope', 1)]
