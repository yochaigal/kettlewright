"""The campaign lobby's Contents: every module's jobs, maps, items, monsters and backgrounds, in tabs, each with its
module, and New for each in the module the Warden chooses."""

import pytest

from app.lib.campaign_backgrounds import background_template, parse_background_text
from app.lib.module_items import items_from_markdown
from app.models import db, Campaign, Module
from tests.helpers import login
from tests.unit.test_campaigns import setup  # noqa: F401

BACKGROUNDS = parse_background_text(background_template(), 'background')  # Tidewatcher, as New background starts.
MONSTER = {'name': 'Bog Wight', 'hp': 4, 'str': 12, 'dex': 10, 'wil': 8, 'attack': 'claws (d6)'}


@pytest.fixture
def warden(setup):  # noqa: F811
    """Campaign 1 with two modules: Twin Lakes has two items, a monster and a background; Bog has an item. Another
    user's campaign 2 has a module too."""
    app, client = setup
    with app.app_context():
        db.session.add_all(
            [
                Module(
                    id=1,
                    campaign_id=1,
                    title='Twin Lakes',
                    items=items_from_markdown('### Moon Cloth [petty]\nVery warm.\n\n### Lantern\nBright.\n'),
                    monsters={'Bog Wight': MONSTER},
                    backgrounds=BACKGROUNDS,
                ),
                Module(id=2, campaign_id=1, title='Bog', items=items_from_markdown('### Lantern\nDim.\n')),
                Campaign(id=2, owner_id=4, name='Not yours'),
                Module(id=3, campaign_id=2, title='Elsewhere'),
            ]
        )
        db.session.commit()
    return app, client


def panel(page, key):
    start = page.index(f'id="{key}" role="tabpanel"')
    return page[
        start : page.index('role="tabpanel"', start + 30) if key != 'backgrounds' else page.index('</section>', start)
    ]


def test_contents_lists_every_modules_parts_in_tabs_with_their_module(warden):
    app, client = warden
    page = client.get('/campaigns/1/').get_data(as_text=True)
    tabs = page[page.index('class="kw-tabs contents-tabs"') : page.index('id="jobs" role="tabpanel"')]
    assert [key for key in ('jobs', 'maps', 'items', 'monsters', 'backgrounds') if f'aria-controls="{key}"' in tabs]
    assert (
        tabs.index('aria-controls="jobs"')
        < tabs.index('aria-controls="items"')
        < tabs.index('aria-controls="backgrounds"')
    )
    assert '<small class="contents-count">3</small>' in tabs  # Items: two in Twin Lakes, one in Bog.
    items = panel(page, 'items')
    # By name, then module: both Lanterns, each with its own module and links.
    assert items.index('data-module="2"') < items.index('data-module="1"') < items.index('Moon Cloth')
    assert 'module/2/' not in items and '/campaigns/1/modules/2/item?name=Lantern&amp;next=campaign' in items
    assert '/campaigns/1/modules/1/item?name=Lantern&amp;next=campaign' in items and 'Bog' in items
    assert 'data-send-action="/campaigns/1/modules/2/item/send"' in items
    dialog = items[items.index('id="item-send-dialog"') :]
    assert 'name="next" value="campaign"' in dialog
    monsters = panel(page, 'monsters')
    assert 'Bog Wight' in monsters and 'id="monster-bog-wight-1"' in monsters and 'Add to Party 1' in monsters
    backgrounds = panel(page, 'backgrounds')
    assert (
        'Tidewatcher' in backgrounds
        and 'href="/campaigns/1/modules/1/background?name=Tidewatcher&amp;next=campaign"' in backgrounds
    )
    assert 'action="/campaigns/1/modules/1/background?name=Tidewatcher&amp;next=campaign"' in backgrounds
    # Two modules: a filter, and New asks which module.
    assert 'data-contents-filter' in page
    new = items[items.index('class="contents-new"') :]
    assert 'action="/campaigns/1/new/item"' in new and 'required' in new and '<option value="">' in new
    assert 'Elsewhere' not in page


def test_with_one_module_new_goes_straight_to_it_and_with_none_only_jobs_and_maps_can_start(warden):
    app, client = warden
    with app.app_context():
        db.session.delete(db.session.get(Module, 2))
        db.session.commit()
    page = client.get('/campaigns/1/').get_data(as_text=True)
    assert 'data-contents-filter' not in page and 'class="contents-new"' not in page
    assert 'href="/campaigns/1/new/monster?module_id=1"' in page
    with app.app_context():
        db.session.delete(db.session.get(Module, 1))
        db.session.commit()
    page = client.get('/campaigns/1/').get_data(as_text=True)
    assert 'href="/campaigns/1/job"' in page and 'href="/materials/generate?module_id=c1"' in page
    assert '/new/item' not in page and '/new/background' not in page
    assert panel(page, 'items').count('href="#modules"') == 1  # Add an adventure first.


def test_new_opens_the_editor_in_the_chosen_module(warden):
    app, client = warden
    for kind, target in (
        ('item', '/campaigns/1/modules/2/item?next=campaign'),
        ('monster', '/campaigns/1/modules/2/monster?next=campaign'),
        ('background', '/campaigns/1/modules/2/background?next=campaign'),
        ('job', '/campaigns/1/job?module_id=2'),
        ('map', '/materials/generate?module_id=2'),
    ):
        response = client.get(f'/campaigns/1/new/{kind}?module_id=2')
        assert response.status_code == 302 and response.location == target
    assert client.get('/campaigns/1/new/item').status_code == 400  # No module chosen.
    assert client.get('/campaigns/1/new/item?module_id=3').status_code == 404  # Another campaign's module.
    assert client.get('/campaigns/1/new/article?module_id=2').status_code == 404
    login(client, 4)
    assert client.get('/campaigns/1/new/item?module_id=2').status_code in (403, 404)
    assert client.get('/campaigns/1/').status_code in (403, 404)


def test_editors_opened_from_contents_return_to_its_tab(warden):
    app, client = warden
    editor = client.get('/campaigns/1/modules/2/item?next=campaign').get_data(as_text=True)
    assert 'href="/campaigns/1/#items">← Secret campaign</a>' in editor and 'name="next" value="campaign"' in editor
    saved = client.post(
        '/campaigns/1/modules/2/item',
        data={'action': 'save', 'next': 'campaign', 'text': '### Rope\nFifty feet.\n', 'version': '1'},
    )
    assert saved.status_code == 302 and saved.location == '/campaigns/1/#items'
    saved = client.post(
        '/campaigns/1/modules/1/monster',
        data={
            'action': 'save',
            'next': 'campaign',
            'text': '### Eel\n3 HP, 8 STR, 14 DEX, 6 WIL, bite (d6)\n',
            'version': '1',
        },
    )
    assert saved.status_code == 302 and saved.location == '/campaigns/1/#monsters'
    background = client.get('/campaigns/1/modules/1/background?next=campaign').get_data(as_text=True)
    assert 'href="/campaigns/1/#backgrounds">← Secret campaign</a>' in background
    removed = client.post(
        '/campaigns/1/modules/1/background?name=Tidewatcher&next=campaign', data={'action': 'remove', 'version': '2'}
    )
    assert removed.status_code == 302 and removed.location == '/campaigns/1/#backgrounds'
    sent = client.post(
        '/campaigns/1/modules/2/item/send', data={'name': 'Lantern', 'to': 'party:1:0', 'next': 'campaign'}
    )
    assert sent.status_code == 302 and sent.location == '/campaigns/1/#items'
    with app.app_context():
        assert 'Rope' in db.session.get(Module, 2).items and 'Eel' in db.session.get(Module, 1).monsters
        assert not db.session.get(Module, 1).backgrounds
    # From the module's page, as before.
    assert (
        client.get('/campaigns/1/modules/1/background')
        .get_data(as_text=True)
        .count('href="/campaigns/1/modules/1/#backgrounds"')
        == 2
    )


def test_the_warden_reads_adventure_not_module(warden):
    """What the code calls a module, the pages call an adventure: no visible text says module (file names such as
    module.md and the type: Module of the module format aside)."""
    import re

    app, client = warden
    for url in (
        '/campaigns/1/',
        '/campaigns/1/modules/1/',
        '/campaigns/1/modules/1/wiki/',
        '/campaigns/1/modules/1/item?next=campaign',
        '/campaigns/1/modules/1/background',
        '/materials/import-archive?module_id=1',
        '/campaigns/',
    ):
        page = client.get(url).get_data(as_text=True)
        page = re.sub(r'<(script|style|template|code)\b.*?</\1>', ' ', page, flags=re.S)  # Code: file formats.
        text = re.sub(r'<[^>]+>', ' ', page)
        assert not re.findall(r'\bmodules?\b(?!\.md)', text, re.I), url
