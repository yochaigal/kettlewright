import json

import pytest
from sqlalchemy import event

from app.models import Character, Party, User, db


@pytest.fixture
def sheet(app_with_babel):
    with app_with_babel.app_context():
        db.session.add_all([User(id=1, username='owner'), User(id=2, username='other')])
        db.session.add(
            Character(
                id=1,
                owner=1,
                owner_username='owner',
                name='Hero',
                url_name='hero',
                background='Test',
                strength=10,
                strength_max=12,
                dexterity=8,
                dexterity_max=8,
                willpower=9,
                willpower_max=9,
                hp=3,
                hp_max=5,
                gold=11,
                items='[]',
                containers='[{"id": 0, "name": "Main", "slots": 10}]',
                notes='Original notes',
                traits='Quiet',
                image_url='adventurer.webp',
                custom_image=False,
            )
        )
        db.session.commit()
    client = app_with_babel.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = '1'
    return app_with_babel, client


def section_path(section):
    return '/charedit/owner/hero/section/' + section


@pytest.mark.parametrize(
    'section', ['name', 'traits', 'description', 'bonds', 'omens', 'scars', 'notes', 'background', 'party']
)
def test_open_and_cancel_sections(sheet, section):
    app, client = sheet
    response = client.get(section_path(section))
    assert response.status_code == 200
    assert b'character-inline-form no-space' in response.data
    response = client.get(section_path(section) + '?view=1')
    assert response.status_code == 200
    assert b'character-inline-form no-space' not in response.data
    with app.app_context():
        assert db.session.get(Character, 1).notes == 'Original notes'


def test_a_request_finds_its_character_once(sheet):
    app, client = sheet
    with app.app_context():
        engine = db.engine
    asked = []

    def note(connection, cursor, statement, *rest):
        asked.append(statement)

    event.listen(engine, 'before_cursor_execute', note)
    try:
        saved = client.post(section_path('name'), data={'name': 'Renamed'})
    finally:
        event.remove(engine, 'before_cursor_execute', note)
    assert 'Renamed' in saved.text
    assert len([statement for statement in asked if 'JOIN characters' in statement]) == 1
    # By its account's name and its own.
    assert client.get('/charedit/other/hero/stats').status_code == 404
    assert client.get('/charedit/owner/other/stats').status_code == 404


def test_save_only_selected_fields_and_keep_character_url(sheet):
    app, client = sheet
    response = client.post(section_path('name'), data={'name': 'Renamed', 'notes': 'Discard me', 'gold': '0'})
    assert response.status_code == 200
    assert b'Renamed' in response.data
    assert 'character-section-saved' in response.headers['HX-Trigger']
    client.post(section_path('notes'), data={'notes': '<b>Journal</b><script>bad()</script>'})
    with app.app_context():
        character = db.session.get(Character, 1)
        assert character.name == 'Renamed'
        assert character.url_name == 'hero'
        assert character.gold == 11
        assert '<b>Journal</b>' in character.notes
        assert '<script>' not in character.notes
        assert character.traits == 'Quiet'


@pytest.mark.parametrize('data', [{'name': ''}, {'name': 'x' * 33}])
def test_invalid_name_retains_editor_and_does_not_write(sheet, data):
    app, client = sheet
    response = client.post(section_path('name'), data=data)
    assert b'role="alert"' in response.data
    assert b'character-inline-form no-space' in response.data
    assert 'HX-Trigger' not in response.headers
    with app.app_context():
        assert db.session.get(Character, 1).name == 'Hero'


@pytest.mark.parametrize(
    'field,value', [('gold', 0), ('hp_max', 7), ('strength_max', 8), ('deprived', 1), ('panicked', 1), ('dead', 1)]
)
def test_individual_sheet_stat_save(sheet, field, value):
    app, client = sheet
    response = client.post('/charedit/owner/hero/stat', data={'stat': field, 'value': value})
    assert response.status_code == 204
    with app.app_context():
        character = db.session.get(Character, 1)
        assert getattr(character, field) == value
        assert character.notes == 'Original notes'
        if field == 'strength_max':
            assert character.strength == 8
        else:
            assert character.strength == 10
    if field in ('deprived', 'panicked', 'dead'):
        assert client.post('/charedit/owner/hero/stat', data={'stat': field, 'value': 0}).status_code == 204
        with app.app_context():
            assert not getattr(db.session.get(Character, 1), field)


@pytest.mark.parametrize(
    'field,value',
    [('hp', 6), ('gold', -1), ('gold', 10000), ('hp_max', 'bad'), ('strength_max', 100), ('dead', 2), ('owner', 2)],
)
def test_invalid_individual_stats_do_not_write(sheet, field, value):
    app, client = sheet
    response = client.post('/charedit/owner/hero/stat', data={'stat': field, 'value': value})
    assert response.status_code == 400
    with app.app_context():
        character = db.session.get(Character, 1)
        assert (character.hp, character.hp_max, character.gold, character.strength_max) == (3, 5, 11, 12)
        assert not character.dead


@pytest.mark.parametrize('field', ['hp_max', 'gold', 'dead'])
def test_sheet_resource_controls_require_owner_and_csrf(sheet, field):
    app, client = sheet
    with client.session_transaction() as session:
        session['_user_id'] = '2'
    assert client.post('/charedit/owner/hero/stat', data={'stat': field, 'value': 0}).status_code == 403
    with client.session_transaction() as session:
        session['_user_id'] = '1'
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post('/charedit/owner/hero/stat', data={'stat': field, 'value': 0}).status_code == 400


def test_party_join_invalid_code_and_leave(sheet):
    app, client = sheet
    with app.app_context():
        db.session.add(
            Party(id=1, owner=2, name='Party', party_url='party', join_code='JOIN', members='[]', subowners='[]')
        )
        db.session.commit()
    response = client.post(section_path('party'), data={'party_code': 'wrong'})
    assert b'Invalid party code' in response.data
    response = client.post(section_path('party'), data={'party_code': 'JOIN'})
    assert json.loads(response.headers['HX-Trigger'])['character-section-saved']['partyId'] == 1
    with app.app_context():
        assert db.session.get(Character, 1).party_id == 1
        assert json.loads(db.session.get(Party, 1).members) == [1]
    client.post(section_path('party'), data={'leave_party': '1'})
    with app.app_context():
        assert db.session.get(Character, 1).party_id is None
        assert json.loads(db.session.get(Party, 1).members) == []


def test_party_button_beside_the_dice_opens_a_dialog_to_join_go_or_leave(sheet):
    app, client = sheet
    with app.app_context():
        db.session.add(
            Party(id=1, owner=2, name='Ash Party', party_url='party', join_code='JOIN', members='[]', subowners='[]')
        )
        db.session.commit()
    page = client.get('/users/owner/characters/hero/').data
    assert b'title="Join a party"' in page and b'id="character-party-dialog"' in page and b'name="party_code"' in page
    wrong = client.post(section_path('party'), data={'party_code': 'wrong'}).data
    assert b'hx-swap-oob' not in wrong  # A wrong code leaves the button alone.
    joined = client.post(section_path('party'), data={'party_code': 'JOIN'}).data
    assert b'id="character-party-slot" class="character-party-slot" hx-swap-oob="true"' in joined
    assert b'title="Party: Ash Party"' in joined
    # In a party, the same button opens a dialog: go to the party, or leave it.
    page = client.get('/users/owner/characters/hero/').data
    dialog = page.split(b'id="character-party-dialog"')[1].split(b'</dialog>')[0]
    assert b'href="/users/other/parties/party/"' in dialog and b'Go to party' in dialog
    assert b'name="leave_party" value="1"' in dialog and b'Leave party' in dialog and b'name="party_code"' not in dialog
    left = client.post(section_path('party'), data={'leave_party': '1'}).data
    assert b'hx-swap-oob="true"' in left and b'title="Join a party"' in left
    with app.app_context():
        assert db.session.get(Character, 1).party_id is None
    with client.session_transaction() as session:
        session['_user_id'] = '2'
    assert b'character-party-slot' not in client.get('/users/owner/characters/hero/').data  # Owner only.


def test_owner_only_and_csrf(sheet):
    app, client = sheet
    with client.session_transaction() as session:
        session['_user_id'] = '2'
    assert client.get(section_path('notes')).status_code == 403
    assert client.post(section_path('notes'), data={'notes': 'No'}).status_code == 403
    with client.session_transaction() as session:
        session.clear()
    assert client.post(section_path('notes'), data={'notes': 'No'}).status_code == 302
    response = client.get('/users/owner/characters/hero/')
    assert response.status_code == 200
    assert b'/section/' not in response.data
    assert b'character-portrait-edit' not in response.data
    with client.session_transaction() as session:
        session['_user_id'] = '1'
    assert client.post(section_path('owner'), data={'owner': '2'}).status_code == 404
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post(section_path('notes'), data={'notes': 'No'}).status_code == 400


def test_sheet_has_inline_controls_without_global_edit_button(sheet):
    _, client = sheet
    response = client.get('/users/owner/characters/hero/')
    assert response.status_code == 200
    assert b'Click to switch edit/view mode' not in response.data
    assert b'save automatically' not in response.data
    assert section_path('stats').encode() not in response.data
    assert response.data.count(b'class="sheet-stat-form"') == 12
    assert client.get(section_path('stats')).status_code == 404
    for section in ('name', 'traits', 'notes', 'party', 'background'):
        assert section_path(section).encode() in response.data


def test_owner_rolls_saves_from_stat_headings(sheet):
    _, client = sheet
    for html in (
        client.get('/users/owner/characters/hero/').data,
        client.get('/charedit/owner/hero/stats').data,
        client.post('/charedit/rest/owner/hero').data,
    ):
        for field in (b'strength', b'dexterity', b'willpower'):
            assert b'data-save-roll="' + field + b'"' in html
        assert b'data-save-roll="hp"' not in html
    assert b'data-damage="{item} damage"' in client.get('/users/owner/characters/hero/').data


def test_owner_rolls_over_http_without_the_socket(sheet, monkeypatch):
    app, client = sheet
    monkeypatch.setattr('app.lib.character_rolls.secrets.randbelow', lambda sides: 6)  # Rolls a 7.
    page = client.get('/users/owner/characters/hero/').data
    assert b'id="character-roll"' in page and b'data-url="/charedit/owner/hero/roll"' in page
    rolled = client.post('/charedit/owner/hero/roll', data={'dice': 'd6+d8'})
    assert rolled.status_code == 200 and rolled.json == {'result': '7, 7 (d6+d8)', 'values': [7, 7], 'sides': [6, 8]}
    assert rolled.headers['Cache-Control'] == 'no-store'
    save = client.post('/charedit/owner/hero/roll', data={'dice': 'd6', 'save': 'dexterity'}).json
    assert save['result'] == '7 (d20) · DEX 8 · Success' and save['sides'] == [20]
    assert save['save'] == {'stat': 'dexterity', 'label': 'DEX', 'score': 8, 'success': True}
    monkeypatch.setattr('app.lib.character_rolls.secrets.randbelow', lambda sides: 8)  # A 9: higher than DEX 8.
    failed = client.post('/charedit/owner/hero/roll', data={'save': 'dexterity'}).json
    assert failed['result'] == '9 (d20) · DEX 8 · Failure' and failed['save']['success'] is False
    # A weapon's damage says what it was for, in the history too; the label is kept short and on one line.
    damage = client.post('/charedit/owner/hero/roll', data={'dice': 'd8', 'label': '  Long\nsword  '}).json
    assert damage['result'] == '9 (d8) · Long sword' and 'save' not in damage  # The patched die rolls 9 here.
    long = client.post('/charedit/owner/hero/roll', data={'dice': 'd8', 'label': 'x' * 200}).json['result']
    assert long == '9 (d8) · ' + 'x' * 60
    assert client.post('/charedit/owner/hero/roll', data={'dice': 'd20', 'save': 'hp'}).status_code == 400

    assert client.post('/charedit/owner/hero/roll', data={'dice': '9d9'}).status_code == 400
    with client.session_transaction() as session:
        session['_user_id'] = '2'
    assert client.post('/charedit/owner/hero/roll', data={'dice': 'd6'}).status_code == 403
    assert b'id="character-roll"' not in client.get('/users/owner/characters/hero/').data


def test_inline_portrait_cancel_and_save_stay_on_sheet(sheet):
    app, client = sheet
    path = '/charedit/inplace-portrait/owner/hero/'
    response = client.get(path + 'cancel?sheet_context=inline')
    assert 'HX-Redirect' not in response.headers
    assert b'character-portrait-edit' in response.data
    response = client.post(
        path + 'save', data={'sheet_context': 'inline', 'custom-url': '', 'selected-portrait': 'another.webp'}
    )
    assert 'HX-Redirect' not in response.headers
    assert b'another.webp' in response.data
    with app.app_context():
        assert db.session.get(Character, 1).image_url == 'another.webp'


@pytest.fixture
def warden_sheet(sheet):
    app, client = sheet
    with app.app_context():
        db.session.add(User(id=3, username='warden'))
        db.session.add(
            Party(id=1, owner=3, name='Party', party_url='party', join_code='JOIN', members='[1]', subowners='[]')
        )
        db.session.get(Character, 1).party_id = 1
        db.session.commit()
    with client.session_transaction() as session:
        session['_user_id'] = '3'
    return app, client


@pytest.mark.parametrize(
    'section,data',
    [
        ('name', {'name': 'Renamed'}),
        ('traits', {'traits': 'Brave'}),
        ('description', {'description': 'A wanderer'}),
        ('bonds', {'bonds': 'Find the lost child'}),
        ('omens', {'omens': 'A falling star'}),
        ('scars', {'scars': 'Marked'}),
        ('notes', {'notes': 'Journal'}),
        ('background', {'background_table1_answer': 'A secret'}),
    ],
)
def test_warden_edits_sheet_sections(warden_sheet, section, data):
    app, client = warden_sheet
    assert client.get(section_path(section)).status_code == 200
    response = client.post(section_path(section), data={**data, 'owner': '3', 'gold': '0'})
    assert response.status_code == 200
    assert 'character-section-saved' in response.headers['HX-Trigger']
    assert b'character-inline-trigger' in response.data
    with app.app_context():
        character = db.session.get(Character, 1)
        for field, value in data.items():
            assert getattr(character, field) == value
        assert character.owner == 1
        assert character.gold == 11
        assert character.url_name == 'hero'


@pytest.mark.parametrize(
    'field,value',
    [
        ('hp', 4),
        ('hp_max', 8),
        ('strength', 7),
        ('strength_max', 15),
        ('dexterity', 6),
        ('dexterity_max', 12),
        ('willpower', 5),
        ('willpower_max', 11),
        ('gold', 25),
        ('deprived', 1),
        ('panicked', 1),
        ('dead', 1),
    ],
)
def test_warden_edits_all_sheet_stats_and_conditions(warden_sheet, field, value):
    app, client = warden_sheet
    assert client.post('/charedit/owner/hero/stat', data={'stat': field, 'value': value}).status_code == 204
    with app.app_context():
        assert getattr(db.session.get(Character, 1), field) == value
    if field == 'dead':
        assert b'class="character-dead-badge"' in client.get('/users/owner/characters/hero/').data
        assert b'class="character-dead-badge"' in client.get('/party/1/members').data
        assert client.post('/charedit/owner/hero/stat', data={'stat': 'dead', 'value': 0}).status_code == 204


def test_warden_sheet_controls_and_portrait_survive_fragment_refreshes(warden_sheet):
    app, client = warden_sheet
    html = client.get('/users/owner/characters/hero/').data
    assert html.count(b'class="sheet-stat-form"') == 12
    assert b'character-portrait-edit' in html
    assert b'inline-edit-hint' in html
    for section in ('name', 'traits', 'notes', 'background'):
        assert section_path(section).encode() in html
    for owner_action in (b'character-dice-button', b'delete-character-button', b'/section/party', b'data-save-roll'):
        assert owner_action not in html
    for fragment in ('/charedit/owner/hero/stats', '/charedit/rest/owner/hero'):
        assert b'data-save-roll' not in client.get(fragment).data  # Only the owner rolls for the character.
    assert client.get('/charedit/inplace-portrait/owner/hero').status_code == 200
    assert (
        b'character-portrait-edit'
        in client.get('/charedit/inplace-portrait/owner/hero/cancel?sheet_context=inline').data
    )
    response = client.post(
        '/charedit/inplace-portrait/owner/hero/save',
        data={'sheet_context': 'inline', 'custom-url': '', 'selected-portrait': 'another.webp'},
    )
    assert response.status_code == 200
    assert b'character-portrait-edit' in response.data
    assert client.post('/charedit/rest/owner/hero').data.count(b'class="sheet-stat-form"') == 12
    assert client.get('/charedit/owner/hero/stats').data.count(b'class="sheet-stat-form"') == 12
    with app.app_context():
        assert db.session.get(Character, 1).image_url == 'another.webp'
        assert db.session.get(Character, 1).hp == 5


@pytest.mark.parametrize('change', ['members', 'party_id', 'party_owner', 'delete_party', 'other_user'])
def test_warden_edit_permission_uses_current_membership(warden_sheet, change):
    app, client = warden_sheet
    with app.app_context():
        if change == 'members':
            db.session.get(Party, 1).members = '[]'
        elif change == 'party_id':
            db.session.get(Character, 1).party_id = None
        elif change == 'party_owner':
            db.session.get(Party, 1).owner = 2
        elif change == 'delete_party':
            db.session.delete(db.session.get(Party, 1))
        db.session.commit()
    if change == 'other_user':
        with client.session_transaction() as session:
            session['_user_id'] = '2'
    assert client.get(section_path('traits')).status_code == 403
    assert client.post(section_path('traits'), data={'traits': 'No'}).status_code == 403
    assert client.post('/charedit/owner/hero/stat', data={'stat': 'dead', 'value': 1}).status_code == 403
    assert client.post('/charedit/rest/owner/hero').status_code == 403
    assert client.get('/charedit/inplace-portrait/owner/hero').status_code == 403
    assert client.post('/charedit/inplace-portrait/owner/hero/save', data={}).status_code == 403
    html = client.get('/users/owner/characters/hero/').data
    assert b'character-inline-trigger' not in html
    assert b'character-portrait-edit' not in html
    assert b'class="sheet-stat-form"' not in html
    # The character's owner retains editing even after the Warden loses access.
    with client.session_transaction() as session:
        session['_user_id'] = '1'
    assert client.post(section_path('traits'), data={'traits': 'Owner edit'}).status_code == 200


def test_warden_sheet_mutations_require_csrf(warden_sheet):
    app, client = warden_sheet
    app.config['WTF_CSRF_ENABLED'] = True
    for path, data in [
        (section_path('traits'), {'traits': 'No'}),
        ('/charedit/owner/hero/stat', {'stat': 'dead', 'value': 1}),
        ('/charedit/inplace-portrait/owner/hero/save', {'selected-portrait': 'another.webp'}),
    ]:
        assert client.post(path, data=data).status_code == 400


def test_warden_cannot_change_character_party_or_delete_it(warden_sheet):
    app, client = warden_sheet
    assert client.get(section_path('party')).status_code == 403
    assert client.post(section_path('party'), data={'leave_party': '1'}).status_code == 403
    assert client.post('/delete-character/1/').status_code == 302
    with app.app_context():
        assert db.session.get(Character, 1) is not None


def test_the_full_edit_page_saves_without_a_join_code_and_keeps_the_party(sheet):
    """The edit page no longer has the join code field (the party has its own section). Saving it raised a
    500 ('NoneType' has no strip); it now saves the stats and leaves the party as it was."""
    app, client = sheet
    with app.app_context():
        db.session.add(
            Party(
                id=1,
                owner=2,
                owner_username='other',
                name='Crew',
                party_url='crew',
                join_code='crew-code',
                members='[1]',
                items='[]',
                containers='[]',
            )
        )
        character = db.session.get(Character, 1)
        # In the party without a stored join code (the Warden added it): the page sends none, the form has None.
        character.party_id, character.party_code = 1, None
        db.session.commit()
    form = {
        'strength': '7',
        'strength_max': '12',
        'dexterity': '8',
        'dexterity_max': '8',
        'willpower': '9',
        'willpower_max': '15',
        'hp': '3',
        'hp_max': '5',
        'gold': '11',
        'name': 'Hero',
        'description': '',
        'traits': 'Quiet',
        'bonds': '',
        'omens': '',
        'scars': '',
        'notes': 'Original notes',
        'old_items': '[]',
        'old_containers': '[{"id": 0, "name": "Main", "slots": 10}]',
    }
    response = client.post('/charedit/owner/hero/save', data=form)
    assert response.status_code == 200, response.get_data(as_text=True)[:200]
    with app.app_context():
        character = db.session.get(Character, 1)
        assert (character.strength, character.willpower_max) == (7, 15)
        assert character.party_id == 1 and character.party_code is None


@pytest.mark.parametrize('route', ['section', 'save'])
def test_joining_another_party_leaves_the_first_one(sheet, route):
    """One party at a time (#610): a character that joins a second party is no longer a member of the first.
    The full edit page's save took the new party's code without leaving the old party, so the first party
    still listed the character."""
    app, client = sheet
    with app.app_context():
        db.session.add_all(
            [
                Party(
                    id=1, owner=2, name='First', party_url='first', join_code='FIRST', members='[1]', subowners='[1]'
                ),
                Party(
                    id=2, owner=2, name='Second', party_url='second', join_code='SECOND', members='[]', subowners='[]'
                ),
            ]
        )
        character = db.session.get(Character, 1)
        character.party_id, character.party_code = 1, 'FIRST'
        db.session.commit()
    if route == 'section':
        response = client.post(section_path('party'), data={'party_code': 'SECOND'})
    else:
        response = client.post('/charedit/owner/hero/save', data={'name': 'Hero', 'party_code': 'SECOND'})
    assert response.status_code == 200
    with app.app_context():
        assert db.session.get(Character, 1).party_id == 2
        assert json.loads(db.session.get(Party, 1).members) == []
        assert json.loads(db.session.get(Party, 1).subowners) == []
        assert json.loads(db.session.get(Party, 2).members) == [1]
