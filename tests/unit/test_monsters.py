from io import BytesIO
from copy import deepcopy

from pathlib import Path

import pytest

from app.lib.monsters import parse_monster, parse_monsters, monster_catalog
from app.models import Companion, Character, Party, PartyRoll, PartyMap, db
from test_shared_map import shared, DRAWING, URL


def summon(clients):
    response = clients[1].post('/parties/1/monsters', data={'template': 'creeping-vines'})
    assert response.status_code == 302
    return int(response.location.rsplit('/', 1)[1])


def test_cairn_markdown_and_catalog():
    data = parse_monster(
        '---\nlayout: default\n---\n# Vine\n\n8 HP, vines (d4, _blast_)\n\n- **Critical Damage**: Asphyxiation.'
    )
    assert data['hp'] == 8 and data['strength'] == data['dexterity'] == data['willpower'] == 10
    assert data['attack'] == 'vines (d4, _blast_)'
    assert '**Critical Damage**' in data['notes']
    assert len(monster_catalog()) == 145
    for data in monster_catalog().values():
        assert all(type(data[stat]) is int for stat in ('hp', 'strength', 'dexterity', 'willpower', 'armor'))
    for source in ('bad', '# Bad\nno HP', '# Bad\n8 HP, 4 Armor', '# Bad\n8 HP, 9 HP'):
        with pytest.raises(ValueError):
            parse_monster(source)


def test_multiple_markdown_blocks_and_front_matter():
    source = '\ufeff---\r\nlayout: default\r\n---\r\n# Wolf\r\n4 HP, bite (d6)\r\n- Pack hunter\r\n---\r\n# Bat\r\n3 HP, 14 DEX\r\n---\r\n'
    wolf, bat = parse_monsters(source)
    assert wolf['name'] == 'Wolf' and wolf['notes'] == '- Pack hunter'
    assert bat['name'] == 'Bat' and bat['dexterity'] == 14 and bat['notes'] == ''
    assert len(parse_monsters('---\n# Wolf\n4 HP\n---\n\n---')) == 1
    assert parse_monster(source)['name'] == 'Wolf'
    assert parse_monsters('---\n# Site metadata\n\nlayout: default\n---\n# Wolf\n4 HP')[0]['name'] == 'Wolf'
    assert len(parse_monsters('# Wolf\n4 HP\n```md\n---\n```\n---\n# Bat\n3 HP')) == 2
    with pytest.raises(ValueError, match='Monster 2:'):
        parse_monsters('# Wolf\n4 HP\n---\n# Bat\nno stats')
    for invalid in ('', '---\n---', 'x' * 65537, '\n---\n'.join(['# Wolf\n4 HP'] * 101)):
        with pytest.raises(ValueError):
            parse_monsters(invalid)


def test_batch_summon_creates_independent_instances(shared):
    app, clients, _ = shared
    response = clients[1].post(
        '/parties/1/monsters',
        data={
            'template': ['creeping-vines', 'wolf'],
            'quantity_creeping-vines': '2',
            'quantity_wolf': '3',
        },
    )
    assert response.status_code == 302 and response.location.endswith('/users/map1/parties/party/#monsters')
    with app.app_context():
        monsters = db.session.get(Party, 1).monsters
        assert len(monsters) == 5 and len({m.id for m in monsters}) == 5
        assert [m.name for m in monsters].count('Wolf') == 3
        assert all(m.kind == 'monster' and not m.shared and m.hp == m.hp_max for m in monsters)
        vines = [m for m in monsters if m.name == 'Creeping Vines']
        vines[0].hp = 1
        vines[0].items = '[{"id":"bone","name":"Bone","tags":[],"location":0}]'
        db.session.commit()
        db.session.expire_all()
        assert vines[1].hp == 8 and vines[1].items == '[]'
    assert not any(t.get('kind') == 'monster' for t in clients[2].get('/party/1/shared-map/tokens').json['tokens'])


@pytest.mark.parametrize(
    'data',
    [
        {},
        {'template': ['wolf', 'unknown']},
        {'template': ['wolf', 'wolf']},
        *({'template': 'wolf', 'quantity_wolf': quantity} for quantity in ('0', '-1', '1.5', 'abc', '', '101', '1000')),
        {'template': ['wolf', 'creeping-vines'], 'quantity_wolf': '100', 'quantity_creeping-vines': '1'},
    ],
)
def test_invalid_batch_never_creates_partial_roster(shared, data):
    app, clients, _ = shared
    assert clients[1].post('/parties/1/monsters', data=data).status_code == 400
    with app.app_context():
        assert Companion.query.count() == 0


@pytest.mark.parametrize('upload', [False, True])
def test_batch_markdown_import_is_atomic_and_preserves_input(shared, upload):
    app, clients, _ = shared
    source = '# Wolf\n4 HP, bite (d6)\n- Secret\n---\n# Bat\n3 HP, 14 DEX'

    def payload(markdown):
        return (
            {'monster_file': (BytesIO(markdown.encode()), 'monsters.md')} if upload else {'monster_markdown': markdown}
        )

    invalid = source + '\n---\n# Broken\nno stats'
    response = clients[1].post('/parties/1/monsters', data=payload(invalid))
    assert response.status_code == 400 and 'Monster 3:' in response.text
    if not upload:
        assert invalid in response.text
    with app.app_context():
        assert Companion.query.count() == 0
    response = clients[1].post('/parties/1/monsters', data=payload(source))
    assert response.status_code == 302 and response.location.endswith('#monsters')
    with app.app_context():
        monsters = db.session.get(Party, 1).monsters
        assert [(m.name, m.hp, m.shared) for m in monsters] == [('Wolf', 4, False), ('Bat', 3, False)]
        assert monsters[0].notes == '- Secret' and monsters[1].notes == ''


def test_batch_limits_and_access(shared):
    app, clients, _ = shared
    for user in (2, 3, 4):
        assert (
            clients[user].post('/parties/1/monsters', data={'template': ['wolf', 'creeping-vines']}).status_code == 403
        )
        assert (
            clients[user]
            .post('/parties/1/monsters', data={'monster_markdown': '# Wolf\n4 HP\n---\n# Bat\n3 HP'})
            .status_code
            == 403
        )
    response = clients[1].post('/parties/1/monsters', data={'template': 'wolf', 'quantity_wolf': '100'})
    assert response.status_code == 302
    with app.app_context():
        assert Companion.query.count() == 100
    app.config['WTF_CSRF_ENABLED'] = True
    assert clients[1].post('/parties/1/monsters', data={'template': ['wolf', 'creeping-vines']}).status_code == 400


def test_categorized_portraits_work_for_creation_and_companions(shared):
    from app.lib.data import load_images
    from app.lib.portraits import validate_portrait_reference

    app, clients, _ = shared
    with app.app_context():
        assert all('/' not in path for path in load_images())
        assert (
            len(load_images(include_categories=True)) == len(load_images()) + 298 + 145
        )  # 145 Illustrated Bestiary tokens.
        validate_portrait_reference('beast/beast1.png', False)
        with pytest.raises(ValueError):
            validate_portrait_reference('../beast1.png', False)
    response = clients[1].post(
        '/charcreo/portrait/save', data={'custom-url': '', 'selected-portrait': 'beast/beast1.png'}
    )
    assert response.status_code == 200 and 'beast/beast1.png' in response.text and '%2F' not in response.text
    cid = summon(clients)
    response = clients[1].post(
        f'/companions/{cid}/portrait', data={'custom-url': '', 'selected-portrait': 'beast/beast1.png'}
    )
    assert response.status_code == 200 and '/static/images/portraits/beast/beast1.png' in response.text
    picker = clients[1].get(f'/companions/{cid}/portrait')
    assert 'Portrait categories' in picker.text and 'Animals' in picker.text


def test_portrait_picker_groups(shared):
    """#502: four groups, Humanoids first, then the Illustrated Bestiary; every portrait in exactly one (copies of
    another in none, #538); the files keep their folders."""
    from app.lib.data import DUPLICATE_PORTRAITS, load_images, portrait_groups

    app, clients, _ = shared
    with app.app_context():
        images = load_images(include_categories=True)
    groups = dict(portrait_groups(images))
    assert list(groups) == ['humanoids', 'animals', 'monsters', 'objects', 'bestiary']
    assert sorted(sum(groups.values(), [])) == sorted(set(images) - DUPLICATE_PORTRAITS)
    assert all('/' not in image for image in groups['humanoids'][:5])  # The old Characters come first.
    assert {'fairy/fairy1.png', 'brute/brute1.png', 'large/large1.png'} <= set(groups['humanoids'])
    assert {'aqua/aqua1.png', 'coldblooded/coldblooded1.png', 'insect/insect1.png'} <= set(groups['animals'])
    assert {'undead/undead1.png', 'green/green1.png', 'demonic/demonic1.png', 'large/large15.png'} <= set(
        groups['monsters']
    )
    assert {'statues/statue1.png', 'other/other1.png', 'monster/monster2.png', 'monster/monster18.png'} <= set(
        groups['objects']
    )
    picker = clients[1].get('/charcreo/portrait?src=default-portrait.webp&custom_image=false').text
    assert picker.count('data-portrait-category=') == 5 and 'Large creatures' not in picker
    assert '<div class="portrait-category-grid" data-portrait-category="humanoids" >' in picker


def test_illustrated_bestiary_has_a_token_for_every_monster_and_a_credit(shared):
    from app.lib.data import load_images, portrait_groups

    app, clients, _ = shared
    with app.app_context():
        groups = dict(portrait_groups(load_images(include_categories=True)))
    assert sorted(groups['bestiary']) == sorted(f'oozejar/{key}.webp' for key in monster_catalog())
    assert Path('app/static/images/portraits/oozejar/LICENSE.md').is_file()
    picker = clients[1].get('/charcreo/portrait?src=default-portrait.webp&custom_image=false').text
    bestiary = picker[picker.index('data-portrait-category="bestiary"') :]
    assert 'Illustrated Bestiary' in bestiary and 'https://oozejar.com' in bestiary and 'CC-BY-SA 4.0' in bestiary
    assert 'aria-label="Black Bear"' in bestiary and "clickImage('oozejar/black-bear.webp')" in bestiary
    cid = summon(clients)
    response = clients[1].post(
        f'/companions/{cid}/portrait', data={'custom-url': '', 'selected-portrait': 'oozejar/wolf.webp'}
    )
    assert response.status_code == 200 and '/static/images/portraits/oozejar/wolf.webp' in response.text
    about = clients[1].get('/about').text
    assert 'https://oozejar.com' in about and 'https://github.com/ByteMirror/atlas-vtt-cairn' in about


def test_monster_art_choice_is_remembered_by_the_party(shared):
    from app.lib.monsters import monster_portrait

    app, clients, _ = shared
    assert monster_portrait('Wolf', 'oozejar') == 'oozejar/wolf.webp'
    assert monster_portrait('Unknown imported creature', 'oozejar') == 'monster/monster11.png'
    assert monster_catalog('oozejar')['wolf']['image_url'] == 'oozejar/wolf.webp'
    assert monster_catalog()['wolf']['art'] == {'kettlewright': 'beast/beast1.png', 'oozejar': 'oozejar/wolf.webp'}
    page = clients[1].get('/parties/1/monsters').text
    assert 'name="monster_art" value="kettlewright" x-model="art" checked' in page
    assert 'data-art-oozejar="/static/images/portraits/oozejar/wolf.webp?v=' in page
    # Summoning with Oozejar's art gives the monsters its tokens, and the party keeps the choice.
    response = clients[1].post(
        '/parties/1/monsters',
        data={'template': ['wolf', 'goblin'], 'quantity_wolf': '1', 'quantity_goblin': '1', 'monster_art': 'oozejar'},
    )
    assert response.status_code == 302
    with app.app_context():
        party = db.session.get(Party, 1)
        assert party.monster_art == 'oozejar'
        assert sorted(m.image_url for m in party.monsters) == ['oozejar/goblin.webp', 'oozejar/wolf.webp']
    page = clients[1].get('/parties/1/monsters').text
    assert 'name="monster_art" value="oozejar" x-model="art" checked' in page
    assert '"image_url": "oozejar/wolf.webp"' in page
    # Markdown imports of bestiary monsters follow the party's art; others keep the default token.
    assert (
        clients[1].post('/parties/1/monsters', data={'monster_markdown': '# Wolf\n4 HP\n---\n# Bat\n3 HP'}).status_code
        == 302
    )
    with app.app_context():
        imported = db.session.get(Party, 1).monsters[-2:]
        assert [m.image_url for m in imported] == ['oozejar/wolf.webp', 'monster/monster11.png']
    # Back to Kettlewright's tokens; an unknown art is refused and changes nothing.
    assert (
        clients[1]
        .post('/parties/1/monsters', data={'template': 'wolf', 'quantity_wolf': '1', 'monster_art': 'kettlewright'})
        .status_code
        == 302
    )
    assert (
        clients[1]
        .post('/parties/1/monsters', data={'template': 'wolf', 'quantity_wolf': '1', 'monster_art': '../evil'})
        .status_code
        == 400
    )
    with app.app_context():
        party = db.session.get(Party, 1)
        assert party.monster_art == 'kettlewright' and party.monsters[-1].image_url == 'beast/beast1.png'
        assert len(party.monsters) == 5
    for user in (2, 3, 4):
        assert (
            clients[user].post('/parties/1/monsters', data={'template': 'wolf', 'monster_art': 'oozejar'}).status_code
            == 403
        )


def test_summon_private_sheet_and_board_visibility(shared):
    app, clients, _ = shared
    for user in (2, 3, 4):
        assert clients[user].get('/parties/1/monsters').status_code == 403
        assert clients[user].post('/parties/1/monsters', data={'template': 'creeping-vines'}).status_code == 403
    cid = summon(clients)
    sheet = clients[1].get(f'/companions/{cid}')
    assert sheet.status_code == 200
    assert 'Show stats to players' not in sheet.text and 'In combat' not in sheet.text
    assert clients[2].get(f'/companions/{cid}').status_code == 403
    assert any(t.get('kind') == 'monster' for t in clients[1].get('/party/1/shared-map/tokens').json['tokens'])
    assert not any(t.get('kind') == 'monster' for t in clients[2].get('/party/1/shared-map/tokens').json['tokens'])
    visibility_url = f'/party/1/shared-map/monsters/{cid}/visibility'
    assert clients[1].get(visibility_url).json['shared'] is False
    assert clients[1].post(visibility_url, json={'shared': True, 'public_notes': 'Visible note'}).status_code == 200
    page = clients[2].get(f'/party/1/shared-map/actors/{cid}')
    assert page.status_code == 200 and 'Visible note' in page.text
    assert 'asphyxiate' not in page.text and 'fertilizer' not in page.text
    assert clients[2].get(f'/companions/{cid}/stats').status_code == 403
    assert clients[2].get(f'/companions/{cid}/containers/0').status_code == 403
    with app.app_context():
        party = db.session.get(Party, 1)
        assert not party.hirelings and len(party.monsters) == 1


def test_transfer_preserves_record_and_inventory(shared):
    app, clients, _ = shared
    cid = summon(clients)
    with app.app_context():
        character = db.session.get(Character, 1)
        character.owner_username, character.url_name = 'map2', 'player'
        c = db.session.get(Companion, cid)
        c.hp = 3
        c.image_url = 'beast/beast1.png'
        c.items = '[{"id":"book","name":"Spellbook","tags":[],"location":0}]'
        db.session.commit()
    assert clients[2].post(f'/companions/{cid}/monster', data={'action': 'give', 'character_id': 1}).status_code == 403
    result = clients[1].post(f'/companions/{cid}/monster', data={'action': 'give', 'character_id': 1})
    assert result.status_code == 302
    with app.app_context():
        c = db.session.get(Companion, cid)
        assert c.kind == 'pet' and c.character_id == 1 and c.party_id is None
        assert c.hp == 3 and c.hp_max == 8 and c.image_url == 'beast/beast1.png'
        assert 'Spellbook' in c.items and 'asphyxiate' in c.notes
    assert clients[2].get(f'/companions/{cid}').status_code == 200
    assert clients[1].post(f'/companions/{cid}/monster', data={'action': 'give', 'character_id': 1}).status_code == 403


def test_visibility_is_warden_owned_and_cannot_be_changed_from_sheet(shared):
    app, clients, sockets = shared
    cid = summon(clients)
    path = f'/party/1/shared-map/monsters/{cid}/visibility'
    payload = {'shared': True, 'public_notes': 'Known to players'}
    for user in (2, 3, 4):
        assert clients[user].get(path).status_code == 403
        assert clients[user].post(path, json=payload).status_code == 403
    assert clients[4].get(f'/party/2/shared-map/monsters/{cid}/visibility').status_code == 404
    for action in ('combat', 'visibility'):
        assert clients[1].post(f'/companions/{cid}/monster', data={'action': action, 'shared': 'on'}).status_code == 400
    for data in ({'shared': 'true', 'public_notes': ''}, {}, {'shared': True, 'public_notes': 'x' * 10001}):
        assert clients[1].post(path, json=data).status_code == 400
    assert clients[1].get(path).json['shared'] is False
    for socket in sockets.values():
        socket.get_received()
    assert clients[1].post(path, json=payload).status_code == 200
    assert not any(t.get('kind') == 'monster' for t in clients[2].get('/party/1/shared-map/tokens').json['tokens'])
    assert any(e['name'] == 'party_actors_changed' for e in sockets[2].get_received())
    assert sockets[3].get_received() == sockets[4].get_received() == []
    assert clients[1].post(path, json={'shared': False, 'public_notes': 'Known to players'}).status_code == 200
    assert clients[2].get(f'/party/1/shared-map/actors/{cid}').status_code == 403
    assert not any(t.get('kind') == 'monster' for t in clients[2].get('/party/1/shared-map/tokens').json['tokens'])
    app.config['WTF_CSRF_ENABLED'] = True
    assert clients[1].post(path, json=payload).status_code == 400


def test_import_atomic_and_private_rolls(shared):
    app, clients, sockets = shared
    response = clients[1].post(
        '/parties/1/monsters', data={'monster_file': (BytesIO(b'# Wolf\n4 HP, 12 STR, bite (d6)\n- Secret'), 'wolf.md')}
    )
    assert response.status_code == 302
    cid = int(response.location.rsplit('/', 1)[1])
    for s in sockets.values():
        s.get_received()
    assert clients[1].post('/parties/1/monsters', data={'monster_file': (BytesIO(b'bad'), 'bad.md')}).status_code == 400
    data = {'companion_id': cid, 'dice': 'd6'}
    assert clients[2].post('/party/1/shared-map/roll', data=data).status_code == 403
    sockets[1].get_received()
    assert clients[1].post('/party/1/shared-map/roll', data=data).status_code == 200
    assert sockets[2].get_received() == []
    # The Warden's own history still refreshes for a private roll (#399).
    assert [event['name'] for event in sockets[1].get_received()] == ['roll_history_changed']
    assert 'Wolf' in clients[1].get('/party/1/roll-history').text
    assert 'Wolf' not in clients[2].get('/party/1/roll-history').text
    assert clients[1].post('/party/1/shared-map/roll', data=dict(data, public_roll='on')).status_code == 200
    assert 'Wolf' in clients[2].get('/party/1/roll-history').text
    with app.app_context():
        assert Companion.query.count() == 1 and PartyRoll.query.count() == 2


def test_locked_map_and_unlocked_tokens(shared):
    _, clients, _ = shared
    locked = deepcopy(DRAWING)
    locked['elements'][0]['locked'] = True
    assert clients[1].post(URL, json={'version': 0, 'drawing': locked}).status_code == 200
    moved = deepcopy(locked)
    moved['elements'][0]['x'] += 10
    assert clients[2].post(URL, json={'version': 1, 'drawing': moved}).status_code == 400
    assert clients[2].post(URL, json={'version': 1, 'drawing': {'elements': [], 'files': {}}}).status_code == 400
    added = deepcopy(locked)
    added['elements'].append({'id': 'free-token', 'type': 'ellipse', 'x': 40, 'y': 40, 'width': 20, 'height': 20})
    assert clients[2].post(URL, json={'version': 1, 'drawing': added}).status_code == 200
    assert clients[1].post(URL, json={'version': 2, 'drawing': moved}).status_code == 200


def test_monster_portraits_cover_catalog_and_preserve_custom_choice(shared):
    from app.lib.monsters import monster_portrait, monster_portraits

    app, clients, _ = shared
    catalog = monster_catalog()
    assert set(monster_portraits()) == set(catalog)
    for template in catalog.values():
        assert (Path('app/static/images/portraits') / template['image_url']).is_file()
    for key, template in catalog.items():
        if 'dragon' in key or key == 'wyvern':
            assert template['image_url'] == 'coldblooded/coldblooded3.png'
    assert monster_portrait('Wolf') == 'beast/beast1.png'
    assert monster_portrait('Vampire Bat') == 'beast/beast40.png'
    assert monster_portrait('Unknown imported creature') == 'monster/monster11.png'
    cid = summon(clients)
    with app.app_context():
        c = db.session.get(Companion, cid)
        assert c.image_url == monster_portrait('Creeping Vines')
        c.image_url = 'beast/beast1.png'
        db.session.commit()
    assert '/static/images/portraits/beast/beast1.png' in clients[1].get(f'/companions/{cid}').text


def test_party_tabs_embed_monsters_for_warden_only(shared):
    app, clients, _ = shared
    with app.app_context():
        db.session.get(Party, 1).containers = '[{"id":0,"name":"Main","slots":10}]'
        character = db.session.get(Character, 1)
        character.owner_username, character.url_name = 'map2', 'player'
        character.items, character.containers = '[]', '[{"id":0,"name":"Main","slots":10}]'
        db.session.commit()
    url = '/users/map1/parties/party/'
    page = clients[1].get(url)
    assert page.status_code == 200
    assert 'id="characters-tab"' in page.text
    assert 'id="monsters-tab"' in page.text
    assert 'id="roll-history-tab"' in page.text
    # The monsters to choose from load when the dialog opens: they are most of the page.
    assert 'id="monster-catalog"' not in page.text and 'class="monster-choice"' not in page.text
    assert 'data-src="/parties/1/monsters/choices"' in page.text
    choices = clients[1].get('/parties/1/monsters/choices')
    assert choices.status_code == 200
    assert 'id="monster-catalog"' in choices.text and 'class="monster-choice"' in choices.text
    assert '<html' not in choices.text
    assert 'action="/parties/1/monsters"' in page.text
    assert 'id="monster-import-format"' in page.text
    # The bestiary and the Markdown import share one dialog, closed until asked for.
    assert 'id="monster-add-modal"' in page.text
    assert 'campaignModal(false)' in page.text
    assert 'aria-describedby="monster-import-format"' in page.text
    assert '3 HP, 0 Armor, 6 STR, 14 DEX, 3 WIL, bite (d8)' in page.text
    cid = summon(clients)
    assert '/users/map1/parties/party/#monsters' in clients[1].get(f'/companions/{cid}').text
    for user in (2, 3, 4):
        page = clients[user].get(url)
        assert page.status_code == 200
        assert 'id="monsters-tab"' not in page.text
        assert 'id="monster-catalog"' not in page.text
        assert clients[user].get('/parties/1/monsters/choices').status_code == 403


def test_board_stats_are_viewer_specific_live_and_never_in_scene(shared):
    app, clients, _ = shared
    cid = summon(clients)
    path = '/party/1/shared-map/stats'
    with app.app_context():
        character = db.session.get(Character, 1)
        character.hp, character.hp_max = 4, 7
        character.strength, character.strength_max = 9, 12
        character.notes = 'PRIVATE CHARACTER NOTES'
        monster = db.session.get(Companion, cid)
        monster.notes = 'PRIVATE MONSTER NOTES'
        monster.public_notes = 'Existing public notes'
        db.session.commit()
    for user in (1, 2):
        result = clients[user].get(path)
        assert result.status_code == 200 and result.headers['Cache-Control'] == 'no-store'
        actor = next(a for a in result.json['actors'] if a['id'] == '1')
        assert actor['stats']['hp'] == [4, 7] and actor['stats']['strength'] == [9, 12]
        assert 'NOTES' not in result.text and 'items' not in result.text
    assert any(a['id'] == f'companion:{cid}' and a['shared'] is False for a in clients[1].get(path).json['actors'])
    assert not any(a['kind'] == 'monster' for a in clients[2].get(path).json['actors'])
    visibility = f'/party/1/shared-map/monsters/{cid}/visibility'
    revealed = clients[1].post(visibility, json={'shared': True})
    assert revealed.status_code == 200 and revealed.json['public_notes'] == 'Existing public notes'
    assert any(a['id'] == f'companion:{cid}' for a in clients[2].get(path).json['actors'])
    with app.app_context():
        db.session.get(Companion, cid).hp = 2
        db.session.commit()
    assert next(a for a in clients[2].get(path).json['actors'] if a['id'] == f'companion:{cid}')['stats']['hp'][0] == 2
    assert clients[1].post(visibility, json={'shared': False}).status_code == 200
    assert not any(a['kind'] == 'monster' for a in clients[2].get(path).json['actors'])
    assert 'stats' not in clients[2].get(URL).text
    for user in (3, 4):
        assert clients[user].get(path).status_code == 403
    with app.app_context():
        db.session.get(Party, 1).members = '[]'
        db.session.commit()
    assert clients[2].get(path).status_code == 403


def test_board_stats_include_companions_and_omit_missing_stats(shared):
    app, clients, _ = shared
    with app.app_context():
        hireling = Companion(kind='hireling', party_id=1, name='Ada', hp=3, hp_max=4, shared=False)
        db.session.add_all(
            [
                hireling,
                Companion(kind='pet', character_id=1, name='Moss', strength=7, strength_max=8),
                Companion(kind='pet', character_id=1, name='No stats'),
            ]
        )
        db.session.flush()
        db.session.add(Companion(kind='pet', hireling_id=hireling.id, name='Pip', hp=1, hp_max=2))
        db.session.commit()
    for user in (1, 2):
        actors = clients[user].get('/party/1/shared-map/stats').json['actors']
        assert {a['name'] for a in actors} == {'Ada', 'Moss', 'Pip'}
        assert not any('shared' in a for a in actors)


def test_board_party_and_shared_dice_modal_for_both_roles(shared):
    _, clients, _ = shared
    for user in (1, 2):
        html = clients[user].get('/party/1/shared-map').text
        assert 'id="board-party"' in html and 'id="party-frame"' in html
        assert '/users/map1/parties/party/' in html
        assert 'fa-users' in html and 'fa-circle-half-stroke' in html
        assert 'id="dice-modal-d20-button"' in html
        assert 'Token stats' not in html and 'Everyone in the party can edit' not in html
        assert 'board-roll-history' not in html and 'board-roll-form' not in html
        assert ('id="lock-map"' in html) is (user == 1)
        assert ('id="warden-public-roll"' in html) is (user == 1)


@pytest.mark.parametrize(
    'attack,expected',
    [
        ('claws (d6+d6), bite (d8)', ['d6+d6', 'd8']),
        ('claws (2d6), bite (d6 + d6)', ['d6+d6']),
        ('touch (d4, blast)', ['d4']),
        ('no attack', []),
        ('blast (3d6)', []),
        ('bite (d60)', []),
    ],
)
def test_attack_damage_expressions(attack, expected):
    from app.lib.monsters import attack_dice

    assert attack_dice(attack) == expected


def test_monster_saves_use_current_stat_and_private_history(shared, monkeypatch):
    app, clients, sockets = shared
    cid = summon(clients)
    monkeypatch.setattr('secrets.randbelow', lambda side: 9)
    with app.app_context():
        db.session.get(Companion, cid).strength = 10
        db.session.commit()
    body = dict(companion_id=cid, dice='d20', save='strength')
    result = clients[1].post('/party/1/shared-map/roll', data=body)
    assert result.status_code == 200 and 'STR 10' in result.json['result'] and 'Success' in result.json['result']
    assert 'STR 10' not in clients[2].get('/party/1/roll-history').text
    with app.app_context():
        db.session.get(Companion, cid).strength = 9
        db.session.commit()
    result = clients[1].post('/party/1/shared-map/roll', data=body)
    assert 'Failure' in result.json['result']
    for data in (dict(body, dice='d6'), dict(body, save='hp'), dict(dice='d20', save='strength')):
        assert clients[1].post('/party/1/shared-map/roll', data=data).status_code == 400
    assert clients[2].post('/party/1/shared-map/roll', data=body).status_code == 403


def test_warden_creates_and_deletes_pets_only_for_current_members(shared):
    app, clients, _ = shared
    with app.app_context():
        character = db.session.get(Character, 1)
        character.owner_username, character.url_name = 'map2', 'player'
        db.session.commit()
    assert clients[1].get('/characters/1/pets/add').status_code == 200
    result = clients[1].post('/characters/1/pets/add', data=dict(template='Custom', name='Test pet'))
    assert result.status_code == 302
    path = result.location
    assert 'Delete pet' in clients[1].get(path).text
    assert clients[3].post(path + '/delete').status_code == 403
    with app.app_context():
        db.session.get(Party, 1).members = '[]'
        db.session.commit()
    assert clients[1].get('/characters/1/pets/add').status_code == 403
    assert clients[1].post(path + '/delete').status_code == 403
    with app.app_context():
        db.session.get(Party, 1).members = '[1]'
        db.session.commit()
    assert clients[1].post(path + '/delete').status_code == 302


def test_board_live_portraits_follow_sheets_without_exposing_unplaced_monsters(shared):
    app, clients, _ = shared
    cid = summon(clients)
    hidden = summon(clients)
    with app.app_context():
        db.session.get(Character, 1).image_url = 'beast/beast1.png'
        pet = Companion(kind='pet', character_id=1, name='No stats', image_url='beast/beast2.png')
        db.session.add(pet)
        db.session.flush()
        pet_id = pet.id
        # Legacy linked tokens may be locked and share the same old image.
        db.session.add(
            PartyMap(
                party_id=1,
                drawing={
                    'elements': [
                        {'id': 'actor-1-copy', 'type': 'image', 'fileId': 'old', 'locked': True},
                        {'id': f'actor-companion-{cid}-copy', 'type': 'image', 'fileId': 'old'},
                        {'id': f'actor-companion-{pet_id}-copy', 'type': 'image', 'fileId': 'old'},
                        {'id': 'map-image', 'type': 'image', 'fileId': 'old'},
                    ],
                    'files': {},
                },
            )
        )
        db.session.commit()
    path = '/party/1/shared-map/portraits'
    before = clients[1].get(URL).json
    assert (
        clients[1].post(f'/companions/{cid}/portrait', data={'selected-portrait': 'beast/beast3.png'}).status_code
        == 200
    )
    with app.app_context():
        db.session.get(Character, 1).image_url = 'beast/beast4.png'
        db.session.commit()
    for user in (1, 2):
        response = clients[user].get(path)
        assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
        portraits = {actor['id']: actor for actor in response.json['portraits']}
        assert set(portraits) == {'1', f'companion:{cid}', f'companion:{pet_id}'}
        assert 'beast/beast4.png?v=' in portraits['1']['portrait']
        assert 'beast/beast3.png?v=' in portraits[f'companion:{cid}']['portrait']
        assert 'beast/beast2.png?v=' in portraits[f'companion:{pet_id}']['portrait']
        assert portraits[f'companion:{cid}']['name'] == ('Creeping Vines' if user == 1 else '')
        assert all('stats' not in actor for actor in portraits.values()) and f'companion:{hidden}' not in portraits
    assert clients[1].get(URL).json == before
    for user in (3, 4):
        assert clients[user].get(path).status_code == 403
    with app.app_context():
        db.session.get(Party, 1).members = '[]'
        db.session.commit()
    assert clients[2].get(path).status_code == 403
    assert not any(a['id'] == '1' for a in clients[1].get(path).json['portraits'])


def test_board_roll_actors_are_owned_and_monster_actions_follow_stats(shared):
    app, clients, _ = shared
    cid = summon(clients)
    with app.app_context():
        c = db.session.get(Companion, cid)
        c.attack = 'claws (d6+d6), bite (d8)'
        c.strength = 7
        db.session.commit()
    path = '/party/1/shared-map/roll-actors'
    actors = clients[1].get(path).json['actors']
    # The Warden's monsters, then the party's characters, which the Warden edits but doesn't roll for (#375).
    assert [(a['id'], a['kind']) for a in actors] == [(f'companion:{cid}', 'monster'), ('1', 'character')]
    assert actors[0]['damage'] == ['d6+d6', 'd8'] and actors[0]['stats']['strength'] == 7
    player = clients[2].get(path).json['actors']
    assert [(a['id'], a['name'], a['kind']) for a in player] == [('1', 'Player', 'character')]
    for user in (3, 4):
        assert clients[user].get(path).status_code == 403
    for user in (1, 2):
        page = clients[user].get('/party/1/shared-map').text
        assert 'id="board-rolls"' in page and 'id="board-roll-actions"' in page
        assert 'src/js/warden_dice.js' not in page
        assert 'id="warden-dice-button"' not in page and 'id="board-dice"' not in page
    with app.app_context():
        db.session.get(Party, 1).members = '[]'
        db.session.commit()
    assert clients[2].get(path).status_code == 403


def test_board_player_rolls_are_attributed_and_public_with_server_side_ownership(shared, monkeypatch):
    app, clients, sockets = shared
    monkeypatch.setattr('secrets.randbelow', lambda side: 3)
    path = '/party/1/shared-map/roll'
    data = {'character_id': 1, 'dice': 'd8'}
    result = clients[2].post(path, data=data)
    assert result.status_code == 200 and result.json['values'] == [4]
    with app.app_context():
        saved = PartyRoll.query.one()
        assert saved.character_name == 'Player' and saved.private_user_id is None
    assert clients[1].post(path, data=data).status_code == 200  # The Warden rolls its quick rolls (#543).
    assert clients[4].post(path, data=data).status_code == 403
    cid = summon(clients)
    assert clients[1].post(path, data=dict(data, companion_id=cid)).status_code == 400
    assert clients[2].post(path, data=dict(companion_id=cid, dice='d8')).status_code == 403
    with app.app_context():
        db.session.get(Party, 1).members = '[]'
        db.session.commit()
    assert clients[2].post(path, data=data).status_code == 403


def test_combined_actor_state_keeps_viewer_permissions_and_private_fields(shared):
    app, clients, _ = shared
    cid = summon(clients)
    with app.app_context():
        db.session.get(Companion, cid).notes = 'PRIVATE MONSTER NOTES'
        db.session.get(Character, 1).notes = 'PRIVATE CHARACTER NOTES'
        db.session.commit()
    base = '/party/1/shared-map'
    for user in (1, 2):
        response = clients[user].get(base + '/actors')
        assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
        assert response.json == {
            'stats': clients[user].get(base + '/stats').json['actors'],
            'portraits': clients[user].get(base + '/portraits').json['portraits'],
            'rollActors': clients[user].get(base + '/roll-actors').json['actors'],
        }
        assert 'PRIVATE' not in response.text
    player = clients[2].get(base + '/actors').json
    assert not any(actor['kind'] == 'monster' for actor in player['stats'])
    assert all(actor['kind'] == 'character' for actor in player['rollActors'])
    assert player['portraits'] == []
    for user in (3, 4):
        assert clients[user].get(base + '/actors').status_code == 403
    with app.app_context():
        db.session.get(Party, 1).members = '[]'
        db.session.commit()
    assert clients[2].get(base + '/actors').status_code == 403


def test_localized_bestiary_translates_text_and_keeps_portraits(shared):
    from flask_babel import force_locale
    from app.lib.monsters import localized_monster_catalog, new_monster

    app, _, _ = shared
    english = monster_catalog()
    with app.test_request_context('/'), force_locale('es'):
        catalog = localized_monster_catalog()
        acolyte = catalog['acolyte']
        assert acolyte['name'] == 'Acólito'
        assert acolyte['attack'] == 'daga ceremonial (d6)'
        assert acolyte['labels']['hp'] == 'PG'
        assert set(catalog) == set(english)
        for key, template in catalog.items():
            assert template['image_url'] == english[key]['image_url']
        monster = new_monster(None, catalog['acolyte'])
        assert monster.image_url == english['acolyte']['image_url']


def test_the_bestiary_is_kept_for_each_language_and_whoever_asks_for_it_may_change_theirs(shared):
    from flask_babel import force_locale
    from app.lib.monsters import localized_monster_catalog

    app, _, _ = shared
    with app.test_request_context('/'):
        with force_locale('es'):
            mine = localized_monster_catalog()
            mine['acolyte']['name'] = 'Hermana Inés'
            del mine['wolf']
            theirs = localized_monster_catalog()
            assert theirs['acolyte']['name'] == 'Acólito' and 'wolf' in theirs
        with force_locale('en'):
            assert localized_monster_catalog()['acolyte']['name'] == 'Acolyte'
        kettlewright, other = localized_monster_catalog(), localized_monster_catalog('oozejar')
        assert kettlewright['wolf']['image_url'] != other['wolf']['image_url']


def test_several_of_one_monster_are_numbered_after_the_party_s_own(shared):
    """#375: Goblin 1, Goblin 2… so tokens, rolls and HP can be told apart."""
    app, clients, _ = shared
    names = lambda: [c.name for c in Companion.query.filter_by(party_id=1, kind='monster').order_by(Companion.id)]
    form = {
        'template': ['wolf', 'creeping-vines'],
        'quantity_wolf': '2',
        'quantity_creeping-vines': '1',
        'number_monsters': 'on',
    }
    assert clients[1].post('/parties/1/monsters', data=form).status_code == 302
    with app.app_context():
        assert names() == ['Wolf 1', 'Wolf 2', 'Creeping Vines']
    # Numbering goes on from the party's numbered ones, even for a single new Wolf.
    assert clients[1].post('/parties/1/monsters', data={'template': 'wolf', 'number_monsters': 'on'}).status_code == 302
    assert clients[1].post('/parties/1/monsters', data={'template': 'wolf', 'quantity_wolf': '2'}).status_code == 302
    with app.app_context():
        assert names()[3:] == ['Wolf 3', 'Wolf', 'Wolf']


def test_the_board_s_token_panel_saves_hp_and_conditions_live(shared):
    """#375: the roller is the selected token's panel; a monster's HP reaches every viewer at once."""
    app, clients, sockets = shared
    cid = summon(clients)
    path = '/party/1/shared-map/roll-actors'
    monster = clients[1].get(path).json['actors'][0]
    assert monster['hp'][0] == monster['hp'][1] > 0 and monster['statUrl'] == f'/companions/{cid}/stat'
    assert monster['sheetUrl'] == f'/companions/{cid}' and 'conditions' not in monster
    character = clients[2].get(path).json['actors'][0]
    assert character['conditions'] == {'deprived': False, 'panicked': False}
    for socket in sockets.values():
        socket.get_received()
    assert clients[1].post(monster['statUrl'], data={'stat': 'hp', 'value': '0'}).status_code == 204
    assert any(e['name'] == 'party_actors_changed' for e in sockets[2].get_received())
    assert sockets[3].get_received() == sockets[4].get_received() == []
    assert clients[1].get(path).json['actors'][0]['hp'][0] == 0
    stats = {a['id']: a for a in clients[1].get('/party/1/shared-map/stats').json['actors']}
    assert stats[f'companion:{cid}']['stats']['hp'][0] == 0
    # A player changes their own character only; the Warden's monster stays the Warden's.
    assert clients[2].post(monster['statUrl'], data={'stat': 'hp', 'value': '1'}).status_code == 403
    assert clients[2].post(character['statUrl'], data={'stat': 'deprived', 'value': '1'}).status_code == 204
    assert clients[2].get(path).json['actors'][0]['conditions']['deprived'] is True
    assert clients[4].post(character['statUrl'], data={'stat': 'hp', 'value': '1'}).status_code == 403
    # The Warden changes a player's HP, attributes and conditions from the same panel.
    with app.app_context():
        db.session.get(Character, 1).strength, db.session.get(Character, 1).strength_max = 8, 10
        db.session.commit()
    character = clients[2].get(path).json['actors'][0]
    warden = next(a for a in clients[1].get(path).json['actors'] if a['kind'] == 'character')
    assert warden['statUrl'] == character['statUrl'] and set(warden['attributes']) == {
        'strength',
        'dexterity',
        'willpower',
    }
    strength = warden['attributes']['strength']
    assert strength == [8, 10] and character['attributes']['strength'] == strength
    for stat, value in (('hp', 0), ('strength', strength[1] - 1), ('panicked', 1), ('deprived', 0)):
        assert clients[1].post(warden['statUrl'], data={'stat': stat, 'value': str(value)}).status_code == 204
    assert (
        clients[1].post(warden['statUrl'], data={'stat': 'strength', 'value': str(strength[1] + 1)}).status_code == 400
    )
    player = clients[2].get(path).json['actors'][0]
    assert player['hp'][0] == 0 and player['attributes']['strength'] == [strength[1] - 1, strength[1]]
    assert player['conditions'] == {'deprived': False, 'panicked': True}
    for user in (1, 2):
        assert 'id="board-roll-token"' in clients[user].get('/party/1/shared-map').text


def test_the_portrait_picker_offers_each_picture_once():
    """#538: humanoid/humanoidN.png is portraitN.webp again. The picker shows each once, and a character with either
    path still has a valid portrait."""
    from PIL import Image, ImageChops
    from app.lib.data import DUPLICATE_PORTRAITS, load_images, portrait_groups

    folder = Path('app/static/images/portraits')
    images = load_images(include_categories=True)
    offered = [image for _, group in portrait_groups(images) for image in group]
    assert not DUPLICATE_PORTRAITS & set(offered) and len(offered) == len(set(offered))
    assert DUPLICATE_PORTRAITS <= set(images)  # Still valid portraits for characters that have them.
    assert sorted(path.name for path in (folder / 'humanoid').iterdir()) == sorted(
        f'humanoid{n}.png' for n in range(70)
    )  # The list covers the whole folder, and no more.

    def flat(name):  # As the picker shows it: over white, small.
        image = Image.open(folder / name).convert('RGBA').resize((32, 32))
        background = Image.new('RGBA', image.size, 'white')
        background.alpha_composite(image)
        return background.convert('L')

    same = lambda a, b: ImageChops.difference(flat(a), flat(b)).getextrema()[1] < 128
    assert all(same(f'portrait{n}.webp', f'humanoid/humanoid{n}.png') for n in range(1, 70))
    assert same('default-portrait.webp', 'humanoid/humanoid0.png')
    assert not same('green/green1.png', 'green/green2.png')  # Look-alikes with another expression: both offered.


def test_illustrated_bestiary_tokens_fill_their_circle():
    """#535: no token has black padding between its drawing and its round edge."""
    from PIL import Image

    folder = Path('app/static/images/portraits/oozejar')
    padded = []
    for path in sorted(folder.glob('*.webp')):
        image = Image.open(path).convert('RGBA')
        pixels, (width, height) = image.load(), image.size
        for line in (0, 4, width - 1, width - 5):  # Columns near each side, within the round mask.
            inside = [pixels[line, y] for y in range(height) if pixels[line, y][3] > 0]
            if inside and sum(sum(p[:3]) <= 24 for p in inside) >= len(inside) / 2:
                padded.append(path.stem)
                break
        else:
            for line in (0, 4, height - 1, height - 5):
                inside = [pixels[x, line] for x in range(width) if pixels[x, line][3] > 0]
                if inside and sum(sum(p[:3]) <= 24 for p in inside) >= len(inside) / 2:
                    padded.append(path.stem)
                    break
    assert padded == []


def test_a_character_s_quick_damage_rolls_are_its_weapons(app):
    """#532: the whiteboard's quick rolls for a player's character: each item with a damage die in its main inventory;
    while Panicked, each rolls the weak die (a d4), as on the sheet."""
    import json
    from app.blueprints.party.board import character_weapons
    from app.models import Character

    items = [
        {'name': 'Sword', 'tags': ['d8'], 'location': 0},
        {'name': 'Greataxe', 'tags': ['bulky', 'd10 + d10'], 'location': 0},
        {'name': 'Spare dagger', 'tags': ['d6'], 'location': 1},
        {'name': 'Rope', 'tags': [], 'location': 0},
    ]
    with app.app_context():
        ada = Character(name='Ada', items=json.dumps(items), panicked=False, deprived=False, dead=False)
        assert character_weapons(ada) == [{'name': 'Sword', 'dice': 'd8'}, {'name': 'Greataxe', 'dice': 'd10+d10'}]
        ada.panicked = True
        assert [weapon['dice'] for weapon in character_weapons(ada)] == ['d4', 'd4']
