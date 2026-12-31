"""#553: the player picks the scar the damage gave, in the Scars card's dialog; it waits until the player applies its
effect (when the scar says so: after a rest...), then its rolls change the stats and the sheet says what was done."""

import json
import random

import pytest

from app.lib.scars import apply_scar, scar_effects, scar_summary, scar_table, take_scar
from app.models import Character, Party, PartyRoll, User, db
from tests.unit.test_character_inline_edit import sheet  # noqa: F401  (the fixture: user 1's Hero, logged in)


class Dice(random.Random):
    """Rolls these values, in order, whatever the die."""

    def __init__(self, *values):
        super().__init__(0)
        self.values = list(values)

    def randint(self, a, b):
        value = self.values.pop(0)
        assert a <= value <= b, (value, a, b)
        return value


def hero(app):
    return db.session.get(Character, 1)


def resolve(character, name, rng):
    """Take the scar, then apply its effect."""
    take_scar(character, name)
    return apply_scar(character, scar_effects(character)[-1]['id'], rng)


def test_every_scar_has_an_effect_the_app_can_resolve(sheet):
    app, _ = sheet
    with app.test_request_context():
        table = scar_table()
        assert len(table) == 12 and all(scar.get('effect', {}).get('roll') for scar in table.values())
        for name in table:  # Each resolves with any dice: no scar is left without a result.
            character = hero(app)
            summary = resolve(character, name, random.Random(553))
            assert summary and scar_summary(scar_effects(character)[-1]) == summary
            db.session.rollback()


@pytest.mark.parametrize(
    'scar,dice,stat,expected,words',
    [
        # Lasting Scar: the area, then 1d6 for max HP (5): a 6 is higher, so it is the new max.
        ('1 HP - Lasting Scar', (2, 6), 'hp_max', 6, ['Area: Hands', 'Rolled d6: 6', 'max HP is now 6']),
        # Not higher than max HP: nothing changes.
        ('2 HP - Rattling Blow', (4,), 'hp_max', 5, ['Not higher than your max HP (5): nothing changes']),
        # Walloped adds the roll.
        ('3 HP - Walloped', (3,), 'hp_max', 8, ['Max HP: 5 + 3 = 8']),
        # Reorienting Head Wound: the attribute from the sub-table (5: WIL 9), then 3d6 = 14.
        (
            '6 HP - Reorienting Head Wound',
            (5, 4, 5, 5),
            'willpower_max',
            14,
            ['Attribute: WIL', 'Rolled 3d6: 4 + 5 + 5 = 14'],
        ),
        # Hamstrung: 3d6 for max DEX (8).
        ('7 HP - Hamstrung', (6, 5, 4), 'dexterity_max', 15, ['max DEX is now 15']),
        # Deafened: a passed WIL save (7 under 9), then +1d4.
        (
            '8 HP - Deafened',
            (7, 2),
            'willpower_max',
            11,
            ['WIL save: rolled 7 against 9, passed', 'Max WIL: 9 + 2 = 11'],
        ),
        # Sundered: a failed WIL save (15 over 9) stops there.
        ('10 HP - Sundered', (15,), 'willpower_max', 9, ['WIL save: rolled 15 against 9, failed', 'Nothing changes']),
        # Mortal Wound: the roll is the new max HP, even lower.
        ('11 HP - Mortal Wound', (1, 2), 'hp_max', 3, ['Max HP is now 3 (was 5)']),
        # Doomed: a failed STR save is death by the rules; nothing else changes.
        ('12 HP - Doomed', (20,), 'hp_max', 5, ['STR save: rolled 20 against 10, failed', 'you die horribly']),
    ],
)
def test_each_rule_rolls_changes_and_says_what_it_did(sheet, scar, dice, stat, expected, words):
    app, _ = sheet
    with app.test_request_context():
        character = hero(app)
        summary = resolve(character, scar, Dice(*dice))
        assert character.get_stat(stat) == expected
        text = ' '.join(summary)
        for word in words:
            assert word in text, (word, text)


def test_hp_stays_within_its_max_and_an_attribute_gains_what_its_max_gained(sheet):
    app, _ = sheet
    with app.test_request_context():
        character = hero(app)  # HP 3/5, DEX 8/8.
        resolve(character, '11 HP - Mortal Wound', Dice(1, 1))
        assert (character.hp, character.hp_max) == (2, 2)
        character.dexterity = 6  # Hurt: 6/8.
        resolve(character, '7 HP - Hamstrung', Dice(5, 5, 5))
        assert (character.dexterity, character.dexterity_max) == (13, 15)


def test_a_scar_taken_from_the_dialog_waits_for_the_player_to_apply_it(sheet, monkeypatch):
    app, client = sheet
    with app.app_context():
        db.session.add(Party(id=1, name='Table', owner=2, owner_username='other', party_url='table', members='[1]'))
        character = db.session.get(Character, 1)
        character.party_id, character.scars = 1, 'An old burn.'
        db.session.commit()
    page = client.get('/charedit/owner/hero/section/scars?view=1').get_data(as_text=True)
    # The card: Add scar opens a dialog with the table; no picker in the text editor any more.
    assert 'id="scar-picker"' in page and page.count('class="scar-choice"') == 12 and 'scars/take' in page
    editor = client.get('/charedit/owner/hero/section/scars').get_data(as_text=True)
    assert 'scars-select' not in editor and 'Add scar' not in editor
    # Taking it rolls nothing: its text joins the Scars text and it waits, with Apply effect.
    taken = client.post('/charedit/owner/hero/scars/take', data={'scar': '7 HP - Hamstrung'})
    trigger = json.loads(taken.headers['HX-Trigger'])
    assert trigger['scar-notice']['lines'] == ['Added to your scars. Apply its effect when the scar says so.']
    card = taken.get_data(as_text=True)
    assert 'Not applied yet' in card and 'Apply effect' in card and 'class="scar-delete"' in card
    with app.app_context():
        character = db.session.get(Character, 1)
        assert character.scars.startswith('An old burn.\n\n7 HP - Hamstrung: You can barely move')
        assert character.dexterity_max == 8 and PartyRoll.query.count() == 0
        effect = scar_effects(character)[0]
        assert effect['scar'] == '7 HP - Hamstrung' and effect['applied'] is None
    # Later, Apply effect rolls and changes the stat; the sheet and the party's history say what was done.
    from app import socketio

    news = []
    monkeypatch.setattr(socketio, 'emit', lambda event, data, **kw: news.append(event))
    applied = client.post(f"/charedit/owner/hero/scars/{effect['id']}/apply")
    assert 'roll_history_changed' in news  # Whoever has the history open sees it there.
    trigger = json.loads(applied.headers['HX-Trigger'])
    lines = trigger['scar-notice']['lines']
    assert (
        trigger['refresh-stats']
        and trigger['scar-notice']['title'] == '7 HP - Hamstrung'
        and lines[0].startswith('Rolled 3d6:')
    )
    assert lines[0] in applied.get_data(as_text=True) and 'Not applied yet' not in applied.get_data(as_text=True)
    with app.app_context():
        character = db.session.get(Character, 1)
        assert scar_summary(scar_effects(character)[0]) == lines
        assert PartyRoll.query.one().result.startswith('7 HP - Hamstrung: Rolled 3d6')
    assert client.post(f"/charedit/owner/hero/scars/{effect['id']}/apply").status_code == 404  # Once.


def test_a_scar_s_immediate_condition_is_set_when_taken(sheet):
    app, client = sheet
    taken = client.post('/charedit/owner/hero/scars/take', data={'scar': '3 HP - Walloped'})
    assert 'You are now Deprived.' in json.loads(taken.headers['HX-Trigger'])['scar-notice']['lines']
    with app.app_context():
        character = db.session.get(Character, 1)
        assert character.deprived and character.hp_max == 5  # Deprived now; the d6 waits for the rest.


def test_a_scar_picked_by_mistake_can_be_deleted_with_its_text(sheet):
    """Pending or applied: the scar leaves the card and its text leaves the Scars text; the stats stay."""
    app, client = sheet
    with app.app_context():
        db.session.get(Character, 1).scars = 'An old burn.'
        db.session.commit()
    for scar in ('5 HP - Diseased', '3 HP - Walloped', '7 HP - Hamstrung'):
        client.post('/charedit/owner/hero/scars/take', data={'scar': scar})
    with app.app_context():
        ids = {e['scar']: e['id'] for e in scar_effects(db.session.get(Character, 1))}
    client.post(f"/charedit/owner/hero/scars/{ids['3 HP - Walloped']}/apply")
    with app.app_context():
        max_hp = db.session.get(Character, 1).hp_max
    card = client.get('/charedit/owner/hero/section/scars?view=1').get_data(as_text=True)
    assert card.count('class="scar-delete"') == 3 and 'Not needed' not in card
    # The applied one, in the middle of the text.
    deleted = client.post(f"/charedit/owner/hero/scars/{ids['3 HP - Walloped']}/delete")
    assert json.loads(deleted.headers['HX-Trigger'])['scar-notice']['lines'] == [
        'Deleted. Your stats stay as they are.',
        'Its text was removed from your Scars.',
    ]
    with app.app_context():
        character = db.session.get(Character, 1)
        assert [e['scar'] for e in scar_effects(character)] == ['5 HP - Diseased', '7 HP - Hamstrung']
        assert character.hp_max == max_hp and character.deprived  # What it did stays.
        assert 'Walloped' not in character.scars
        assert character.scars.startswith('An old burn.\n\n5 HP - Diseased: ') and '\n\n\n' not in character.scars
        assert '\n\n7 HP - Hamstrung: ' in character.scars
        # The player edits a scar's text: deleting it leaves the edited text alone.
        character.scars = character.scars.replace('You can barely move', 'Ada limps')
        db.session.commit()
    deleted = client.post(f"/charedit/owner/hero/scars/{ids['7 HP - Hamstrung']}/delete")
    assert (
        json.loads(deleted.headers['HX-Trigger'])['scar-notice']['lines'][1]
        == 'Its text was edited, so it stays in your Scars.'
    )
    client.post(f"/charedit/owner/hero/scars/{ids['5 HP - Diseased']}/delete")  # Pending.
    with app.app_context():
        character = db.session.get(Character, 1)
        assert scar_effects(character) == [] and 'Diseased' not in character.scars and 'Ada limps' in character.scars
        assert character.scars.startswith('An old burn.\n\n7 HP - Hamstrung: Ada limps')
    assert client.post(f"/charedit/owner/hero/scars/{ids['5 HP - Diseased']}/delete").status_code == 404


def test_deleting_a_scar_taken_before_its_text_was_kept(sheet):
    """Scars picked before this change have no kept text: their text is found as it was written."""
    app, client = sheet
    with app.app_context():
        character = db.session.get(Character, 1)
        description = scar_table()['9 HP - Re-brained']['description']
        character.scars = f'9 HP - Re-brained: {description}\r\n\r\nA note.'  # As the textarea sends it.
        character.scar_effects = json.dumps([{'id': 'old', 'scar': '9 HP - Re-brained', 'applied': None}])
        db.session.commit()
    assert client.post('/charedit/owner/hero/scars/old/delete').status_code == 200
    with app.app_context():
        assert db.session.get(Character, 1).scars == 'A note.'


def test_only_a_table_scar_and_only_by_who_edits_the_sheet(sheet):
    app, client = sheet
    assert client.post('/charedit/owner/hero/scars/take', data={'scar': 'A paper cut'}).status_code == 400
    with client.session_transaction() as session:
        session['_user_id'] = '2'  # Not the owner, not their Warden.
    assert client.post('/charedit/owner/hero/scars/take', data={'scar': '5 HP - Diseased'}).status_code == 403
    assert client.post('/charedit/owner/hero/scars/abc/apply').status_code == 403
    assert client.post('/charedit/owner/hero/scars/abc/delete').status_code == 403
    page = client.get('/users/owner/characters/hero/').get_data(as_text=True)
    assert 'id="scar-picker"' not in page
    with app.app_context():
        assert scar_effects(db.session.get(Character, 1)) == []


def test_the_migration_adds_scar_effects():
    from pathlib import Path

    migration = Path('migrations/versions/553a01_scar_effects.py').read_text()
    assert "down_revision = '487a03'" in migration and "server_default='[]'" in migration and 'drop_column' in migration


def test_the_steps_are_kept_as_data_and_read_in_each_reader_s_language(sheet):
    """Applied in English, read in Spanish: the card shows the steps in the reader's language."""
    from flask_babel import force_locale

    app, _ = sheet
    with app.test_request_context():
        character = hero(app)
        english = resolve(character, '1 HP - Lasting Scar', Dice(4, 6))
        assert english[0] == 'Area: Chest (rolled 4 on d6).'
        steps = scar_effects(character)[0]['applied']['steps']
        assert steps[0] == {'step': 'table', 'label': 'Area', 'entry': 'Chest', 'is_stat': False, 'roll': 4, 'die': 6}
        with force_locale('es'):
            spanish = scar_summary(scar_effects(character)[0])
        assert spanish[0] == 'Zona: Pecho (sacaste 4 en d6).'  # A body's chest, not a treasure chest.
        assert spanish[-1] == 'Supera tu PG máximo (5): tu PG máximo ahora es 6.'  # PG: Spanish HP.
