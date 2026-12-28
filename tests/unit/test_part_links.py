"""#670: [[links]] to a module's items and monsters, on the Warden's pages."""

import pytest

from app.lib.article_references import private_reference_urls
from app.lib.campaign_import import preview_files
from app.lib.rich_content import render_content
from app.models import Campaign, ContentEntry, Module, Party, PartyPresentation, User, db
from tests.helpers import login

SIEVE = '/campaigns/1/modules/1/wiki/#item-mud-sieve'
OLM = '/campaigns/1/modules/1/wiki/#monster-blood-olm'


def item(name):
    return {name: {'name': name, 'tags': [], 'description': 'Old.'}}


def monster(name):
    return {name: {'hp': 8, 'armor': 0, 'STR': 14, 'DEX': 11, 'WIL': 4, 'attack': 'claws (d8)', 'notes': ''}}


@pytest.fixture
def caves(app_with_babel):
    """Campaign 1 (Warden: user 1) with two modules that hold items and monsters. User 2 plays in its party."""
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=i, username=f'user{i}') for i in (1, 2, 3)])
        campaign = Campaign(id=1, owner_id=1, name='Caves')
        db.session.add(campaign)
        db.session.add(
            Module(id=1, campaign=campaign, title='Blue Mouth', items=item('Mud Sieve'), monsters=monster('Blood Olm'))
        )
        db.session.add(Module(id=2, campaign=campaign, title='Homebrew', items=item('Mud Sieve') | item('Ágata’s Eye')))
        db.session.add(
            Party(
                id=1, owner=1, name='Party', campaign_id=1, owner_username='user1', party_url='party',
                members='[]', items='[]', containers='[]',
            )
        )  # fmt: skip
        db.session.commit()
    return app


def write(app, body, title='Room', category='note', module_id=1):
    with app.app_context():
        entry = ContentEntry(owner_id=1, campaign_id=1, module_id=module_id, title=title, category=category, body=body)
        db.session.add(entry)
        db.session.commit()
        return entry.id


def urls(app, entry_id):
    with app.test_request_context():
        return private_reference_urls(db.session.get(ContentEntry, entry_id))


def test_a_link_opens_the_item_or_monster(caves):
    entry_id = write(caves, '[[Mud Sieve]], [[blood olm|an olm]], [[Ágata’s Eye]] and [[Nothing]]', category='map_note')
    assert urls(caves, entry_id) == {
        'Mud Sieve': SIEVE,
        'blood olm': OLM,
        'Ágata’s Eye': '/campaigns/1/modules/2/wiki/#item-agatas-eye',
    }
    # Its own module's comes first.
    assert urls(caves, write(caves, '[[Mud Sieve]]', module_id=2)) == {
        'Mud Sieve': '/campaigns/1/modules/2/wiki/#item-mud-sieve'
    }
    # On the wiki pages and in the editor's preview too, and the card is there.
    client = login(caves.test_client(), 1)
    page = client.get(f'/campaigns/1/wiki/{entry_id}/').get_data(as_text=True)
    assert f'<a href="{SIEVE}"' in page and f'<a href="{OLM}"' in page and '>an olm</a>' in page
    assert f'<a href="{SIEVE}"' in client.get(f'/campaigns/1/modules/1/wiki/{entry_id}/').get_data(as_text=True)
    preview = client.post('/materials/reference-preview', data={'body': '[[Mud Sieve]] [[Nothing]]', 'campaign_id': 1})
    assert f'href="{SIEVE}"' in preview.json['html'] and preview.json['unresolved'] == ['Nothing']
    home = client.get('/campaigns/1/modules/1/wiki/').get_data(as_text=True)
    assert 'id="item-mud-sieve"' in home and 'id="monster-blood-olm"' in home


def test_an_article_of_the_same_title_comes_first(caves):
    article_id = write(caves, '## Habits', title='Blood Olm')
    entry_id = write(caves, '[[Blood Olm]] [[Blood Olm#Gone]] [[monster:Blood Olm]] [[item:Blood Olm]]')
    assert urls(caves, entry_id) == {'Blood Olm': f'/materials/{article_id}/edit', 'monster:Blood Olm': OLM}
    # The kind isn't part of what is read.
    with caves.app_context():
        assert str(render_content('[[monster:Blood Olm]]')).strip() == '<p>Blood Olm</p>'
        assert str(render_content('[[Item: a list]]')).strip() == '<p>Item: a list</p>'


def test_players_read_only_the_name(caves):
    entry_id = write(caves, 'Here lies the [[Mud Sieve]], and a [[monster:Blood Olm]].')
    with caves.app_context():
        entry = db.session.get(ContentEntry, entry_id)
        db.session.add(PartyPresentation(party_id=1, entry=entry, title=entry.title, body=entry.body, published=True))
        db.session.get(Party, 1).members = '[1]'
        from app.models import Character

        db.session.add(
            Character(id=1, owner=2, owner_username='user2', party_id=1, name='Ada', url_name='ada', background='Test')
        )
        db.session.commit()
    page = login(caves.test_client(), 2).get(f'/party/1/materials/{entry_id}')
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and 'Here lies the Mud Sieve, and a Blood Olm.' in html
    assert '/modules/1/wiki' not in html


def test_the_editor_lists_items_and_monsters(caves):
    write(caves, '', title='Blood Olm')
    client = login(caves.test_client(), 1)
    parts = client.get('/materials/reference-catalog?campaign_id=1').json['parts']
    assert parts == [
        {
            'kind': 'monster',
            'title': 'Blood Olm',
            'detail': 'Monster · Blue Mouth',
            'target': 'monster:Blood Olm|Blood Olm',
        },
        {'kind': 'item', 'title': 'Mud Sieve', 'detail': 'Item', 'target': 'Mud Sieve'},  # In both modules.
        {'kind': 'item', 'title': 'Ágata’s Eye', 'detail': 'Item · Homebrew', 'target': 'Ágata’s Eye'},
    ]
    assert client.get('/materials/reference-catalog').json['parts'] == []
    assert login(caves.test_client(), 3).get('/materials/reference-catalog?campaign_id=1').status_code in (403, 404)


def test_an_import_doesnt_warn_about_links_to_its_items(app_with_babel):
    front = '---\nlayout: default\ntitle: "{}"\ntype: {}\n---\n'
    with app_with_babel.app_context():
        payload = preview_files(
            [
                ('module.md', front.format('Caves', 'Module')),
                ('articles/room.md', front.format('Room', 'Note') + '[[Mud Sieve]] [[item:Mud Sieve]] [[Nothing]]'),
                ('items/relics.md', front.format('Relics', 'Items') + '### Mud Sieve [petty]\nOld.\n'),
            ]
        )
    assert payload['errors'] == []
    assert [warning for warning in payload['warnings'] if 'unresolved' in warning] == [
        'articles/room.md: unresolved article link "Nothing"; it will remain plain text.'
    ]
