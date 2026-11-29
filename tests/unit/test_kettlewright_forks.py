"""#487: a fork's system that is only data runs the whole app.

Grim is made up for these tests, shaped like Mörk Borg: abilities are modifiers from -3 to +3 with no maximum, a test
is d20 + ability against a DR (12, two harder when carrying more than Strength + 8), armor is a die off the damage,
money is silver; HP can go below 0, and the character is Broken at 0 and Dead below it; the Warden has a procedure of
Grim's own. It ships no tables and no web parts, and has none of Cairn's features (the Marketplace, its party
procedures, Barebones), so the app's plain parts and empty tables stand in.
"""
import json
import random
from dataclasses import dataclass, field

import pytest

from kettlewright import (BAREBONES, DUNGEON_TURNS, FEATURES, MAKE_CAMP, MARKETPLACE, OUT_OF_PLAY, WILDERNESS, Armor,
                          Condition, GameSystem, Inventory, Procedure, Stat, Threshold, WardenRoll, ZERO_HP, use_system)
from tests.helpers import login


def ability(key, abbr):
    return Stat(key, abbr, abbr, save=True, minimum=-3, maximum=3, has_max=False)


@dataclass(frozen=True)
class Grim(GameSystem):
    key: str = 'grim'
    name: str = 'Grim'
    hit_points: Stat = Stat('hp', 'HP', 'Hit Points', minimum=-10)
    attributes: tuple = (ability('strength', 'STR'), ability('agility', 'AGI'), ability('toughness', 'TOU'))
    conditions: tuple = (Condition('broken', 'Broken', frozenset({ZERO_HP})), Condition('dead', 'Dead', frozenset({OUT_OF_PLAY})))
    thresholds: tuple = (Threshold('hp', 'broken', at_most=0), Threshold('hp', 'dead', at_most=-1))
    inventory: Inventory = field(default_factory=lambda: Inventory(
        main_slots=8, capacity_from=('strength', 8), overload_penalty=(('strength', 2), ('agility', 2))))
    armor: Armor = field(default_factory=lambda: Armor(
        tags=(('light armor', 1), ('heavy armor', 3)), maximum=3, shown=((1, '-d2'), (3, '-d6'))))
    save_target: int = 12
    save_targets: tuple = (8, 10, 12, 14, 16)
    currency: str = 'Silver'
    warden_rolls: tuple = (WardenRoll('reaction', 'Reaction', (6, 6), '2d6'),
                           WardenRoll('dawn', 'Dawn', (6,), 'd6', ((1, 'A misery'), (6, 'Nothing yet'))))
    procedures: tuple = (Procedure('dawn', 'Dawn', 'Roll as the day breaks.', ('dawn', 'nonexistent'), 'fa-sun'),)
    wording: dict = field(default_factory=lambda: {'save': '%(stat)s test', 'roll_save': 'Roll a %(stat)s test'})
    sheet_sections: tuple = (('description', 'Description'), ('notes', 'Notes'))

    def new_character(self, rng=random):
        values = {key: rng.randint(-3, 3) for key in ('strength', 'agility', 'toughness')}
        values['hp'] = values['hp_max'] = max(1, values['toughness'] + rng.randint(1, 8))
        return values


GRIM = Grim()


# The engine: rules as data.

def test_stats_without_a_maximum_and_below_zero():
    assert GRIM.stat_bounds('agility') == (-3, 3) and GRIM.stat_bounds('agility', maximum=1) == (-3, 3)
    assert GRIM.stat_bounds('hp', maximum=5) == (-10, 5)  # HP stays within its maximum (and can go below 0).
    assert not GRIM.stat('strength').has_max and GRIM.stat('hp').has_max


def test_a_test_is_the_die_plus_the_ability_against_a_dr():
    assert GRIM.test_succeeds(10, 2) and not GRIM.test_succeeds(9, 2)          # DR 12.
    assert GRIM.test_succeeds(13, -1, target=12) and not GRIM.test_succeeds(13, -1, target=14)
    assert GRIM.test_target('strength') == 12 and GRIM.test_target('strength', target=8) == 8
    assert GRIM.test_target('strength', overloaded=True) == 14                   # Carrying too much.
    assert GRIM.test_target('toughness', overloaded=True) == 12                  # Only STR and AGI.
    plain = GameSystem(key='plain', name='Plain', hit_points=Stat('hp', 'HP', 'HP'))
    assert plain.test_target('hp') is None and plain.test_succeeds(7, 12)        # Cairn's roll-under saves.


def test_capacity_from_a_stat_armor_as_a_die_and_money():
    assert GRIM.capacity([{'id': 0, 'slots': 10}], {'strength': -1}) == 7       # Strength + 8.
    assert GRIM.capacity([{'id': 0, 'slots': 10}]) == 10                         # Without stats: the container's.
    items = [{'location': 0, 'tags': ['heavy armor']}]
    assert GRIM.armor_label(GRIM.armor_value(items)) == '-d6' and GRIM.armor_label(2) == '2'
    assert GRIM.currency == 'Silver' and GameSystem.currency == 'Gold'


def test_features_sections_and_new_characters():
    from system.cairn import CAIRN
    assert set(CAIRN.features) == set(FEATURES) and not any(GRIM.has(f) for f in FEATURES)
    assert GRIM.has_section('notes') and not GRIM.has_section('omens') and CAIRN.has_section('omens')
    made = GRIM.new_character(random.Random(487))
    assert set(made) == {'strength', 'agility', 'toughness', 'hp', 'hp_max'} and made['hp'] >= 1
    rolled = CAIRN.new_character(random.Random(487))  # Each stat's dice, current and maximum.
    assert 3 <= rolled['strength'] == rolled['strength_max'] <= 18 and 1 <= rolled['hp'] <= 6


def test_stats_switch_conditions_on_at_a_threshold():
    assert GRIM.conditions_reached({'hp': 3}) == ()
    assert GRIM.conditions_reached({'hp': 0}) == ('broken',)
    assert GRIM.conditions_reached({'hp': -2}) == ('broken', 'dead')  # In the system's order.
    assert Threshold('omens', 'blessed', at_least=3).reached(4) and not Threshold('hp', 'x', at_most=0).reached(None)


def test_a_procedure_groups_the_system_s_warden_rolls():
    dawn = GRIM.procedures[0]
    assert [roll.key for roll in GRIM.procedure_rolls(dawn)] == ['dawn']  # An unknown key is left out.
    assert GRIM.warden_roll('dawn').outcome(1) == 'A misery'


def test_the_browser_gets_the_same_data():
    data = GRIM.manifest()
    assert data['attributes'][0] == {'key': 'strength', 'abbr': 'STR', 'save': True, 'minimum': -3, 'maximum': 3,
                                     'has_max': False}
    assert data['save'] == {'die': 20, 'under': True, 'target': 12, 'targets': [8, 10, 12, 14, 16]}
    assert data['inventory']['capacity_from'] == ['strength', 8] and data['armor']['shown'] == [[1, '-d2'], [3, '-d6']]
    assert data['features'] == [] and data['warden_rolls'][0] == {'key': 'reaction', 'label': 'Reaction', 'notation': '2d6'}
    assert data['thresholds'][1] == {'stat': 'hp', 'condition': 'dead', 'at_most': -1, 'at_least': None}


def test_a_missing_table_reads_as_its_default():
    from kettlewright import Content
    content = Content(None, {})
    assert content.load('scars', {'Scars': []}) == {'Scars': []}
    with pytest.raises(KeyError):
        content.load('scars')  # A table the app needs has no default.


# The app, playing Grim.

@pytest.fixture
def grim(app_with_babel):
    """A Grim instance: user 1's character Kar (STR 1, AGI -2, TOU 0, HP 4/4) in user 1's party."""
    from app.lib.campaign_parties import create_campaign
    from app.models import Character, User, db
    app = app_with_babel
    with use_system(GRIM), app.app_context():
        db.session.add(User(id=1, username='ann', email='ann@example.com'))
        db.session.flush()
        party = create_campaign(1, 'Dying Lands').parties[0]
        db.session.flush()
        kar = Character(owner=1, owner_username='ann', name='Kar', url_name='kar', party_id=party.id, background='Wretch',
                        edition='2e', strength=1, hp=4, hp_max=4, gold=3, items='[]',
                        containers='[{"id": 0, "name": "Main", "slots": 8}]')
        kar.set_stat('agility', -2)
        kar.set_stat('toughness', 0)
        db.session.add(kar)
        db.session.flush()
        party.members = json.dumps([kar.id])
        db.session.commit()
        ids = party.id, kar.id
    with use_system(GRIM):
        yield app, login(app.test_client(), 1), ids


def test_the_sheet_plays_grim(grim):
    app, client, _ids = grim
    page = client.get('/users/ann/characters/kar/').get_data(as_text=True)
    assert 'character-stat-dashboard is-flow' in page        # Not Cairn's four named stats.
    assert 'id="character-quick-agility"' in page and 'min="-3" max="3"' in page
    assert 'id="character-quick-agility_max"' not in page    # No maximum of its own.
    assert 'id="character-test-target"' in page and 'STR test' in page and 'Silver' in page
    assert 'Marketplace' not in page and 'character-omens-container' not in page  # Not Grim's.
    assert 'character-background-container' not in page      # No backgrounds table.


def test_abilities_go_below_zero_within_their_bounds(grim):
    from app.models import Character, db
    app, client, (_party, kar_id) = grim
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'agility', 'value': '-3'}).status_code == 204
    over = client.post('/charedit/ann/kar/stat', data={'stat': 'agility', 'value': '4'})
    assert over.status_code == 400 and over.json['error'] == 'Enter a value between -3 and 3.'
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'agility_max', 'value': '3'}).status_code == 400
    with app.app_context():
        assert db.session.get(Character, kar_id).get_stat('agility') == -3


def test_a_test_rolls_against_the_chosen_dr_harder_when_overloaded(grim):
    from app.models import Character, db
    app, client, (_party, kar_id) = grim
    rolled = client.post('/charedit/ann/kar/roll', data={'save': 'strength', 'target': '8'}).json
    assert rolled['save']['target'] == 8 and ' · STR +1 · DR 8 · ' in rolled['result']
    assert client.post('/charedit/ann/kar/roll', data={'save': 'strength', 'target': '9'}).json['save']['target'] == 12
    with app.app_context():  # Ten items: more than Strength 1 + 8.
        kar = db.session.get(Character, kar_id)
        kar.items = json.dumps([{'id': str(n), 'name': 'Stone', 'tags': [], 'location': 0} for n in range(10)])
        db.session.commit()
        assert kar.mainCapacity() == 9 and kar.overloaded()
    assert client.post('/charedit/ann/kar/roll', data={'save': 'agility'}).json['save']['target'] == 14
    page = client.get('/users/ann/characters/kar/').get_data(as_text=True)
    assert 'Available HP: 0' not in page  # Over capacity isn't 0 HP in Grim (Inventory.full_means_zero_hp).
    assert client.post('/charedit/ann/kar/roll', data={'save': 'toughness'}).json['save']['target'] == 12


def test_creation_without_web_parts_of_its_own(grim):
    from app.models import Character, db
    app, client, (party_id, _kar) = grim
    page = client.get('/new_character/').get_data(as_text=True)
    assert 'The stats are rolled by the rules of Grim.' in page and 'name="agility"' in page
    assert client.get('/new_character/barebones/').status_code == 404
    made = client.post('/new_character/', data={'name': 'Grete', 'background': 'Wretch', 'strength': '2',
                                                 'agility': '-3', 'toughness': '1', 'hp': '5', 'hp_max': '6'})
    assert made.status_code == 302 and made.headers['Location'].endswith('/users/ann/characters/grete/')
    bad = client.post('/new_character/', data={'name': 'Nope', 'strength': '9', 'agility': '0', 'toughness': '0',
                                                'hp': '1', 'hp_max': '1'})
    assert bad.status_code == 400
    with app.app_context():
        grete = Character.query.filter_by(url_name='grete').one()
        assert (grete.strength, grete.get_stat('agility'), grete.hp, grete.hp_max) == (2, -3, 5, 6)
        assert grete.background == 'Wretch' and grete.party_id is None
    joined = client.post('/new_character/', data={'name': 'Hild', 'strength': '0', 'agility': '0', 'toughness': '0',
                                                  'hp': '3', 'hp_max': '3', 'party_code': _join_code(app, party_id)})
    assert joined.status_code == 302
    with app.app_context():
        assert Character.query.filter_by(url_name='hild').one().party_id == party_id


def _join_code(app, party_id):
    from app.models import Party, db
    with app.app_context():
        return db.session.get(Party, party_id).join_code


def test_cairn_s_features_are_hidden_and_closed(grim):
    app, client, (party_id, _kar) = grim
    party = client.get(_party_url(app, party_id)).get_data(as_text=True)
    assert 'id="dungeon-search-modal"' not in party and 'Make Camp' not in party and 'Marketplace' not in party
    assert 'wilderness/event' not in party and 'dungeon/event' not in party  # Cairn's procedures; Grim has its own.
    assert 'data-warden-roll="reaction"' in party and 'data-warden-roll="fate"' not in party
    assert client.get('/marketplace/ann/kar/0').status_code == 404
    assert client.post(f'/party/{party_id}/dungeon', data={'action': 'search'}).status_code == 404
    assert client.post(f'/party/{party_id}/wilderness/event').status_code == 404
    assert client.get('/users/ann/characters/kar/print/portrait').status_code == 404  # No PDF sheet.
    assert 'pdf-portrait' not in client.get('/users/ann/characters/kar/').get_data(as_text=True)
    for path in ('/tools/', '/campaigns/', '/users/ann/characters/', '/charedit/ann/kar', '/api/v1/monsters'):
        assert client.get(path).status_code == 200, path
    random_character = client.get('/api/v1/characters/random').json
    assert random_character['game_system'] == 'grim' and -3 <= random_character['agility'] <= 3


def _party_url(app, party_id):
    from app.models import Party, db
    with app.app_context():
        party = db.session.get(Party, party_id)
        return f'/users/{party.owner_username}/parties/{party.party_url}/'


def test_a_character_s_json_round_trip_keeps_negative_abilities(grim):
    from app.models import Character, db
    app, client, _ids = grim
    data = json.loads(client.get('/charedit/export/ann/kar?format=json').get_data(as_text=True))
    assert data['game_system'] == 'grim' and data['agility'] == -2
    form = {key: json.dumps(value) if isinstance(value, (list, dict)) else '' if value is None else str(value)
            for key, value in data.items()}
    form.update(name='Kar Again', pets='[]', system_stats=json.dumps({'agility': -2, 'toughness': 0}))
    assert client.post('/new_from_json/', data=form).status_code == 302
    with app.app_context():
        again = Character.query.filter_by(name='Kar Again').one()
        assert (again.strength, again.get_stat('agility')) == (1, -2)


def test_hp_below_zero_switches_on_broken_then_dead(grim):
    from app.models import Character, db
    app, client, (_party, kar_id) = grim
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '0'}).status_code == 204
    with app.app_context():
        kar = db.session.get(Character, kar_id)
        assert kar.get_stat('broken') is True and not kar.get_stat('dead')
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '-2'}).status_code == 204
    with app.app_context():
        kar = db.session.get(Character, kar_id)
        assert kar.hp == -2 and kar.get_stat('dead') is True
    # Healing doesn't switch them off: that is the player's (the rules say when).
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '3'}).status_code == 204
    with app.app_context():
        assert db.session.get(Character, kar_id).get_stat('broken') is True
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '-11'}).status_code == 400  # Its minimum.


def test_the_warden_has_the_system_s_procedures(grim):
    app, client, (party_id, _kar) = grim
    page = client.get(_party_url(app, party_id)).get_data(as_text=True)
    assert 'id="procedures-tab"' in page and 'id="procedure-dawn"' in page and 'Roll as the day breaks.' in page
    assert 'data-procedure-roll="dawn" data-dice="d6"' in page and 'Make Camp' not in page
    rolled = client.post('/warden/roll', data={'party_id': party_id, 'kind': 'dawn'}).json
    assert 'Dawn' in rolled['result']


def test_the_docs_example_system_is_the_one_these_tests_play():
    """docs/game-systems.md's 'A small system, complete' runs as written, and says what Grim says."""
    import re
    from pathlib import Path
    doc = (Path(__file__).parents[2] / 'docs' / 'game-systems.md').read_text()
    code = re.search(r'`system/grim/system\.py`:\n\n```python\n(.*?)```', doc, re.S)[1]
    namespace = {'__file__': 'system/grim/system.py', '__name__': 'grim_example'}
    exec(compile(code, 'docs/game-systems.md', 'exec'), namespace)
    example = namespace['GRIM']
    assert example.key == 'grim' and example.stat_bounds('agility') == (-3, 3)
    assert example.conditions_reached({'hp': -1}) == ('broken', 'dead')
    assert example.test_target('agility', overloaded=True) == 14 and example.capacity([], {'strength': 1}) == 9
    assert [roll.key for roll in example.procedure_rolls(example.procedures[0])] == ['dawn']
    assert set(example.new_character(random.Random(1))) == {'strength', 'agility', 'toughness', 'hp', 'hp_max'}
