"""The party map is part of the party wiki (#476): its sidebar beside a big map, with Full screen."""

import re

import pytest
from sqlalchemy import event

from app.models import db, ContentEntry, PartyPresentation, PointcrawlMap
from tests.helpers import login
from tests.unit.test_campaigns import setup, create_map, create_entry, reveal, map_entry_id  # noqa: F401 (fixture)


def test_map_page_has_the_wiki_sidebar(setup):
    app, client = setup
    map_id, _ = create_map(client, title='Coast map')
    second_id, _ = create_map(client, title='Cave map')
    article = create_entry(client, title='Lighthouse')
    for entry_id in (map_entry_id(app, map_id), map_entry_id(app, second_id), article):
        reveal(client, entry_id)
    login(client, 2)  # A member.
    page = client.get(f'/party/1/map/{map_id}/').text
    assert 'id="wiki-sidebar"' in page and 'x-data="partyMap"' in page
    # Both maps are listed, this one marked; the revealed article is listed too.
    sidebar = page[page.index('id="wiki-sidebar"') : page.index('</aside>')]
    current = re.search(r'<a [^>]*aria-current="page"[^>]*>([^<]*)', sidebar)
    assert current and 'Coast map' in current.group(1)
    assert f'/party/1/map/{second_id}/' in page and f'/party/1/materials/{article}' in page
    assert 'Full screen' in page and 'allowfullscreen' in page
    # The wiki home keeps its own mark.
    home = client.get('/party/1/wiki/').text
    home_sidebar = home[home.index('id="wiki-sidebar"') : home.index('</aside>')]
    assert re.search(r'aria-current="page"[^>]*>[^<]*Party 1', home_sidebar) or 'aria-current="page"' in home_sidebar


def test_map_editor_has_full_screen(setup):
    app, client = setup
    map_id, _ = create_map(client)
    page = client.get(f'/maps/{map_id}/edit').text
    assert 'fullscreen()' in page and 'allowfullscreen' in page


@pytest.mark.parametrize(
    'user_id, page',
    [(1, '/maps/{}/edit'), (1, '/maps/{}/data'), (2, '/party/1/map/{}/'), (2, '/party/1/maps/{}/data')],
)
def test_a_map_asks_the_database_no_more_for_more_points(setup, user_id, page):
    app, client = setup
    for title in ('Mill', 'Weir'):
        create_entry(client, title=title)
    maps = [create_map(client, title=f'Map of {count}', nodes=count)[0] for count in (2, 14)]
    with app.app_context():
        for map_id in maps:  # Every point links to an article, and the party was shown all of them.
            pointcrawl = db.session.get(PointcrawlMap, map_id)
            entries = [node.entry for node in pointcrawl.nodes]
            for entry in entries:
                entry.body = 'By the [[Mill]], below the [[Weir]].'
            entries += [pointcrawl.entry, *(edge.entry for edge in pointcrawl.edges)]
            for entry in entries:
                db.session.add(PartyPresentation(entry=entry, party_id=1, title=entry.title, body=entry.body))
        for shown in PartyPresentation.query:
            shown.published = True
        db.session.commit()
        engine = db.engine
        mill = ContentEntry.query.filter_by(title='Mill').one().id
    login(client, user_id)

    def queries(map_id):
        statements = []
        count = lambda connection, cursor, statement, *rest: statements.append(statement)
        event.listen(engine, 'before_cursor_execute', count)
        try:
            response = client.get(page.format(map_id))
        finally:
            event.remove(engine, 'before_cursor_execute', count)
        assert response.status_code == 200
        if user_id == 1:  # The links still work, for each point.
            assert f'/materials/{mill}/edit' in response.text
        return len(statements)

    assert queries(maps[1]) == queries(maps[0])
