"""#553: the player picks the scar the damage gave, in the Scars card's dialog; its effect is rolled and applied at once
and the sheet says what was done, like a save roll."""
import json
import random

import pytest

from app.lib.scars import scar_effects, scar_summary, scar_table, take_scar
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


def test_every_scar_has_an_effect_the_app_can_resolve(sheet):
    app, _ = sheet
    with app.test_request_context():
        table = scar_table()
        assert len(table) == 12 and all(scar.get('effect', {}).get('roll') for scar in table.values())
        for name in table:  # Each resolves with any dice: no scar is left without a result.
            character = hero(app)
            summary = take_scar(character, name, random.Random(553))
            assert summary and scar_summary(scar_effects(character)[-1]) == summary
            db.session.rollback()


@pytest.mark.parametrize('scar,dice,stat,expected,words', [
    # Lasting Scar: the area, then 1d6 for max HP (5): a 6 is higher, so it is the new max.
    ('1 HP - Lasting Scar', (2, 6), 'hp_max', 6, ['Area: Hands', 'Rolled d6: 6', 'max HP is now 6']),
    # Not higher than max HP: nothing changes.
    ('2 HP - Rattling Blow', (4,), 'hp_max', 5, ['Not higher than your max HP (5): nothing changes']),
    # Walloped adds the roll.
    ('3 HP - Walloped', (3,), 'hp_max', 8, ['Max HP: 5 + 3 = 8']),
    # Reorienting Head Wound: the attribute from the sub-table (5: WIL 9), then 3d6 = 14.
    ('6 HP - Reorienting Head Wound', (5, 4, 5, 5), 'willpower_max', 14, ['Attribute: WIL', 'Rolled 3d6: 4 + 5 + 5 = 14']),
    # Hamstrung: 3d6 for max DEX (8).
    ('7 HP - Hamstrung', (6, 5, 4), 'dexterity_max', 15, ['max DEX is now 15']),
    # Deafened: a passed WIL save (7 under 9), then +1d4.
    ('8 HP - Deafened', (7, 2), 'willpower_max', 11, ['WIL save: rolled 7 against 9, passed', 'Max WIL: 9 + 2 = 11']),
    # Sundered: a failed WIL save (15 over 9) stops there.
    ('10 HP - Sundered', (15,), 'willpower_max', 9, ['WIL save: rolled 15 against 9, failed', 'Nothing changes']),
    # Mortal Wound: the roll is the new max HP, even lower.
    ('11 HP - Mortal Wound', (1, 2), 'hp_max', 3, ['Max HP is now 3 (was 5)']),
    # Doomed: a failed STR save is death by the rules; nothing else changes.
    ('12 HP - Doomed', (20,), 'hp_max', 5, ['STR save: rolled 20 against 10, failed', 'you die horribly']),
])
def test_each_rule_rolls_changes_and_says_what_it_did(sheet, scar, dice, stat, expected, words):
    app, _ = sheet
    with app.test_request_context():
        character = hero(app)
        summary = take_scar(character, scar, Dice(*dice))
        assert character.get_stat(stat) == expected
        text = ' '.join(summary)
        for word in words:
            assert word in text, (word, text)


def test_hp_stays_within_its_max_and_an_attribute_gains_what_its_max_gained(sheet):
    app, _ = sheet
    with app.test_request_context():
        character = hero(app)  # HP 3/5, DEX 8/8.
        take_scar(character, '11 HP - Mortal Wound', Dice(1, 1))
        assert (character.hp, character.hp_max) == (2, 2)
        character.dexterity = 6  # Hurt: 6/8.
        take_scar(character, '7 HP - Hamstrung', Dice(5, 5, 5))
        assert (character.dexterity, character.dexterity_max) == (13, 15)


def test_taking_a_scar_from_the_dialog_applies_it_at_once(sheet):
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
    taken = client.post('/charedit/owner/hero/scars/take', data={'scar': '7 HP - Hamstrung'})
    assert taken.status_code == 200
    trigger = json.loads(taken.headers['HX-Trigger'])
    lines = trigger['scar-applied']['lines']
    assert trigger['refresh-stats'] and trigger['scar-applied']['title'] == '7 HP - Hamstrung' and lines[0].startswith('Rolled 3d6:')
    card = taken.get_data(as_text=True)
    assert 'Hamstrung' in card and lines[0] in card  # The card lists it with what it did.
    with app.app_context():
        character = db.session.get(Character, 1)
        # Its text joins the Scars text, after what was there.
        assert character.scars.startswith('An old burn.\n\n7 HP - Hamstrung: You can barely move')
        effect = scar_effects(character)[0]
        assert effect['scar'] == '7 HP - Hamstrung' and scar_summary(effect) == lines
        assert character.dexterity_max >= 8
        roll = PartyRoll.query.one()
        assert roll.character_name == 'Hero' and roll.result.startswith('7 HP - Hamstrung: Rolled 3d6')
    # Each scar taken is its own: a second one adds to the list, newest first.
    client.post('/charedit/owner/hero/scars/take', data={'scar': '3 HP - Walloped'})
    card = client.get('/charedit/owner/hero/section/scars?view=1').get_data(as_text=True)
    assert card.index('3 HP - Walloped') < card.index('7 HP - Hamstrung', card.index('scar-effects'))


def test_only_a_table_scar_and_only_by_who_edits_the_sheet(sheet):
    app, client = sheet
    assert client.post('/charedit/owner/hero/scars/take', data={'scar': 'A paper cut'}).status_code == 400
    with client.session_transaction() as session:
        session['_user_id'] = '2'  # Not the owner, not their Warden.
    assert client.post('/charedit/owner/hero/scars/take', data={'scar': '5 HP - Diseased'}).status_code == 403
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
        english = take_scar(character, '1 HP - Lasting Scar', Dice(4, 6))
        assert english[0] == 'Area: Chest (rolled 4 on d6).'
        steps = scar_effects(character)[0]['applied']['steps']
        assert steps[0] == {'step': 'table', 'label': 'Area', 'entry': 'Chest', 'is_stat': False, 'roll': 4, 'die': 6}
        with force_locale('es'):
            spanish = scar_summary(scar_effects(character)[0])
        assert spanish[0] == 'Zona: Pecho (sacaste 4 en d6).'  # A body's chest, not a treasure chest.
        assert spanish[-1] == 'Supera tu PG máximo (5): tu PG máximo ahora es 6.'  # PG: Spanish HP.
