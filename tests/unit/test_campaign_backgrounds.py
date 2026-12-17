"""Party backgrounds: a campaign's modules bring backgrounds (Markdown) for its parties' characters;
each party says whether the official ones are offered too."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from markupsafe import escape

from app.lib.campaign_backgrounds import (
    BackgroundError,
    BACKGROUND_TEMPLATE,
    background_markdown,
    party_backgrounds,
    official_backgrounds,
    parse_background_text,
    validate_background,
)
from app.lib.campaign_import import preview_archive, import_preview
from app.models import db, Campaign, Character, ContentEntry, Module, Party, User

TIDEWATCHER = {
    'background_description': 'You keep the lighthouse of a drowned town.',
    'names': ['Mara', 'Oskel'],
    'starting_gear': [{'name': 'Storm Lantern', 'tags': []}, {'name': 'Gaff', 'tags': ['d6']}],
    'table1': {
        'question': 'What did the sea take?',
        'options': [
            {'description': 'Your sister. Take her Locket.', 'items': [{'name': 'Locket', 'tags': ['petty']}]},
            {'description': 'Your name.', 'bonus_gold': 5},
        ],
    },
    'table2': {
        'question': 'Who still writes to you?',
        'options': [{'description': 'A smuggler.', 'pets': ['Raven Familiar']}],
    },
    'image': 'not-ours.webp',  # Unknown keys are dropped.
}


def validate_backgrounds(data):
    """{name: background}, each cleaned like a saved background."""
    return dict(validate_background(name, background) for name, background in data.items())


def module_zip(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return stream.getvalue()


@pytest.fixture
def warden(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=1, username='warden'), User(id=2, username='player')])
        db.session.add(Campaign(id=1, owner_id=1, name='Drowned Coast'))
        db.session.add(Module(id=1, campaign_id=1, title='Coast Kit'))
        db.session.add(
            Party(
                id=1,
                owner=1,
                owner_username='warden',
                name='Lamplighters',
                party_url='lamplighters',
                campaign_id=1,
                join_code='coast-code',
                members='[]',
                items='[]',
                containers='[{"name":"Main","slots":10,"id":0}]',
            )
        )
        db.session.commit()
    client = app.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = '1'
        session['_fresh'] = True
    return app, client


def login(client, user_id):
    with client.session_transaction() as session:
        session['_user_id'] = str(user_id)
        session['_fresh'] = True


def test_validation_keeps_only_what_creation_reads():
    clean = validate_backgrounds({'Tidewatcher': TIDEWATCHER})['Tidewatcher']
    assert 'image' not in clean and clean['names'] == ['Mara', 'Oskel']
    assert clean['table1']['options'][1] == {'description': 'Your name.', 'bonus_gold': 5}
    # The official file validates too: modules use the same format.
    assert set(validate_backgrounds(official_backgrounds())) == set(official_backgrounds())


@pytest.mark.parametrize(
    'broken, message',
    [
        ({'Custom': TIDEWATCHER}, 'reserved'),
        ({'Nameless': dict(TIDEWATCHER, names=[])}, 'at least one character name'),
        ({'Tableless': {k: v for k, v in TIDEWATCHER.items() if k != 'table2'}}, 'table2 is missing'),
        ({'Bad gear': dict(TIDEWATCHER, starting_gear=[{'tags': []}])}, 'expected text'),
        (
            {
                'Bad gold': dict(
                    TIDEWATCHER, table1={'question': 'Q', 'options': [{'description': 'x', 'bonus_gold': -1}]}
                )
            },
            'whole number',
        ),
        ({'Not an object': []}, 'expected an object'),
    ],
)
def test_invalid_backgrounds_are_rejected(broken, message):
    with pytest.raises(BackgroundError, match=message):
        validate_backgrounds(broken)


TIDEWATCHER_MD = """---
layout: default
title: Tidewatcher
type: Background
---
You keep the lighthouse of a drowned town.

## Names
Mara, Oskel

## Starting gear
- Storm Lantern
- Gaff [d6]

## What did the sea take?
- Your sister. Take her Locket.
  - Locket [petty]
- Your name.
  - 5 gold

## Who still writes to you?
- A smuggler.
  - pet: Raven Familiar
"""


def test_markdown_is_the_only_background_format_and_round_trips():
    expected = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
    assert parse_background_text(TIDEWATCHER_MD) == expected
    assert parse_background_text(background_markdown('Tidewatcher', expected['Tidewatcher'])) == expected
    with pytest.raises(BackgroundError, match='Markdown'):  # JSON is not a format people write any more.
        parse_background_text(json.dumps({'Tidewatcher': TIDEWATCHER}))
    assert list(parse_background_text(BACKGROUND_TEMPLATE)) == ['Tidewatcher']  # "New background" starts valid.
    # Markdown says everything a background holds: every official one round-trips.
    for name, background in validate_backgrounds(official_backgrounds()).items():
        assert parse_background_text(background_markdown(name, background)) == {name: background}
    # The example that "New background" starts from (and the example module's) shows every part of the format.
    example = parse_background_text(BACKGROUND_TEMPLATE)['Tidewatcher']
    lantern, gaff, coat, chart = example['starting_gear'][1:]
    assert lantern == {
        'name': 'Storm Lantern',
        'tags': ['charges'],
        'charges': 3,
        'max_charges': 3,
        'description': 'Burns a whole night on one charge. Recharge: a flask of whale oil.',
    }
    assert (gaff['tags'], coat, chart['tags']) == (
        ['d6', 'bulky'],
        {'name': 'Oilskin Coat', 'tags': ['1 Armor']},
        ['petty'],
    )
    assert example['starting_containers'] == [{'name': 'Lighthouse Chest', 'slots': 6}]
    vest = example['table1']['options'][2]['items'][0]
    assert (vest['tags'], vest['armor_active']) == (['1 Armor', 'bonus defense'], False)
    assert example['table1']['options'][3]['gear_table'] == 20
    carter = example['table2']['options'][2]
    assert carter['pets'] == ['Donkey']
    assert carter['containers'] == [
        {'name': 'Donkey', 'slots': 4},
        {'name': 'Cart', 'slots': 6, 'carried_by': 'Donkey', 'load': 2},
    ]
    shield = parse_background_text(
        BACKGROUND_TEMPLATE.replace('- Oilskin Coat [1 Armor]', '- Shield [armor active, 1 Armor]')
    )
    assert shield['Tidewatcher']['starting_gear'][3] == {'name': 'Shield', 'tags': ['1 Armor'], 'armor_active': True}


def test_the_example_module_background_is_the_new_background_example():
    """One example, two places: the example module's Tidewatcher is what "New background" starts from."""
    path = Path(__file__).resolve().parents[2] / 'app/static/examples/module/backgrounds/tidewatcher.md'
    assert path.read_text(encoding='utf-8') == BACKGROUND_TEMPLATE


@pytest.mark.parametrize(
    'text, message',
    [
        (TIDEWATCHER_MD.replace('## Who still writes to you?', 'Who still writes?'), 'exactly two tables'),
        (TIDEWATCHER_MD.replace('type: Background', 'type: Note'), 'type: Background'),
        (TIDEWATCHER_MD.replace('Mara, Oskel', ''), 'at least one character name'),
    ],
)
def test_markdown_background_errors_say_what_to_fix(text, message):
    with pytest.raises(BackgroundError, match=message):
        parse_background_text(text)


def test_a_background_pet_can_be_any_creature(app_with_babel):
    """A pet the catalog doesn't have (a Beast Hound) is a custom pet with its name (#579)."""
    from types import SimpleNamespace
    from app.lib.companions import starting_pets

    hound = parse_background_text(TIDEWATCHER_MD.replace('pet: Raven Familiar', 'pet: Beast Hound'))
    option = hound['Tidewatcher']['table2']['options'][0]
    assert option['pets'] == ['Beast Hound']
    assert parse_background_text(background_markdown('Tidewatcher', hound['Tidewatcher'])) == hound
    with app_with_babel.test_request_context('/'):
        (pet,) = starting_pets(SimpleNamespace(), [option])
        assert (pet.name, pet.role, pet.hp, pet.strength, pet.notes) == ('Beast Hound', 'Beast Hound', None, None, '')


def test_party_offers_official_and_module_backgrounds_or_only_module_ones(warden):
    app, _ = warden
    with app.app_context():
        party = db.session.get(Party, 1)
        assert party_backgrounds(party) == official_backgrounds()
        db.session.get(Module, 1).backgrounds = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
        assert 'Tidewatcher' in party_backgrounds(party) and 'Aurifex' in party_backgrounds(party)
        party.official_backgrounds = False
        assert list(party_backgrounds(party)) == ['Tidewatcher']
        db.session.get(Module, 1).backgrounds = None  # Never empty: the official ones come back.
        assert party_backgrounds(party) == official_backgrounds()


def test_the_format_guide_shows_every_part_with_the_example_module(warden):
    """One page says how to write every part of a module, with the example module's files; each editor links to its
    part of it, and the lobby, the module page and the import page link to it."""
    app, client = warden
    guide = client.get('/materials/format')
    assert guide.status_code == 200
    page = guide.get_data(as_text=True)
    for anchor in ('files', 'articles', 'backgrounds', 'item-tags', 'items', 'monsters', 'jobs', 'maps'):
        assert f'id="{anchor}"' in page and f'href="#{anchor}"' in page, anchor
    # The examples are the example module's own files, the ones the download holds.
    example = Path(__file__).resolve().parents[2] / 'app/static/examples/module'
    for name in ('backgrounds/tidewatcher.md', 'items/abbey-relics.md', 'monsters/bestiary.md', 'jobs/missions.md'):
        assert name in page
        assert escape((example / name).read_text(encoding='utf-8')) in page, name
    # The item tags come from the game system: armor among them, and the switch for armor that needs activating.
    tags = page[page.index('id="item-tags"') : page.index('id="items"')]
    for tag in (
        'petty',
        'bulky',
        'd6',
        '1 Armor',
        '3 Armor',
        'bonus defense',
        'armor inactive',
        'uses 3',
        'charges 2/3',
    ):
        assert f'<code>{tag}</code>' in tags, tag
    assert 'at most 3 Armor' in tags
    # Each editor shows its part's help and links to it in the guide.
    for url, anchor in (
        ('/campaigns/1/modules/1/background', 'backgrounds'),
        ('/campaigns/1/modules/1/item', 'items'),
        ('/campaigns/1/modules/1/monster', 'monsters'),
        ('/campaigns/1/job?module_id=1', 'jobs'),
    ):
        assert f'href="/materials/format#{anchor}"' in client.get(url).get_data(as_text=True), url
    assert '[1 Armor]' in client.get('/campaigns/1/modules/1/background').get_data(as_text=True)
    for url in ('/campaigns/1/', '/campaigns/1/modules/1/'):  # The lobby and the module page.
        assert 'href="/materials/format"' in client.get(url).get_data(as_text=True), url
    assert 'href="/materials/format#files"' in client.get('/materials/import-archive').get_data(as_text=True)
    # Like the rest of the materials, it is for signed-in users.
    assert app.test_client().get('/materials/format').status_code == 302


def test_warden_writes_edits_uploads_and_removes_module_backgrounds(warden):
    app, client = warden
    page = client.get('/campaigns/1/modules/1/').get_data(as_text=True)
    assert 'No backgrounds in this adventure' in page and 'New background' in page
    editor = client.get('/campaigns/1/modules/1/background').get_data(as_text=True)
    assert 'type: Background' in editor and '## Names' in editor  # Starts from the template.
    saved = client.post(
        '/campaigns/1/modules/1/background', data={'action': 'save', 'version': 1, 'text': TIDEWATCHER_MD}
    )
    assert saved.status_code == 302 and saved.location.endswith('/campaigns/1/modules/1/#backgrounds')
    editor = client.get('/campaigns/1/modules/1/background?name=Tidewatcher').get_data(as_text=True)
    assert '## What did the sea take?' in editor and '  - pet: Raven Familiar' in editor
    # Renaming in the editor replaces it.
    renamed = TIDEWATCHER_MD.replace('title: Tidewatcher', 'title: Lampkeeper')
    client.post(
        '/campaigns/1/modules/1/background?name=Tidewatcher', data={'action': 'save', 'version': 2, 'text': renamed}
    )
    bad = client.post('/campaigns/1/modules/1/background', data={'action': 'save', 'version': 3, 'text': 'nonsense'})
    assert bad.status_code == 200 and 'role="alert"' in bad.get_data(as_text=True)
    # Background files are added with Add files (the module import), like every module part; Markdown only.
    page = client.get('/campaigns/1/modules/1/').get_data(as_text=True)
    assert 'module-upload' not in page and 'name="backgrounds"' not in page
    assert (
        page.index('id="module-maps-title"')
        < page.index('id="module-backgrounds-title"')
        < page.index('id="module-articles-title"')
    )
    header = page[: page.index('id="module-maps-title"')]
    assert 'href="/materials/import-archive?module_id=1"' in header and 'Add files' in header
    assert 'Add files' not in page[page.index('id="module-articles-title"') :]
    files = {'tide.md': TIDEWATCHER_MD, 'ferryman.md': renamed.replace('Lampkeeper', 'Ferryman')}
    preview = client.post(
        '/materials/import-archive',
        data={'module_id': '1', 'archive': (io.BytesIO(module_zip(files)), 'more.zip')},
        content_type='multipart/form-data',
    ).get_data(as_text=True)
    preview_id = preview.split('name="preview_id" value="')[1].split('"')[0]
    assert (
        client.post('/materials/import-archive', data={'preview_id': preview_id, 'module_id': '1'}).status_code == 302
    )
    with app.app_context():
        assert sorted(db.session.get(Module, 1).backgrounds) == ['Ferryman', 'Lampkeeper', 'Tidewatcher']
        version = db.session.get(Module, 1).version
    assert (
        client.post(
            '/campaigns/1/modules/1/background?name=Ferryman', data={'action': 'remove', 'version': version}
        ).status_code
        == 302
    )
    assert (
        client.post(
            '/campaigns/1/modules/1/background?name=Ferryman', data={'action': 'remove', 'version': version + 1}
        ).status_code
        == 404
    )
    # The party sets what its characters choose from, on the party page (Characters).
    off = client.post('/party/1/backgrounds', data={})  # Official ones off.
    assert off.location.endswith('/users/warden/parties/lamplighters/#backgrounds')
    page = client.get('/users/warden/parties/lamplighters/').get_data(as_text=True)
    assert (
        'id="party-backgrounds-button"' in page and 'aria-controls="backgrounds-dialog"' in page
    )  # A button opens it.
    section = page[
        page.index('id="backgrounds-dialog"') : page.index('</dialog>', page.index('id="backgrounds-dialog"'))
    ]
    assert (
        'Coast Kit' in section
        and 'Lampkeeper' in section
        and 'Aurifex' not in section.split('What players choose from')[1]
    )
    assert 'name="official"' in section and 'checked' not in section.split('name="official"')[1].split('>')[0]
    assert 'id="backgrounds-dialog"' not in client.get('/campaigns/1/').get_data(as_text=True)
    login(client, 2)
    assert client.get('/campaigns/1/modules/1/').status_code == 403
    assert client.post('/party/1/backgrounds', data={}).status_code == 403


def test_module_export_brings_its_backgrounds_back(warden):
    app, client = warden
    with app.app_context():
        module = db.session.get(Module, 1)
        module.backgrounds = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
        db.session.add(
            ContentEntry(
                owner_id=1, campaign_id=1, module=module, category='npc', title='Keeper Ilsa', body='She watches.'
            )
        )
        db.session.commit()
    exported = client.get('/campaigns/1/modules/1/export')
    assert exported.status_code == 200 and 'coast-kit.zip' in exported.headers['Content-Disposition']
    with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
        names = archive.namelist()
        assert 'backgrounds/tidewatcher.md' in names and 'type: Module' in archive.read('module.md').decode()
    with app.app_context():
        payload = preview_archive(exported.data, 1)
        assert payload['errors'] == [] and list(payload['backgrounds']) == ['Tidewatcher']
        import_preview(payload, 1, into=db.session.get(Campaign, 1))
        db.session.commit()
        copy = Module.query.filter(Module.id != 1).one()
        assert copy.title == 'Coast Kit' and copy.backgrounds == db.session.get(Module, 1).backgrounds
        assert [entry.title for entry in copy.entries] == ['Keeper Ilsa']


def test_module_upload_loads_its_articles_and_backgrounds(warden):
    app, client = warden
    archive = module_zip(
        {
            'module.md': '---\nlayout: default\ntitle: Harbor Kit\ntype: Module\n---\nA kit for the harbor.',
            'npc.md': '---\nlayout: default\ntitle: Harbormaster\ntype: NPC\nparent: Harbor Kit\n---\nStern.',
            'backgrounds/tidewatcher.md': TIDEWATCHER_MD,
            'backgrounds/ferry.md': TIDEWATCHER_MD.replace('title: Tidewatcher', 'title: Ferryman'),
        }
    )
    page = client.post(
        '/materials/import-archive',
        data={'campaign_id': '1', 'archive': (io.BytesIO(archive), 'harbor.zip')},
        content_type='multipart/form-data',
    ).get_data(as_text=True)
    assert '2 backgrounds' in page and '<option value="1" selected>Drowned Coast</option>' in page
    preview_id = page.split('name="preview_id" value="')[1].split('"')[0]
    response = client.post('/materials/import-archive', data={'preview_id': preview_id, 'target_campaign': '1'})
    with app.app_context():
        module = Module.query.filter_by(title='Harbor Kit').one()
        assert response.location.endswith(f'/campaigns/1/modules/{module.id}/')
        assert sorted(module.backgrounds) == ['Ferryman', 'Tidewatcher']
        assert {e.title for e in module.entries} == {'Harbormaster'} and module.description == 'A kit for the harbor.'
        assert Campaign.query.count() == 1


def test_backgrounds_only_module(warden):
    app, client = warden
    archive = module_zip({'backgrounds/tidewatcher.md': TIDEWATCHER_MD})
    with app.app_context():
        payload = preview_archive(archive, 1)
        assert payload['errors'] == [] and payload['rows'] == []
        import_preview(payload, 1, into=db.session.get(Campaign, 1), name='coast')
        assert list(Module.query.filter_by(title='coast').one().backgrounds) == ['Tidewatcher']
    bad = module_zip({'backgrounds.json': json.dumps({'Tidewatcher': TIDEWATCHER})})  # JSON is not imported.
    with app.app_context():
        assert any('Markdown' in error for error in preview_archive(bad, 1)['errors'])
    # A pet the catalog doesn't know is a custom pet, not an error (#579).
    gull = module_zip({'x.md': TIDEWATCHER_MD.replace('pet: Raven Familiar', 'pet: Gull')})
    with app.app_context():
        assert preview_archive(gull, 1)['errors'] == []


def creation_form(**values):
    form = dict(
        name='Custom',
        custom_name='Mara',
        background='Tidewatcher',
        custom_background='',
        strength_max=10,
        dexterity_max=10,
        willpower_max=10,
        hp_max=4,
        gold=0,
        armor=0,
        items='[]',
        containers='',
        background_table1_select='Your name.',
        background_table2_select='A smuggler.',
        custom_image='false',
        portrait_src='',
        age=30,
        bonds='',
        omens='',
    )
    form.update(
        {name: 'Quiet' for name in ('Physique', 'Skin', 'Hair', 'Face', 'Speech', 'Clothing', 'Virtue', 'Vice')}
    )
    form.update(values)
    return form


def test_character_created_with_a_join_code_uses_the_campaign_and_joins_the_party(warden):
    app, client = warden
    with app.app_context():
        db.session.get(Module, 1).backgrounds = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
        db.session.get(Party, 1).official_backgrounds = False
        db.session.commit()
    login(client, 2)
    page = client.get('/new_character/?party=coast-code').get_data(as_text=True)
    assert 'Creating a character for Lamplighters' in page and 'Drowned Coast' not in page  # Campaign stays private.
    assert '<option value="Tidewatcher">' in page and 'value="Aurifex"' not in page
    assert 'name="party_code" type="hidden" value="coast-code"' in page
    # Each creation step carries the code, so rolls use the campaign's list.
    fields = client.post('/charcreo/roll-background', data=creation_form(party_code='coast-code')).get_data(
        as_text=True
    )
    assert 'You keep the lighthouse of a drowned town.' in fields
    rolled = client.get('/charcreo/roll-all?party_code=coast-code').get_data(as_text=True)
    assert 'lighthouse of a drowned town' in rolled and 'value="coast-code"' in rolled

    response = client.post('/charcreo/save', data=creation_form(party_code='coast-code'))
    assert response.headers.get('HX-Redirect')
    with app.app_context():
        character = Character.query.one()
        assert character.background == 'Tidewatcher' and character.party_id == 1
        assert character.background_table1_question == 'What did the sea take?'
        assert [pet.name for pet in character.pets] == ['Raven Familiar']
        assert json.loads(db.session.get(Party, 1).members) == [character.id]


def test_without_a_code_creation_uses_official_backgrounds(warden):
    app, client = warden
    with app.app_context():
        db.session.get(Module, 1).backgrounds = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
        db.session.commit()
    login(client, 2)
    page = client.get('/new_character/').get_data(as_text=True)
    assert 'Tidewatcher' not in page and 'value="Aurifex"' in page and 'Creating a character for' not in page
    assert 'No party has this join code' in client.get('/new_character/?party=nope').get_data(as_text=True)
    client.post(
        '/charcreo/save',
        data=creation_form(background='Aurifex', background_table1_select='', background_table2_select=''),
    )
    with app.app_context():
        assert Character.query.one().party_id is None


def test_a_new_character_takes_its_party_s_join_code_first(warden):
    """#530: no Join a party on the Characters page; creating a character (2e or Barebones) asks for the party's join
    code first, which brings the campaign's backgrounds, and the character joins the party when saved."""
    app, client = warden
    login(client, 2)
    page = client.get('/users/player/characters/').get_data(as_text=True)
    assert 'join-party' not in page and 'Join a party' not in page
    for path in ('/new_character/', '/new_character/barebones/'):
        box = client.get(path).get_data(as_text=True)
        box = box[box.index('create-party-box') : box.index('</form>', box.index('create-party-box'))]
        assert f'action="{path}"' in box and 'name="party"' in box and 'method="get"' in box
        assert 'enter your party’s join code first' in box and 'No party has this join code' not in box
        assert 'Creating a character for Lamplighters' in client.get(f'{path}?party=coast-code').get_data(as_text=True)
        assert 'No party has this join code' in client.get(f'{path}?party=nope').get_data(as_text=True)
    party_page = client.get('/users/warden/parties/lamplighters/').get_data(as_text=True)
    assert 'invite-link-button' not in party_page


def test_existing_character_joins_with_the_code_and_keeps_its_background(warden):
    app, client = warden
    with app.app_context():
        db.session.get(Module, 1).backgrounds = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
        db.session.add(
            Character(
                id=5, owner=2, name='Old Hand', background='Aurifex', url_name='old-hand', owner_username='player'
            )
        )
        db.session.commit()
    login(client, 2)
    response = client.post('/charedit/player/old-hand/section/party', data={'party_code': 'coast-code'})
    assert response.status_code == 200
    with app.app_context():
        character = db.session.get(Character, 5)
        assert character.party_id == 1 and character.background == 'Aurifex'


def test_barebones_characters_join_the_party_too(warden):
    """Join a party carries over to the Barebones creator: no campaign backgrounds there, but it joins on save."""
    app, client = warden
    login(client, 2)
    page = client.get('/new_character/?party=coast-code').get_data(as_text=True)
    assert 'href="/new_character/barebones/?party=coast-code"' in page
    barebones = client.get('/new_character/barebones/?party=coast-code').get_data(as_text=True)
    assert 'Creating a character for Lamplighters' in barebones and 'name="party_code" value="coast-code"' in barebones
    form = {
        'party_code': 'coast-code',
        'name': 'Rook',
        'background': '1',
        'strength': '10',
        'dexterity': '10',
        'willpower': '10',
        'hp': '4',
        'gold': '5',
        'age': '20',
    }
    response = client.post('/charcreo/barebones/save', data=form)
    assert response.headers.get('HX-Redirect'), response.get_data(as_text=True)
    with app.app_context():
        character = Character.query.one()
        assert character.edition == 'barebones' and character.party_id == 1
        assert json.loads(db.session.get(Party, 1).members) == [character.id]


def test_barebones_table_is_set_per_party(warden):
    """Cairn Barebones: a party offers the official d100 table, its campaign's module backgrounds (name and starting
    gear), or both. Without module backgrounds the official table stays."""
    from app.lib.campaign_backgrounds import party_barebones_backgrounds

    app, client = warden
    with app.app_context():
        party = db.session.get(Party, 1)
        assert len(party_barebones_backgrounds(party)) == 100  # The official d100.
        party.official_barebones = False
        assert len(party_barebones_backgrounds(party)) == 100  # Never empty.
        db.session.get(Module, 1).backgrounds = validate_backgrounds({'Tidewatcher': TIDEWATCHER})
        assert party_barebones_backgrounds(party) == [{'name': 'Tidewatcher', 'items': TIDEWATCHER['starting_gear']}]
        party.official_barebones = True
        table = party_barebones_backgrounds(party)
        assert len(table) == 101 and table[-1]['name'] == 'Tidewatcher'
        party.official_barebones = False
        db.session.commit()
    # The party's dialog: a Barebones switch, saved with the Second Edition one.
    page = client.get('/users/warden/parties/lamplighters/').get_data(as_text=True)
    dialog = page[
        page.index('id="backgrounds-dialog"') : page.index('</dialog>', page.index('id="backgrounds-dialog"'))
    ]
    assert 'Cairn Barebones' in dialog and 'name="barebones"' in dialog and 'form="party-backgrounds-form"' in dialog
    response = client.post(
        '/party/1/backgrounds', data={'official': '1', 'barebones': '1'}, headers={'Accept': 'application/json'}
    )
    assert response.json['barebones_offered'] == 101 and response.json['barebones_fallback'] is False
    response = client.post('/party/1/backgrounds', data={'official': '1'}, headers={'Accept': 'application/json'})
    assert response.json['barebones_offered'] == 1
    with app.app_context():
        assert db.session.get(Party, 1).official_backgrounds and not db.session.get(Party, 1).official_barebones
    # A player creates a Barebones character for the party: it rolls on the party's table, and joins.
    login(client, 2)
    page = client.get('/new_character/barebones/?party=coast-code').get_data(as_text=True)
    assert 'Creating a character for Lamplighters' in page and '(d1)' in page and 'Tidewatcher' in page
    rolled = client.post('/charcreo/barebones/roll/background', data={'party_code': 'coast-code'}).get_data(
        as_text=True
    )
    assert 'Storm Lantern' in rolled and 'Gaff' in rolled  # The background's starting gear.
    form = {
        'party_code': 'coast-code',
        'name': 'Rook',
        'background': '1',
        'strength': '10',
        'dexterity': '10',
        'willpower': '10',
        'hp': '4',
        'gold': '5',
        'age': '20',
    }
    assert client.post('/charcreo/barebones/save', data=form).headers.get('HX-Redirect')
    with app.app_context():
        character = Character.query.one()
        assert character.background == 'Tidewatcher' and character.party_id == 1
    # Without a party, the official d100 table.
    assert '(d100)' in client.get('/new_character/barebones/').get_data(as_text=True)


def test_party_barebones_migration(tmp_path, monkeypatch):
    """507a01: parties keep the official Barebones table."""
    from flask_migrate import downgrade, upgrade
    from sqlalchemy import inspect, text

    monkeypatch.setenv('SQLALCHEMY_DATABASE_URI', 'sqlite:///' + str(tmp_path / 'barebones.sqlite'))
    from app import create_app

    app = create_app()
    with app.app_context():
        upgrade(revision='506a01')
        db.session.execute(text("INSERT INTO users (id, username) VALUES (1, 'warden')"))
        db.session.execute(text("INSERT INTO parties (id, owner, name, version) VALUES (1, 1, 'P', 0)"))
        db.session.commit()
        upgrade(revision='507a01')
        assert db.session.execute(text('SELECT official_barebones FROM parties')).scalar() == 1
        db.session.commit()
        downgrade(revision='506a01')
        assert 'official_barebones' not in {c['name'] for c in inspect(db.engine).get_columns('parties')}


def test_background_format_follows_the_reader_and_reads_back(app_with_babel):
    from flask_babel import force_locale
    from app.lib.campaign_backgrounds import (
        BACKGROUND_TEMPLATE,
        background_markdown,
        background_template,
        parse_background_text,
        section_headings,
    )
    from app.lib.module_items import ITEM_TEMPLATE, item_details, item_markdown, item_template, items_from_markdown

    english = parse_background_text(BACKGROUND_TEMPLATE)
    full = dict(english['Tidewatcher'])
    full['starting_containers'] = [{'name': 'Cart', 'slots': 6, 'carried_by': 'Mule', 'load': 2}]
    full['table1']['options'][0]['containers'] = [{'name': 'Donkey', 'slots': 4}]
    full['table1']['options'][0]['gear_table'] = 20
    full['starting_gear'] = full['starting_gear'] + [
        {'name': 'Mail', 'tags': ['bulky', '2 Armor'], 'armor_active': False},
        {'name': 'Wand', 'tags': ['charges'], 'charges': 2, 'max_charges': 3},
    ]
    files = background_markdown('Tidewatcher', full)
    full = parse_background_text(files)['Tidewatcher']
    with app_with_babel.test_request_context('/'), force_locale('es'):
        assert section_headings()['starting_gear'] == 'Equipo inicial'
        # The editor shows a background in Spanish, and what it shows reads back as the same background.
        shown = background_markdown('Tidewatcher', full, localized=True)
        for words in (
            '## Nombres',
            '## Equipo inicial',
            '## Contenedores iniciales',
            'usos 3',
            'cargas 2/3',
            'voluminoso',
            'armadura inactiva',
            '6 espacios',
            'tirado por Mule',
            'carga 2',
            '5 mo',
            'mascota: Cuervo familiar',
            'contenedor: Donkey [4 espacios]',
            'tabla de equipo: 20',
            '[insignificante]',
        ):
            assert words in shown, words
        assert parse_background_text(shown)['Tidewatcher'] == full
        # Files stay in English, and English still reads back in Spanish.
        assert background_markdown('Tidewatcher', full) == files
        assert parse_background_text(files)['Tidewatcher'] == full
        # The new background starts from a Spanish example that saves as it is.
        template = background_template()
        assert '## Equipo inicial' in template and 'mascota: Cuervo familiar' in template
        ((name, background),) = parse_background_text(template).items()
        assert name == 'Vigía de mareas' and background['table2']['options'][1]['pets'] == ['Raven Familiar']
        assert background['starting_gear'][0] == {'name': 'Raciones', 'tags': ['uses'], 'uses': 3}
        assert background['table1']['options'][0]['items'][0]['tags'] == ['petty']
        english = parse_background_text(BACKGROUND_TEMPLATE)['Tidewatcher']
        # The same background, written in Spanish.
        assert len(background['starting_containers']) == len(english['starting_containers'])
        for key in ('table1', 'table2'):
            assert len(background[key]['options']) == len(english[key]['options'])
        assert background['starting_gear'][3] == {'name': 'Abrigo encerado', 'tags': ['1 Armor']}
        assert background['table1']['options'][2]['items'][0]['armor_active'] is False
        assert background['table2']['options'][2]['pets'] == ['Donkey']
        assert background['table2']['options'][2]['containers'][1]['carried_by'] == 'Burro'
        # Module items too.
        (item,) = items_from_markdown(item_template()).values()
        assert item['charges'] == 3 and item['max_charges'] == 3
        assert item_markdown(item, localized=True).startswith('### Farol de los Ahogados [cargas 3/3]')
        assert item_details({'name': 'Coin', 'tags': ['petty']}, localized=True) == 'insignificante'
        assert items_from_markdown(ITEM_TEMPLATE)
    assert item_details({'name': 'Coin', 'tags': ['petty']}) == 'petty'
