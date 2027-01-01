"""Reading a campaign built from several modules: the wiki by module (#566), the modules' monsters (#567), its cards'
links (#570) and its cover (#569)."""

import re

from app.models import Campaign, Companion, ContentEntry, Module, Party, PointcrawlMap, db
from tests.unit.test_modules import add, home, user  # noqa: F401  (fixture)


def party(app, party_id=3, name='The Lamplighters'):
    with app.app_context():
        db.session.add(
            Party(
                id=party_id,
                owner=1,
                owner_username='warden',
                name=name,
                party_url=f'party{party_id}',
                campaign_id=7,
                members='[]',
                items='[]',
                containers='[{"id":0,"name":"Main","slots":10}]',
            )
        )
        db.session.commit()


def module_id(app, slug):
    with app.app_context():
        return Module.query.filter_by(campaign_id=7, slug=slug).one().id


def test_a_campaign_wiki_keeps_each_modules_articles_together(user):
    app, client = user
    assert add(client, 'cas-1').status_code == 302
    one = client.get('/campaigns/7/wiki/').get_data(as_text=True)
    assert 'wiki-module-section' not in one and 'wiki-module-branch' not in one  # One module: as it was.
    assert add(client, 'cas-3').status_code == 302
    page = client.get('/campaigns/7/wiki/').get_data(as_text=True)
    first, third = module_id(app, 'cas-1'), module_id(app, 'cas-3')
    # The home: a section per module, each with its own articles, opening the module's own wiki.
    sections = re.findall(r'<section class="wiki-related wiki-module-section">(.*?)</section>', page, re.S)
    assert len(sections) == 2
    assert 'CAS-1: Trouble in Twin Lakes' in sections[0] and f'/campaigns/7/modules/{first}/wiki/' in sections[0]
    assert 'CAS-3: The Feast of Tegny Wood' in sections[1] and f'/campaigns/7/modules/{third}/wiki/' in sections[1]
    with app.app_context():
        vuk = ContentEntry.query.filter_by(campaign_id=7, title='Vuk').one()
        assert 'Vuk' in sections[0] or vuk.parent is not None  # A top-level article, or under one.
    # The sidebar: a branch per module.
    assert page.count('wiki-module-branch') == 2
    # An article's place starts with its module.
    article = client.get(f'/campaigns/7/wiki/{vuk.id}/').get_data(as_text=True)
    crumbs = article[
        article.index('class="wiki-crumbs"') : article.index('</nav>', article.index('class="wiki-crumbs"'))
    ]
    assert f'href="/campaigns/7/modules/{first}/wiki/">CAS-1: Trouble in Twin Lakes</a>' in crumbs


def test_a_modules_monsters_are_found_on_import_and_a_party_gets_copies(user):
    """#567: importing a module keeps the stat blocks in its articles as the module's monsters, like its items; a
    party gets its own copies from its Add monsters."""
    app, client = user
    party(app)
    assert add(client, 'cas-2').status_code == 302
    olms = module_id(app, 'cas-2')
    with app.app_context():
        stored = db.session.get(Module, olms).monsters
        assert set(stored) == {'High Lector Geteli', 'Blood Olm', 'Olm', 'Jhel-Fries'}
        assert stored['Blood Olm']['source'] == 'NPC Stats' and stored['Blood Olm']['attack'] == 'claws (d8+d8)'
        # The attack ends at its sentence; the rest is a note.
        assert stored['High Lector Geteli']['attack'] == 'sharpened piton (d6)'
        assert stored['High Lector Geteli']['notes'].startswith('A lanky, haughty Scrivener')
    page = client.get(f'/campaigns/7/modules/{olms}/').get_data(as_text=True)
    section = page[page.index('id="monsters"') : page.index('</section>', page.index('id="monsters"'))]
    for name in stored:
        assert f'<strong class="module-item-name">{name}</strong>' in section
    assert (
        f'/campaigns/7/modules/{olms}/monster"' in section
        and f'/campaigns/7/modules/{olms}/monster?name=Blood+Olm' in section
    )
    key = f'module-{olms}-blood-olm'
    assert f'/parties/3/monsters?add={key}' in section and 'Add to The Lamplighters' in section
    # The party's Add monsters opens with it chosen, under its module, beside the bestiary.
    picker = client.get(f'/parties/3/monsters?add={key}').get_data(as_text=True)
    assert 'campaignModal(true)' in picker and 'CAS-2: Rise of the Blood Olms' in picker
    assert re.search(rf'value="{key}" hidden\s+checked', picker)
    data = {'template': key, f'quantity_{key}': '2', 'number_monsters': 'on', 'monster_art': 'kettlewright'}
    assert client.post('/parties/3/monsters', data=data).status_code == 302
    with app.app_context():
        made = Companion.query.filter_by(party_id=3, kind='monster').order_by(Companion.id).all()
        assert [c.name for c in made] == ['Blood Olm 1', 'Blood Olm 2']
        assert (made[0].hp, made[0].strength, made[0].dexterity, made[0].willpower) == (8, 14, 11, 4)
        assert made[0].attack == 'claws (d8+d8)' and 'heat signature' in made[0].notes
    # The module wiki lists them, like its items.
    wiki = client.get(f'/campaigns/7/modules/{olms}/wiki/').get_data(as_text=True)
    assert 'id="wiki-home-monsters"' in wiki and 'id="monster-blood-olm"' in wiki and 'wiki-monsters-nav' in wiki


def test_the_warden_writes_edits_and_removes_a_modules_monsters(user):
    app, client = user
    assert add(client, 'cas-3').status_code == 302
    tegny = module_id(app, 'cas-3')
    url = f'/campaigns/7/modules/{tegny}/monster'
    version = lambda: db.session.get(Module, tegny).version
    new = client.get(url).get_data(as_text=True)
    assert '### Bog Hag' in new and 'New monster' in new
    with app.app_context():
        v = version()
    text = '### Marsh Wight\n5 HP, 1 Armor, 12 STR, 8 DEX, 14 WIL, cold grip (d6)\n- Hates fire.\n'
    assert client.post(url, data={'version': v, 'action': 'save', 'text': text}).status_code == 302
    with app.app_context():
        wight = db.session.get(Module, tegny).monsters['Marsh Wight']
        assert (wight['hp'], wight['armor'], wight['strength'], wight['attack'], wight['notes']) == (
            5,
            1,
            12,
            'cold grip (d6)',
            '- Hates fire.',
        )
        v = version()
    # Edit and rename; a found monster keeps where it came from.
    edit = client.get(url + '?name=Pixie').get_data(as_text=True)
    assert '### Pixie\n3 HP, 3 STR, 15 DEX, 13 WIL' in edit
    renamed = edit[edit.index('### Pixie') : edit.index('</textarea>')].replace('### Pixie', '### Wood Pixie')
    assert client.post(url, data={'version': v, 'action': 'save', 'name': 'Pixie', 'text': renamed}).status_code == 302
    with app.app_context():
        monsters = db.session.get(Module, tegny).monsters
        assert 'Pixie' not in monsters and monsters['Wood Pixie']['source'] == '4. Stone Circle'
        v = version()
    # A monster needs its stat line; a name already taken is refused.
    assert 'needs a stat line' in client.post(
        url, data={'version': v, 'action': 'save', 'text': '### Nothing\nJust words.'}
    ).get_data(as_text=True)
    taken = client.post(
        url, data={'version': v, 'action': 'save', 'text': text.replace('5 HP', '6 HP'), 'name': 'Wood Pixie'}
    )
    assert 'already has a monster named' in taken.get_data(as_text=True)
    assert client.post(url, data={'version': v, 'action': 'remove', 'name': 'Marsh Wight'}).status_code == 302
    with app.app_context():
        assert 'Marsh Wight' not in db.session.get(Module, tegny).monsters


def test_a_modules_monsters_export_and_import_again(user):
    import io
    import zipfile
    from app.lib.campaign_import import preview_archive

    app, client = user
    assert add(client, 'cas-4').status_code == 302
    manor = module_id(app, 'cas-4')
    archive = zipfile.ZipFile(io.BytesIO(client.get(f'/campaigns/7/modules/{manor}/export').data))
    exported = archive.read('monsters/monsters.md').decode()
    assert exported.startswith('---\nlayout: default\ntitle: "Monsters"\ntype: Monsters\n---\n### ')
    assert '### Creeper\n4 HP, 12 STR, 13 DEX, 5 WIL, tentacle vines (d6, blast)\n' in exported
    with app.app_context():
        payload = preview_archive(client.get(f'/campaigns/7/modules/{manor}/export').data, 1)
        assert payload['errors'] == [] and set(payload['monsters']) == set(db.session.get(Module, manor).monsters)


def test_a_monsters_file_imports_and_refuses_text_before_its_first_monster(user):
    from app.lib.campaign_import import preview_files

    app, _ = user
    module = '---\nlayout: default\ntitle: "Bog"\ntype: Module\n---\nA bog.\n'
    monsters = '---\nlayout: default\ntitle: "Bestiary"\ntype: Monsters\n---\n### Bog Hag\n7 HP, 1 Armor, 10 STR, 12 DEX, 15 WIL, claws (d6)\n- Sings.\n'
    with app.app_context():
        payload = preview_files([('module.md', module), ('monsters/bestiary.md', monsters)])
        assert payload['errors'] == [] and payload['monsters']['Bog Hag']['willpower'] == 15
        bad = preview_files(
            [('module.md', module), ('monsters/bestiary.md', monsters.replace('### Bog Hag', 'Intro\n### Bog Hag'))]
        )
        assert any('each monster starts with a ### heading' in error for error in bad['errors'])


def test_stat_blocks_in_headings_lists_and_an_npcs_own_article():
    from app.lib.module_monsters import stat_blocks

    body = """An elder witch of the forest.

9 HP, 11 STR, 14 DEX, 17 WIL

- Changes her form.

### Night Cat
_6 HP, 9 STR, 14 DEX, 5 WIL, claws (d6+d6)_
- Hunts in packs.

![The Stone Forest](https://example.com/forest.webp)

#### Its den
Bones.

### The road
No monster here; it costs 6 HP to cross, says nobody.

- **Bandit Leader:** 6 HP, 2 Armor, 13 STR, 14 DEX, 13 WIL, long sword (d10, bulky).
"""
    found = stat_blocks('Annafranax', body)
    assert [name for name, _, _ in found] == ['Annafranax', 'Night Cat', 'Bandit Leader']
    assert found[0][2].startswith('- Changes her form.') and 'Night Cat' not in found[0][2]
    assert found[1][1] == '6 HP, 9 STR, 14 DEX, 5 WIL, claws (d6+d6)' and '#### Its den' in found[1][2]
    assert 'forest.webp' not in found[1][2]  # A picture belongs to the article.


def test_a_campaign_card_opens_its_wiki_and_world_map(user):
    app, client = user
    page = client.get('/campaigns/?view=campaigns').get_data(as_text=True)
    # The World Map button is there before the campaign has one (#609): it shows how to get one.
    assert 'href="/campaigns/7/wiki/"' in page and 'href="/campaigns/7/world-map"' in page
    assert 'has no World Map yet' in client.get('/campaigns/7/world-map').get_data(as_text=True)
    assert add(client, 'cas-1').status_code == 302  # Its map becomes the World Map (#573).
    with app.app_context():
        from app.lib.campaigns import world_map

        entry_id = world_map(db.session.get(Campaign, 7)).entry_id
    assert client.get('/campaigns/7/world-map').location.endswith(f'/campaigns/7/wiki/{entry_id}/')


def test_the_campaign_page_opens_its_wiki_and_world_map(user):
    """The campaign page reads its campaign as its card does (#603): the wiki and the World Map."""
    app, client = user
    page = client.get('/campaigns/7/').get_data(as_text=True)
    header = page[page.index('lobby-header-actions') : page.index('</header>', page.index('lobby-header-actions'))]
    assert (
        'href="/campaigns/7/wiki/"' in header and 'href="/campaigns/7/world-map"' in header
    )  # Even without one (#609).


def test_a_cover_that_cannot_be_used_says_why(user):
    app, client = user
    with app.app_context():
        version = db.session.get(Campaign, 7).version
    response = client.post(
        '/campaigns/7/',
        data={'version': version, 'name': 'Renamed', 'image': 'data:image/png;base64,AAAA'},
        follow_redirects=True,
    )
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and 'The cover was not changed' in page
    with app.app_context():
        campaign = db.session.get(Campaign, 7)
        assert campaign.name == 'Renamed' and not campaign.image
    lobby = home(client)
    assert 'Shown on the campaign’s card and at the top of its wiki' in lobby


def test_a_cas_module_brings_its_map_with_a_point_on_each_room(user):
    """#573, #572: each bundled module has its map, a picture with numbered points that open their articles; the
    first becomes the campaign's World Map. CAS-4's rooms are articles of their own for it."""
    app, client = user
    expected = {
        'cas-1': ('Twin Lakes Map', 9),
        'cas-2': ('Blue Mouth Caves Map', 12),
        'cas-3': ('Tegny Wood Map', 9),
        'cas-4': ('Lockwood Manor Map', 18),
    }
    for slug in expected:
        assert add(client, slug).status_code == 302
    with app.app_context():
        for slug, (title, points) in expected.items():
            module = Module.query.filter_by(campaign_id=7, slug=slug).one()
            [pointcrawl] = [entry.pointcrawl for entry in module.entries if entry.pointcrawl is not None]
            assert pointcrawl.entry.title == title and pointcrawl.kind == 'image' and len(pointcrawl.nodes) == points
            [picture] = pointcrawl.drawing['elements']
            file = pointcrawl.drawing['files'][picture['fileId']]
            assert picture['type'] == 'image' and file['mimeType'] == 'image/webp'
            assert client.get(file['dataURL']).content_length == file['size']
            assert all(
                0 <= node.x <= picture['width'] and 0 <= node.y <= picture['height'] for node in pointcrawl.nodes
            )
        rooms = {
            node.number: node.entry.title
            for node in Module.query.filter_by(slug='cas-4').one().entries
            for node in ([] if node.pointcrawl is None else node.pointcrawl.nodes)
        }
        assert rooms[3] == '3a. Entry' and rooms[6] == '6. Workshop' and rooms[18] == '18. Private Chambers'
        workshop = ContentEntry.query.filter_by(campaign_id=7, title='6. Workshop').one()
        assert workshop.parent.title == 'The Mansion' and 'Key Syrup' in workshop.body
        # The first module's map is the World Map; the others' aren't.
        from app.lib.campaigns import world_map

        assert world_map(db.session.get(Campaign, 7)).entry.title == 'Twin Lakes Map'
        mansion = ContentEntry.query.filter_by(campaign_id=7, title='The Mansion').one()
        assert '[[6. Workshop]]' in mansion.body and '#### ' not in mansion.body
    assert '[[The Mansion|' not in ''.join(
        p.read_text(encoding='utf-8') for p in __import__('pathlib').Path('app/modules').rglob('*.md')
    )


def test_the_cas_modules_monsters_and_npcs_have_portraits_of_their_own(user):
    """#630: the modules' NPCs and monsters outside the bestiary all had the same generic portrait. Each has its own
    now, in either token art (Oozejar's has none for them), and the portrait files exist."""
    from pathlib import Path

    from app.lib.monsters import module_monster_portraits, monster_portrait

    app, client = user
    party(app)
    generic = 'monster/monster11.png'
    for path in module_monster_portraits().values():
        assert Path('app/static/images/portraits', path).is_file(), path
    for slug in ('cas-1', 'cas-2', 'cas-3', 'cas-4'):
        assert add(client, slug).status_code == 302
    picker = client.get('/parties/3/monsters').get_data(as_text=True)
    with app.app_context():
        for module in Module.query.filter_by(campaign_id=7):
            for name in module.monsters:
                portrait = monster_portrait(name)
                # The Olms keep the generic portrait (#630: "I don't mind the Blood Olms using that").
                assert (portrait == generic) == (name in {'Blood Olm', 'Olm'}), name
                if portrait in module_monster_portraits().values():  # not a bestiary monster: same in both arts
                    assert monster_portrait(name, 'oozejar') == portrait, name
    assert '/static/images/portraits/human-npcs-for-itmod/npc4.png' in picker  # High Lector Geteli
    assert '/static/images/portraits/human-npcs-for-itmod/npc10.png' in picker  # Jhel-Fries
