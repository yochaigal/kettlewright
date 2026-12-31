"""#487: a fork's system that is only data runs the whole app.

Grim is made up for these tests: abilities are modifiers from -3 to +3 with no maximum, a test
is d20 + ability against a DR (12, two harder when carrying more than Strength + 8), armor is a die off the damage,
money is coins; HP can go below 0, and the character is Down at 0 and Dead below it; the Warden has a procedure of
Grim's own. It ships no tables and no web parts, and has none of Cairn's features (the Marketplace, its party
procedures, Barebones), so the app's plain parts and empty tables stand in.
"""

import json
import os
import random
from dataclasses import dataclass, field

import pytest

from kettlewright import (
    BAREBONES,
    DUNGEON_TURNS,
    FEATURES,
    MAKE_CAMP,
    MARKETPLACE,
    OUT_OF_PLAY,
    WILDERNESS,
    ZERO_HP,
    Advancement,
    Armor,
    Attack,
    Choice,
    Condition,
    GameSystem,
    Inventory,
    Procedure,
    Rest,
    SheetList,
    Stat,
    Threshold,
    WardenRoll,
    use_system,
)
from tests.helpers import login


def ability(key, abbr):
    return Stat(key, abbr, abbr, save=True, minimum=-3, maximum=3, has_max=False)


@dataclass(frozen=True)
class Grim(GameSystem):
    key: str = 'grim'
    name: str = 'Grim'
    hit_points: Stat = Stat('hp', 'HP', 'Hit Points', minimum=-10)
    attributes: tuple = (ability('strength', 'STR'), ability('speed', 'SPD'), ability('grit', 'GRT'))
    conditions: tuple = (
        Condition('down', 'Down', frozenset({ZERO_HP})),
        Condition('dead', 'Dead', frozenset({OUT_OF_PLAY})),
    )
    thresholds: tuple = (Threshold('hp', 'down', at_most=0), Threshold('hp', 'dead', at_most=-1))
    inventory: Inventory = field(
        default_factory=lambda: Inventory(
            main_slots=8, capacity_from=('strength', 8), overload_penalty=(('strength', 2), ('speed', 2))
        )
    )
    armor: Armor = field(
        default_factory=lambda: Armor(
            tags=(('light armor', 1), ('heavy armor', 3)), maximum=3, shown=((1, '-d2'), (3, '-d6'))
        )
    )
    save_target: int = 12
    save_targets: tuple = (8, 10, 12, 14, 16)
    currency: str = 'Coins'
    warden_rolls: tuple = (
        WardenRoll('reaction', 'Reaction', (6, 6), '2d6'),
        WardenRoll('dawn', 'Dawn', (6,), 'd6', ((1, 'A misery'), (6, 'Nothing yet'))),
    )
    procedures: tuple = (Procedure('dawn', 'Dawn', 'Roll as the day breaks.', ('dawn', 'nonexistent'), 'fa-sun'),)
    wording: dict = field(default_factory=lambda: {'save': '%(stat)s test', 'roll_save': 'Roll a %(stat)s test'})
    sheet_sections: tuple = (('description', 'Description'), ('notes', 'Notes'))

    def new_character(self, rng=random):
        values = {key: rng.randint(-3, 3) for key in ('strength', 'speed', 'grit')}
        values['hp'] = values['hp_max'] = max(1, values['grit'] + rng.randint(1, 8))
        return values


GRIM = Grim()


# The engine: rules as data.


def test_stats_without_a_maximum_and_below_zero():
    assert GRIM.stat_bounds('speed') == (-3, 3) and GRIM.stat_bounds('speed', maximum=1) == (-3, 3)
    assert GRIM.stat_bounds('hp', maximum=5) == (-10, 5)  # HP stays within its maximum (and can go below 0).
    assert not GRIM.stat('strength').has_max and GRIM.stat('hp').has_max


def test_a_test_is_the_die_plus_the_ability_against_a_dr():
    assert GRIM.test_succeeds(10, 2) and not GRIM.test_succeeds(9, 2)  # DR 12.
    assert GRIM.test_succeeds(13, -1, target=12) and not GRIM.test_succeeds(13, -1, target=14)
    assert GRIM.test_target('strength') == 12 and GRIM.test_target('strength', target=8) == 8
    assert GRIM.test_target('strength', overloaded=True) == 14  # Carrying too much.
    assert GRIM.test_target('grit', overloaded=True) == 12  # Only STR and SPD.
    plain = GameSystem(key='plain', name='Plain', hit_points=Stat('hp', 'HP', 'HP'))
    assert plain.test_target('hp') is None and plain.test_succeeds(7, 12)  # Cairn's roll-under saves.


def test_capacity_from_a_stat_armor_as_a_die_and_money():
    assert GRIM.capacity([{'id': 0, 'slots': 10}], {'strength': -1}) == 7  # Strength + 8.
    assert GRIM.capacity([{'id': 0, 'slots': 10}]) == 10  # Without stats: the container's.
    items = [{'location': 0, 'tags': ['heavy armor']}]
    assert GRIM.armor_label(GRIM.armor_value(items)) == '-d6' and GRIM.armor_label(2) == '2'
    assert GRIM.currency == 'Coins' and GameSystem.currency == 'Gold'


def test_features_sections_and_new_characters():
    from system.cairn import CAIRN

    assert set(CAIRN.features) == set(FEATURES) and not any(GRIM.has(f) for f in FEATURES)
    assert GRIM.has_section('notes') and not GRIM.has_section('omens') and CAIRN.has_section('omens')
    made = GRIM.new_character(random.Random(487))
    assert set(made) == {'strength', 'speed', 'grit', 'hp', 'hp_max'} and made['hp'] >= 1
    rolled = CAIRN.new_character(random.Random(487))  # Each stat's dice, current and maximum.
    assert 3 <= rolled['strength'] == rolled['strength_max'] <= 18 and 1 <= rolled['hp'] <= 6


def test_stats_switch_conditions_on_at_a_threshold():
    assert GRIM.conditions_reached({'hp': 3}) == ()
    assert GRIM.conditions_reached({'hp': 0}) == ('down',)
    assert GRIM.conditions_reached({'hp': -2}) == ('down', 'dead')  # In the system's order.
    assert Threshold('omens', 'blessed', at_least=3).reached(4) and not Threshold('hp', 'x', at_most=0).reached(None)


def test_a_procedure_groups_the_system_s_warden_rolls():
    dawn = GRIM.procedures[0]
    assert [roll.key for roll in GRIM.procedure_rolls(dawn)] == ['dawn']  # An unknown key is left out.
    assert GRIM.warden_roll('dawn').outcome(1) == 'A misery'


def test_the_browser_gets_the_same_data():
    data = GRIM.manifest()
    assert data['attributes'][0] == {
        'key': 'strength',
        'abbr': 'STR',
        'save': True,
        'minimum': -3,
        'maximum': 3,
        'has_max': False,
    }
    assert data['save'] == {'die': 20, 'under': True, 'target': 12, 'targets': [8, 10, 12, 14, 16]}
    assert data['inventory']['capacity_from'] == ['strength', 8] and data['armor']['shown'] == [[1, '-d2'], [3, '-d6']]
    assert data['features'] == [] and data['warden_rolls'][0] == {
        'key': 'reaction',
        'label': 'Reaction',
        'notation': '2d6',
    }
    assert data['thresholds'][1] == {'stat': 'hp', 'condition': 'dead', 'at_most': -1, 'at_least': None}


def test_a_missing_table_reads_as_its_default():
    from kettlewright import Content

    content = Content(None, {})
    for read in (content.read, content.load):
        assert read('scars', {'Scars': []}) == {'Scars': []}
        with pytest.raises(KeyError):
            read('scars')  # A table the app needs has no default.


def test_a_table_is_the_same_for_those_who_read_it_and_a_copy_for_those_who_change_it(tmp_path):
    from kettlewright import Content

    content = Content(tmp_path, {'omens': 'signs.json'})
    file = tmp_path / 'signs.json'
    file.write_text('{"Omens": ["A comet"]}')
    table = content.read('omens')
    assert table == {'Omens': ['A comet']} and content.read('omens') is table
    with pytest.raises(TypeError):
        table['Omens'].append('An eclipse')  # In the tests (conftest.py); in the app it would change for everyone.
    own = content.load('omens')
    own['Omens'].append('An eclipse')
    assert content.read('omens') is table and content.load('omens') == table
    file.write_text('{"Omens": []}')
    os.utime(file, ns=(1, 1))
    assert content.read('omens') == {'Omens': []}  # An edited file is read again.


# The app, playing Grim.


@pytest.fixture
def grim(app_with_babel):
    """A Grim instance: user 1's character Kar (STR 1, SPD -2, GRT 0, HP 4/4) in user 1's party."""
    from app.lib.campaign_parties import create_campaign
    from app.models import Character, User, db

    app = app_with_babel
    with use_system(GRIM), app.app_context():
        db.session.add(User(id=1, username='ann', email='ann@example.com'))
        db.session.flush()
        party = create_campaign(1, 'Dying Lands').parties[0]
        db.session.flush()
        kar = Character(
            owner=1,
            owner_username='ann',
            name='Kar',
            url_name='kar',
            party_id=party.id,
            background='Wretch',
            edition='2e',
            strength=1,
            hp=4,
            hp_max=4,
            gold=3,
            items='[]',
            containers='[{"id": 0, "name": "Main", "slots": 8}]',
        )
        kar.set_stat('speed', -2)
        kar.set_stat('grit', 0)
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
    assert 'character-stat-dashboard is-flow' in page  # Not Cairn's four named stats.
    assert 'id="character-quick-speed"' in page and 'min="-3" max="3"' in page
    assert 'id="character-quick-speed_max"' not in page  # No maximum of its own.
    assert 'id="character-test-target"' in page and 'STR test' in page and 'Coins' in page
    assert 'Marketplace' not in page and 'character-omens-container' not in page  # Not Grim's.
    assert 'character-background-container' not in page  # No backgrounds table.


def test_abilities_go_below_zero_within_their_bounds(grim):
    from app.models import Character, db

    app, client, (_party, kar_id) = grim
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'speed', 'value': '-3'}).status_code == 204
    over = client.post('/charedit/ann/kar/stat', data={'stat': 'speed', 'value': '4'})
    assert over.status_code == 400 and over.json['error'] == 'Enter a value between -3 and 3.'
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'speed_max', 'value': '3'}).status_code == 400
    with app.app_context():
        assert db.session.get(Character, kar_id).get_stat('speed') == -3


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
    assert client.post('/charedit/ann/kar/roll', data={'save': 'speed'}).json['save']['target'] == 14
    page = client.get('/users/ann/characters/kar/').get_data(as_text=True)
    assert 'Available HP: 0' not in page  # Over capacity isn't 0 HP in Grim (Inventory.full_means_zero_hp).
    assert client.post('/charedit/ann/kar/roll', data={'save': 'grit'}).json['save']['target'] == 12


def test_creation_without_web_parts_of_its_own(grim):
    from app.models import Character, db

    app, client, (party_id, _kar) = grim
    page = client.get('/new_character/').get_data(as_text=True)
    assert 'The stats are rolled by the rules of Grim.' in page and 'name="speed"' in page
    assert client.get('/new_character/barebones/').status_code == 404
    made = client.post(
        '/new_character/',
        data={
            'name': 'Grete',
            'background': 'Wretch',
            'strength': '2',
            'speed': '-3',
            'grit': '1',
            'hp': '5',
            'hp_max': '6',
        },
    )
    assert made.status_code == 302 and made.headers['Location'].endswith('/users/ann/characters/grete/')
    bad = client.post(
        '/new_character/', data={'name': 'Nope', 'strength': '9', 'speed': '0', 'grit': '0', 'hp': '1', 'hp_max': '1'}
    )
    assert bad.status_code == 400
    with app.app_context():
        grete = Character.query.filter_by(url_name='grete').one()
        assert (grete.strength, grete.get_stat('speed'), grete.hp, grete.hp_max) == (2, -3, 5, 6)
        assert grete.background == 'Wretch' and grete.party_id is None
    joined = client.post(
        '/new_character/',
        data={
            'name': 'Hild',
            'strength': '0',
            'speed': '0',
            'grit': '0',
            'hp': '3',
            'hp_max': '3',
            'party_code': _join_code(app, party_id),
        },
    )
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
    for path in ('/tools/', '/campaigns/', '/users/ann/characters/', '/api/v1/monsters'):
        assert client.get(path).status_code == 200, path
    assert client.get('/charedit/ann/kar').status_code == 302  # The retired editor opens the sheet.
    random_character = client.get('/api/v1/characters/random').json
    assert random_character['game_system'] == 'grim' and -3 <= random_character['speed'] <= 3


def _party_url(app, party_id):
    from app.models import Party, db

    with app.app_context():
        party = db.session.get(Party, party_id)
        return f'/users/{party.owner_username}/parties/{party.party_url}/'


def test_a_character_s_json_round_trip_keeps_negative_abilities(grim):
    from app.models import Character, db

    app, client, _ids = grim
    data = json.loads(client.get('/charedit/export/ann/kar?format=json').get_data(as_text=True))
    assert data['game_system'] == 'grim' and data['speed'] == -2
    form = {
        key: json.dumps(value) if isinstance(value, (list, dict)) else '' if value is None else str(value)
        for key, value in data.items()
    }
    form.update(name='Kar Again', pets='[]', system_stats=json.dumps({'speed': -2, 'grit': 0}))
    assert client.post('/new_from_json/', data=form).status_code == 302
    with app.app_context():
        again = Character.query.filter_by(name='Kar Again').one()
        assert (again.strength, again.get_stat('speed')) == (1, -2)


def test_hp_below_zero_switches_on_down_then_dead(grim):
    from app.models import Character, db

    app, client, (_party, kar_id) = grim
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '0'}).status_code == 204
    with app.app_context():
        kar = db.session.get(Character, kar_id)
        assert kar.get_stat('down') is True and not kar.get_stat('dead')
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '-2'}).status_code == 204
    with app.app_context():
        kar = db.session.get(Character, kar_id)
        assert kar.hp == -2 and kar.get_stat('dead') is True
    # Healing doesn't switch them off: that is the player's (the rules say when).
    assert client.post('/charedit/ann/kar/stat', data={'stat': 'hp', 'value': '3'}).status_code == 204
    with app.app_context():
        assert db.session.get(Character, kar_id).get_stat('down') is True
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
    assert example.key == 'grim' and example.stat_bounds('speed') == (-3, 3)
    assert example.conditions_reached({'hp': -1}) == ('down', 'dead')
    assert example.test_target('speed', overloaded=True) == 14 and example.capacity([], {'strength': 1}) == 9
    assert [roll.key for roll in example.procedure_rolls(example.procedures[0])] == ['dawn']
    assert set(example.new_character(random.Random(1))) == {'strength', 'speed', 'grit', 'hp', 'hp_max'}


# More mechanics: scores with modifiers, a capacity floor, coins by the hundred, an armor class,
# and a choice that shapes creation. Each is data on a system; Cairn's and Grim's defaults are unchanged.


@dataclass(frozen=True)
class Scored(GameSystem):
    key: str = 'scored'
    name: str = 'Scored'
    hit_points: Stat = Stat('hp', 'HP', 'HP')
    attributes: tuple = (
        Stat('strength', 'STR', 'Strength', save=True, roll=(3, 6), minimum=1, maximum=20, has_max=False),
        Stat('dexterity', 'DEX', 'Dexterity', save=True, roll=(3, 6), minimum=1, maximum=20, has_max=False),
    )
    score_modifiers: tuple = ((3, -4), (5, -3), (7, -2), (9, -1), (11, 0), (13, 1), (15, 2), (17, 3), (99, 4))
    save_target: int = 12
    difficulty_name: str = 'DC'
    inventory: Inventory = field(
        default_factory=lambda: Inventory(
            capacity_from=('strength', 0), capacity_minimum=10, coins_per_slot=100, coins_free=100
        )
    )
    armor: Armor = field(
        default_factory=lambda: Armor(
            base=10, base_stat='dexterity', sets=(('leather', 11, True), ('plate', 15, False)), tags=(('shield', 2),)
        )
    )
    armor_name: str = 'AC'
    creation_choices: tuple = (
        Choice('size', 'Size', (('big', 'Big'), ('small', 'Small'))),
        Choice('kin', 'Kin', (('elf', 'Elf'), ('dwarf', 'Dwarf'))),
    )

    def new_character(self, rng=random, choices=None):
        values = super().new_character(rng)
        values['hp'] = values['hp_max'] = 8 if (choices or {}).get('size') == 'big' else 4
        return values


SCORED = Scored()


def test_a_score_s_modifier_is_what_a_test_adds():
    assert [SCORED.stat_modifier('strength', s) for s in (3, 4, 9, 10, 11, 12, 15, 18, 20)] == [
        -4,
        -3,
        -1,
        0,
        0,
        1,
        2,
        4,
        4,
    ]
    assert SCORED.test_succeeds(10, SCORED.stat_modifier('strength', 14), target=12)  # 10 + 2.
    assert GRIM.stat_modifier('strength', 2) == 2  # A modifier is itself.


def test_a_capacity_floor_and_coins_by_the_hundred():
    assert SCORED.capacity([], {'strength': 8}) == 10 and SCORED.capacity([], {'strength': 14}) == 14
    assert [SCORED.inventory.coin_slots(c) for c in (0, 100, 101, 200, 250)] == [0, 0, 1, 1, 2]
    from system.cairn import CAIRN

    assert [CAIRN.inventory.coin_slots(c) for c in (99, 100, 900)] == [0, 1, 1]  # Cairn: one, from 100gp.
    assert SCORED.inventory.item_size({'coin_slots': 3}) == 3  # The app's coins stand-in.


def test_an_armor_class_from_a_base_a_stat_and_what_is_worn():
    worn = lambda *tags: [{'location': 0, 'tags': [tag]} for tag in tags]
    assert SCORED.armor_value([], stats={'dexterity': 14}) == 12  # 10 + DEX +2.
    assert SCORED.armor_value(worn('leather', 'shield'), stats={'dexterity': 14}) == 15  # 11 + 2 + 2.
    assert SCORED.armor_value(worn('leather', 'plate'), stats={'dexterity': 14}) == 15  # The best: plate, no DEX.
    assert SCORED.armor_value([{'location': 1, 'tags': ['plate']}], stats={'dexterity': 8}) == 9  # Not worn.
    from system.cairn import CAIRN

    assert CAIRN.armor_value(worn('2 Armor', '3 Armor')) == 3  # Cairn: the sum, up to 3.


def test_a_choice_shapes_a_new_character():
    assert SCORED.choices_made({'size': 'big', 'kin': 'orc', 'x': 'y'}) == {'size': 'big'}  # Only valid ones.
    assert SCORED.choice_labels({'kin': 'dwarf', 'size': 'big'}) == ['Big', 'Dwarf']  # In the system's order.
    assert SCORED.new_character(random.Random(1), {'size': 'big'})['hp'] == 8
    data = SCORED.manifest()
    assert data['score_modifiers'][0] == [3, -4]
    assert data['creation_choices'][0] == {
        'key': 'size',
        'label': 'Size',
        'options': [['big', 'Big'], ['small', 'Small']],
    }
    assert data['armor']['sets'] == [['leather', 11, True], ['plate', 15, False]] and data['armor']['base'] == 10
    assert data['inventory']['coins_per_slot'] == 100 and data['inventory']['capacity_minimum'] == 10


def test_the_app_plays_scores_coins_and_an_armor_class(app_with_babel):
    from app.lib.campaign_parties import create_campaign
    from app.models import Character, User, db

    app = app_with_babel
    with use_system(SCORED):
        with app.app_context():
            db.session.add(User(id=1, username='ann', email='ann@example.com'))
            db.session.commit()
        client = login(app.test_client(), 1)
        page = client.get('/new_character/?size=big&kin=dwarf').get_data(as_text=True)
        assert 'name="size"' in page and 'name="kin"' in page and '<option value="big" selected>' in page
        assert '<input type="hidden" name="kin" value="dwarf">' in page
        made = client.post(
            '/new_character/',
            data={
                'name': 'Tess',
                'size': 'big',
                'kin': 'dwarf',
                'strength': '14',
                'dexterity': '14',
                'hp': '8',
                'hp_max': '8',
            },
        )
        assert made.status_code == 302
        with app.app_context():
            tess = Character.query.filter_by(url_name='tess').one()
            assert tess.choices() == {'size': 'big', 'kin': 'dwarf'} and tess.choice_labels() == ['Big', 'Dwarf']
            tess.items = json.dumps([{'id': 'l', 'name': 'Leather', 'tags': ['leather'], 'location': 0}])
            tess.gold = 250
            db.session.commit()
            assert tess.armorValue() == 13 and tess.mainCapacity() == 14 and tess.occupiedMainSlots() == 3
        sheet = client.get('/users/ann/characters/tess/').get_data(as_text=True)
        assert '<p class="stat-modifier">+2</p>' in sheet and '>AC<' in sheet and 'Main (3/14)' in sheet
        rolled = client.post('/charedit/ann/tess/roll', data={'save': 'strength', 'target': '12'}).json
        assert rolled['save']['bonus'] == 2 and ' · STR 14 (+2) · DC 12 · ' in rolled['result']


# The rest of a session's play as data: attacks, levels, lists of spells, a rest that rolls, choices kept, monsters
# with signed stats. Delver is made up; Cairn has none of these, and plays as before.


@dataclass(frozen=True)
class Delver(Scored):
    key: str = 'delver'
    name: str = 'Delver'
    attributes: tuple = (
        Stat('strength', 'STR', 'Strength', save=True, roll=(3, 6), minimum=1, maximum=20, has_max=False),
        Stat('dexterity', 'DEX', 'Dexterity', save=True, roll=(3, 6), minimum=1, maximum=20, has_max=False),
        Stat('intelligence', 'INT', 'Intelligence', save=True, roll=(3, 6), minimum=1, maximum=20, has_max=False),
        Stat('level', 'LVL', 'Level', minimum=1, maximum=10, has_max=False),
        Stat('xp', 'XP', 'Experience'),
    )
    attack: Attack = field(
        default_factory=lambda: Attack(
            by_tag=(('ranged', 'dexterity'),), best_by_tag=(('finesse', ('strength', 'dexterity')),)
        )
    )
    advancement: Advancement = field(
        default_factory=lambda: Advancement(hp_choice='size', hp_dice=(('big', 8), ('small', 4)), hp_stat='strength')
    )
    sheet_lists: tuple = (
        SheetList('spells', 'Spells', check_stats=('intelligence',), check_target=10, lose_on_failure=True),
        SheetList('talents', 'Talents', uses=True),
    )
    rest: Rest = field(default_factory=lambda: Rest(heal=(1, 6), heal_stat='strength', clears=('dying',)))
    conditions: tuple = (Condition('dying', 'Dying', frozenset({ZERO_HP})),)


DELVER = Delver()


def test_an_attack_adds_the_stat_its_weapon_picks():
    values = {'strength': 14, 'dexterity': 8}
    assert DELVER.attack_stat({'tags': ['d8']}, values) == 'strength' and DELVER.attack_bonus({'tags': []}, values) == 2
    assert (
        DELVER.attack_stat({'tags': ['ranged']}, values) == 'dexterity'
        and DELVER.attack_bonus({'tags': ['ranged']}, values) == -1
    )
    assert DELVER.attack_stat({'tags': ['finesse']}, {'strength': 8, 'dexterity': 16}) == 'dexterity'  # The better.
    assert GRIM.attack is None and GRIM.attack_stat({'tags': []}) is None


def test_a_level_up_when_xp_fills():
    assert not DELVER.can_level_up({'level': 1, 'xp': 9, 'xp_max': 10})
    assert DELVER.can_level_up({'level': 1, 'xp': 10, 'xp_max': 10})
    changes, roll = DELVER.level_up(
        {'level': 1, 'xp': 12, 'xp_max': 10, 'hp': 5, 'hp_max': 8, 'strength': 14}, {'size': 'big'}, random.Random(4)
    )
    assert changes['level'] == 2 and changes['xp'] == 0 and changes['xp_max'] == 20 and roll['die'] == 8
    assert changes['hp_max'] == 8 + roll['gain'] and roll['gain'] == max(1, roll['rolled'] + 2)


def test_a_rest_that_rolls_and_clears():
    rested = DELVER.rested({'hp': 2, 'hp_max': 9, 'strength': 14}, ('dying',), random.Random(1))
    assert 2 < rested['hp'] <= 9 and len(rested['healed']) == 1 and rested['clears'] == ('dying',)
    from system.cairn import CAIRN

    assert CAIRN.rested({'hp': 1, 'hp_max': 6}, ())['hp'] == 6  # Cairn: all HP.
    assert CAIRN.rested({'hp': 1, 'hp_max': 6}, ('deprived',))['hp'] == 1  # Not while Deprived.


@pytest.fixture
def delver(app_with_babel):
    """A Delver instance: user 1's Mira (STR 14, DEX 8, INT 12, level 1, XP 10/10, HP 3/8, big, elf) with a dagger."""
    from app.lib.campaign_parties import create_campaign
    from app.models import Character, User, db

    app = app_with_babel
    with use_system(DELVER), app.app_context():
        db.session.add(User(id=1, username='ann', email='ann@example.com'))
        db.session.flush()
        party = create_campaign(1, 'Deep').parties[0]
        db.session.flush()
        mira = Character(
            owner=1,
            owner_username='ann',
            name='Mira',
            url_name='mira',
            party_id=party.id,
            background='Delver',
            edition='2e',
            strength=14,
            dexterity=8,
            hp=3,
            hp_max=8,
            gold=0,
            items=json.dumps([{'id': 'dg', 'name': 'Dagger', 'tags': ['d4', 'finesse'], 'location': 0, 'dice': [4]}]),
            containers='[{"id": 0, "name": "Main", "slots": 10}]',
        )
        for stat, value in dict(intelligence=12, level=1, xp=10, xp_max=10).items():
            mira.set_stat(stat, value)
        mira.set_choices({'size': 'big', 'kin': 'elf'})
        db.session.add(mira)
        db.session.flush()
        party.members = json.dumps([mira.id])
        db.session.commit()
    with use_system(DELVER):
        yield app, login(app.test_client(), 1)


def test_attacks_levels_and_choices_on_the_sheet(delver):
    from app.models import Character, PartyRoll, db

    app, client = delver
    page = client.get('/users/ann/characters/mira/').get_data(as_text=True)
    assert 'data-attack-item="dg"' in page and 'Big · Elf' in page and 'character-level-up' in page
    rolled = client.post('/charedit/ann/mira/roll', data={'attack': 'dg', 'dice': 'd20'}).json
    assert rolled['attack']['stat'] == 'strength' and rolled['attack']['bonus'] == 2  # Finesse: the better of STR, DEX.
    assert ' · STR · Attack: Dagger' in rolled['result']
    with app.app_context():
        assert PartyRoll.query.one().result == rolled['result']
    leveled = client.post('/charedit/ann/mira/level-up')
    assert (
        leveled.status_code == 200 and json.loads(leveled.headers['HX-Trigger'])['scar-notice']['title'] == 'Level up'
    )
    with app.app_context():
        mira = db.session.get(Character, 1)
        assert mira.get_stat('level') == 2 and mira.get_stat('xp') == 0 and mira.get_stat('xp_max') == 20
        assert 8 < mira.hp_max <= 8 + 8 + 2
    assert client.post('/charedit/ann/mira/level-up').status_code == 400  # XP isn't there yet.


def test_lists_spells_lost_on_a_failed_check_and_back_after_a_rest(delver):
    from app.models import Character, db

    app, client = delver
    assert (
        client.post('/charedit/ann/mira/lists/spells/add', data={'name': 'Light', 'note': 'A glow.'}).status_code == 200
    )
    client.post('/charedit/ann/mira/lists/talents/add', data={'name': 'Second wind', 'uses_max': '2'})
    assert client.post('/charedit/ann/mira/lists/nope/add', data={'name': 'X'}).status_code == 400
    with app.app_context():
        lists = db.session.get(Character, 1).lists()
        spell, talent = lists['spells'][0], lists['talents'][0]
        assert spell['stat'] == 'intelligence' and talent['uses'] == 2 and 'uses' not in spell
    client.post(f"/charedit/ann/mira/lists/talents/{talent['id']}/uses", data={'step': '-1'})
    for _ in range(40):  # INT 12 (+1) against 10: a failure loses the spell.
        checked = client.post(f"/charedit/ann/mira/lists/spells/{spell['id']}/check").json
        assert checked['save']['target'] == 10 and checked['result'].endswith(' · Light')
        if not checked['save']['success']:
            break
    with app.app_context():
        lists = db.session.get(Character, 1).lists()
        assert lists['spells'][0]['lost'] and lists['talents'][0]['uses'] == 1
    assert client.post(f"/charedit/ann/mira/lists/spells/{spell['id']}/check").status_code == 404  # Lost.
    page = client.get('/charedit/ann/mira/lists').get_data(as_text=True)
    assert 'Lost until you rest' in page and 'Second wind' in page
    rested = client.post('/charedit/rest/ann/mira')
    assert 'Rolled d6' in json.loads(rested.headers['HX-Trigger'])['scar-notice']['lines'][0]
    with app.app_context():
        mira = db.session.get(Character, 1)
        lists = mira.lists()
        assert not lists['spells'][0]['lost'] and lists['talents'][0]['uses'] == 2 and 3 < mira.hp <= 8
    data = json.loads(client.get('/charedit/export/ann/mira?format=json').get_data(as_text=True))
    assert (
        data['system_choices'] == {'kin': 'elf', 'size': 'big'} and data['sheet_lists']['spells'][0]['name'] == 'Light'
    )
    form = {k: json.dumps(v) if isinstance(v, (list, dict)) else '' if v is None else str(v) for k, v in data.items()}
    form.update(name='Mira Again', pets='[]', system_stats=json.dumps({'intelligence': 12, 'level': 2}))
    form['sheet_lists'] = json.dumps({'spells': [{'name': 'Light', 'stat': 'charisma'}, {'name': ''}], 'nope': [{}]})
    assert client.post('/new_from_json/', data=form).status_code == 302
    with app.app_context():
        again = Character.query.filter_by(name='Mira Again').one()
        assert again.choices() == {'kin': 'elf', 'size': 'big'}
        assert [(e['name'], e['stat']) for e in again.lists()['spells']] == [('Light', 'intelligence')]


def test_monsters_read_signed_stats_and_the_system_s_armor_name():
    from app.lib.monsters import monster_default, parse_monster

    with use_system(GRIM):
        monster = parse_monster('# Wretch\n6 HP, -1 STR, +2 SPD, scratch (d4)')
        assert (monster['strength'], monster['speed'], monster['grit']) == (-1, 2, 0)  # Default: 0, not 10.
        assert monster['attack'] == 'scratch (d4)'
        with pytest.raises(ValueError, match='such as 8 HP, 1 STR'):
            parse_monster('# Nothing\nno stats')
    with use_system(SCORED):
        assert parse_monster('# Guard\n9 HP, 15 AC, 12 STR')['armor'] == 15
    from system.cairn import CAIRN

    assert monster_default(CAIRN.attributes[0]) == 10


def test_a_system_s_own_translations_are_merged_after_the_app_s(tmp_path):
    from flask import Flask
    from kettlewright.web import add_translations

    (tmp_path / 'translations' / 'es').mkdir(parents=True)
    app = Flask('x')
    add_translations(app, Grim(home=str(tmp_path)))
    assert app.config['BABEL_TRANSLATION_DIRECTORIES'] == f"translations;{tmp_path / 'translations'}"
    add_translations(app, Grim(home=str(tmp_path)))  # Once.
    assert app.config['BABEL_TRANSLATION_DIRECTORIES'].count(';') == 1
    other = Flask('y')
    add_translations(other, GRIM)  # A system without translations: nothing.
    assert 'BABEL_TRANSLATION_DIRECTORIES' not in other.config


def test_tools_offer_a_system_s_own_rolls(grim):
    app, client, _ids = grim
    page = client.get('/tools/').get_data(as_text=True)
    assert 'tools-system-rolls' in page and 'id="procedure-dawn"' in page and 'data-procedure-roll="reaction"' in page


def test_messages_name_the_system_s_stats(grim):
    app, client, _ids = grim
    error = client.post('/charedit/ann/kar/roll', data={'save': 'hp'}).json['error']
    assert error == 'Choose one of STR, SPD, GRT to roll a save.'
