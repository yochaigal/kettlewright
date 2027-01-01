"""#655: the party's journal, a tab on the party page where its players and Warden write about its days. Only they read
it; an entry's writer changes it, its writer or the Warden takes it out; each tells of one of the party's days."""

import pytest

from app.lib import journal
from app.lib.campaign_parties import DEFAULT_CONTAINERS
from app.models import Character, JournalEntry, Party, User, db
from tests.helpers import login, party_page

HX = {'HX-Request': 'true'}


@pytest.fixture
def table(app_with_babel):
    """The Warden (1), ann (2) playing Ada, bob (3) playing Brann, and cara (4), who isn't in the party."""
    app = app_with_babel
    with app.app_context():
        db.session.add_all(
            [
                User(id=1, username='warden', email='w@example.com'),
                User(id=2, username='ann', email='a@example.com'),
                User(id=3, username='bob', email='b@example.com'),
                User(id=4, username='cara', email='c@example.com'),
            ]
        )
        db.session.add(
            Party(
                id=1,
                name='Twin Lakes',
                owner=1,
                owner_username='warden',
                party_url='twin-lakes',
                members='[1, 2]',
                items='[]',
                containers=DEFAULT_CONTAINERS,
                join_code='JOIN1',
            )
        )
        for id, name, owner, username in ((1, 'Ada', 2, 'ann'), (2, 'Brann', 3, 'bob')):
            db.session.add(
                Character(
                    id=id,
                    name=name,
                    background='Scout',
                    owner=owner,
                    owner_username=username,
                    url_name=name.lower(),
                    party_id=1,
                    items='[]',
                    containers='[]',
                )
            )
        db.session.commit()
    return app


def _clients(app):
    return [login(app.test_client(), user_id) for user_id in (1, 2, 3, 4)]


def _write(client, text='We crossed the ford.', voice='me', **fields):
    return client.post('/party/1/journal', data={'as': voice, 'day': '0', 'text': text, **fields}, headers=HX)


def _entries(app):
    with app.app_context():
        return [
            (e.user_id, e.character_id, e.character_name, e.day, e.title, e.text)
            for e in JournalEntry.query.order_by(JournalEntry.id)
        ]


def test_only_the_party_and_its_warden_have_the_journal(table):
    warden, ann, bob, cara = _clients(table)
    for client in (warden, ann, bob):
        page = party_page(client, '/users/warden/parties/twin-lakes/')
        assert 'id="journal-tab"' in page and 'id="party-journal"' in page
    page = party_page(cara, '/users/warden/parties/twin-lakes/')
    assert 'id="journal-tab"' not in page and 'id="party-journal"' not in page
    assert cara.get('/party/1/journal').status_code == 403
    assert _write(cara).status_code == 403
    assert _entries(table) == []


def test_the_journal_tab_knows_what_others_wrote_before_it_is_opened(table, monkeypatch):
    _, ann, bob, cara = _clients(table)
    _write(ann, 'We found the ferry.', 'c1')
    _write(bob, 'It had sunk.', 'c2')
    _write(ann, 'We swam.', 'c1')

    def told(client):
        page = client.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
        assert 'We swam' not in page  # It comes with the tab.
        return page[page.index('data-latest="') + 13 :].split('"', 1)[0]

    assert (told(ann), told(bob)) == ('[2]', '[3, 1]')
    with table.app_context():
        db.session.get(JournalEntry, 1).user_id = None  # Its writer's account is gone: still someone else's.
        db.session.commit()
    answer = ann.get('/party/1/journal/latest')
    assert answer.json == {'entries': [2, 1]} and answer.headers['Cache-Control'] == 'no-store'
    assert cara.get('/party/1/journal/latest').status_code == 403
    # Only those the tab opens on: reading it is what clears its mark.
    monkeypatch.setattr(journal, 'PAGE', 2)
    assert (told(ann), told(bob)) == ('[2]', '[3]')


def test_players_write_as_their_characters_or_themselves_and_the_warden_as_warden(table):
    warden, ann, bob, _ = _clients(table)
    page = party_page(ann, '/users/warden/parties/twin-lakes/')
    assert 'value="c1"' in page and 'value="me"' in page and 'value="c2"' not in page  # Not Brann: he's bob's.
    assert 'Write in the journal as Ada' in page

    response = _write(ann, 'Today we left the **ferry landing**.', 'c1', title='  Through   the swamp ')
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    shown = response.get_data(as_text=True)
    assert '<strong>ferry landing</strong>' in shown and 'Through the swamp' in shown and 'hx-swap-oob' in shown
    assert _write(ann, 'Out of character: next week?', 'me').status_code == 200
    assert _write(ann, 'As Brann?', 'c2').status_code == 400
    assert _write(ann, 'As nobody?', 'x').status_code == 400
    assert _write(warden, 'The swamp hides a shrine.', 'me').status_code == 200
    assert _write(warden, 'As Ada?', 'c1').status_code == 400
    assert _write(bob, '   ', 'c2').status_code == 400
    assert _write(bob, 'x' * 20001, 'c2').status_code == 400
    # Without htmx: back to the party page's Journal tab.
    response = bob.post('/party/1/journal', data={'as': 'c2', 'day': '0', 'text': 'Eel again.'})
    assert response.status_code == 302 and response.headers['Location'].endswith('/parties/twin-lakes/#journal')
    assert _entries(table) == [
        (2, 1, 'Ada', 0, 'Through the swamp', 'Today we left the **ferry landing**.'),
        (2, None, '', 0, '', 'Out of character: next week?'),
        (1, None, '', 0, '', 'The swamp hides a shrine.'),
        (3, 2, 'Brann', 0, '', 'Eel again.'),
    ]

    shown = bob.get('/party/1/journal').get_data(as_text=True)
    assert shown.index('Eel again.') < shown.index('The swamp hides') < shown.index('next week?')  # Newest first.
    assert shown.count('class="journal-entry"') == 4 and shown.count('out of character') == 1
    assert '>Warden</strong>' in shown and 'ann · ' in shown and shown.count('journal-tool') == 2  # Bob's own.
    assert shown.count('data-mine') == 1


def test_only_the_writer_edits_and_the_writer_or_the_warden_deletes(table):
    warden, ann, bob, cara = _clients(table)
    _write(ann, 'Ada writes.', 'c1')
    _write(bob, 'Brann writes.', 'c2')
    shown = warden.get('/party/1/journal').get_data(as_text=True)
    assert shown.count('journal-delete') == 2 and '/edit' not in shown  # The Warden deletes, never edits.

    for client in (warden, bob, cara):
        expected = 403
        assert client.get('/party/1/journal/1/edit').status_code == expected
        assert client.post('/party/1/journal/1/edit', data={'text': 'Changed'}).status_code == expected
    form = ann.get('/party/1/journal/1/edit?limit=40').get_data(as_text=True)
    assert 'Ada writes.' in form and 'name="day"' in form and 'name="limit" value="40"' in form
    response = ann.post(
        '/party/1/journal/1/edit', data={'text': 'Ada rewrites.', 'title': 'Ford', 'day': '-2', 'as': 'me'}, headers=HX
    )
    assert response.status_code == 200 and '· edited' in response.get_data(as_text=True)
    with table.app_context():
        entry = db.session.get(JournalEntry, 1)
        assert (entry.text, entry.title, entry.day, entry.character_name) == ('Ada rewrites.', 'Ford', -2, 'Ada')
        assert entry.edited_at is not None

    assert bob.post('/party/1/journal/1/delete').status_code == 403
    assert cara.post('/party/1/journal/2/delete').status_code == 403
    assert bob.post('/party/1/journal/2/delete', headers=HX).status_code == 200
    assert warden.post('/party/1/journal/1/delete', headers=HX).status_code == 200
    assert ann.post('/party/1/journal/1/delete').status_code == 404
    assert _entries(table) == []


def test_an_entry_tells_of_a_day_the_party_lived(table):
    warden, ann, _, _ = _clients(table)
    page = party_page(ann, '/users/warden/parties/twin-lakes/')
    days = page[page.index('id="journal-day"') : page.index('</select>', page.index('id="journal-day"'))]
    assert days.count('<option') == 8 and 'Market Day, 1 Mourning 7728 (today)' in days and 'value="other"' in days
    assert 'value="-1"' in days and 'value="-6"' in days and 'value="-7"' not in days

    assert _write(ann, 'Today.', 'c1').status_code == 200
    assert _write(ann, 'Yesterday.', 'c1', day='-1').status_code == 200
    other = {'day': 'other', 'other_year': '7728', 'other_month': '2', 'other_day': '11'}
    assert _write(ann, 'Whisper.', 'c1', **other).status_code == 200
    assert _write(ann, 'Bad month.', 'c1', **dict(other, other_month='13')).status_code == 400
    assert _write(ann, 'Bad year.', 'c1', **dict(other, other_year='x')).status_code == 400
    assert _write(ann, 'Bad day.', 'c1', day='x').status_code == 400
    assert _write(ann, 'Too early.', 'c1', day='-99999999').status_code == 400
    assert [e[3] for e in _entries(table)] == [0, -1, 34]

    shown = ann.get('/party/1/journal').get_data(as_text=True)
    assert shown.index('Bathing Day, 11 Silence 7728') < shown.index('Market Day, 1 Mourning 7728')
    assert shown.index('Market Day, 1 Mourning 7728') < shown.index('Resting Day, 24 Sunset 7727')
    assert '34 days earlier' in shown and 'is-today' in shown and 'Harvest season' in shown
    assert '/party/1/calendar?day=34#calendar-day' in shown

    # A day from the calendar page: the composer opens on it.
    page = party_page(ann, '/users/warden/parties/twin-lakes/?journal_day=-20')
    assert 'journal-composer" data-open' in page and '<option value="-20" selected>' in page


def test_a_day_count_and_no_calendar(table):
    warden, ann, _, _ = _clients(table)
    warden.post('/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'days'})
    assert _write(ann, 'Fifth.', 'c1', day='other', other_number='5').status_code == 200
    assert _write(ann, 'Zeroth.', 'c1', day='other', other_number='0').status_code == 400
    shown = ann.get('/party/1/journal').get_data(as_text=True)
    assert 'Day 5' in shown and 'season' not in shown

    warden.post('/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'off'})
    page = party_page(ann, '/users/warden/parties/twin-lakes/')
    assert 'id="journal-tab"' in page and 'name="day"' not in page
    assert _write(ann, 'No calendar.', 'c1', day='-3').status_code == 200  # The party's day, whatever is sent.
    assert ann.post('/party/1/journal/1/edit', data={'text': 'Fifth, still.'}).status_code == 302
    assert [e[3] for e in _entries(table)] == [4, 0]
    shown = ann.get('/party/1/journal').get_data(as_text=True)
    assert 'Day 5' not in shown and '/calendar' not in shown and shown.count('<section class="journal-day') == 1


def test_a_day_count_offers_no_day_before_day_1(table):
    warden, ann, _, _ = _clients(table)
    warden.post('/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'days'})

    def offered():
        with table.test_request_context():
            return [choice['label'] for choice in journal.day_choices(db.session.get(Party, 1))]

    assert offered() == ['Day 1']
    warden.post('/party/1/calendar', data={'action': 'set', 'number': '3'})
    assert offered() == ['Day 3', 'Day 2', 'Day 1']
    warden.post('/party/1/calendar', data={'action': 'set', 'number': '30'})
    assert offered() == ['Day 30', 'Day 29', 'Day 28', 'Day 27', 'Day 26', 'Day 25', 'Day 24']

    # A party the Vald calendar took back before its first day (#596): its own day, and an entry on such a day keeps it.
    with table.app_context():
        db.session.get(Party, 1).calendar_day = -3
        db.session.commit()
    assert offered() == ['Day -2']
    assert _write(ann, 'Long ago.', 'c1', day='-3').status_code == 200
    warden.post('/party/1/calendar', data={'action': 'set', 'number': '1'})
    assert '<option value="-3" selected>' in ann.get('/party/1/journal/1/edit').get_data(as_text=True)


def test_the_author_filter_and_older_entries(table):
    warden, ann, bob, _ = _clients(table)
    for n in range(21):
        _write(ann, f'Ada {n}.', 'c1')
    _write(bob, 'Brann.', 'c2')
    _write(warden, 'Warden.', 'me')
    shown = ann.get('/party/1/journal').get_data(as_text=True)
    assert shown.count('class="journal-entry"') == 20 and 'Older entries' in shown and 'limit=40' in shown
    assert '?by=c1' in shown and '?by=c2' in shown and '?by=u1' in shown
    shown = ann.get('/party/1/journal?limit=40').get_data(as_text=True)
    assert shown.count('class="journal-entry"') == 23 and 'Older entries' not in shown
    shown = ann.get('/party/1/journal?by=c2').get_data(as_text=True)
    assert shown.count('class="journal-entry"') == 1 and 'Brann.' in shown and 'name="by" value="c2"' in shown
    shown = ann.get('/party/1/journal?by=u1').get_data(as_text=True)
    assert shown.count('class="journal-entry"') == 1 and 'Warden.' in shown
    assert 'No entries by them yet.' in ann.get('/party/1/journal?by=c99').get_data(as_text=True)


def test_everyone_in_the_party_hears_of_a_change(table, monkeypatch):
    from app.blueprints.party import journal

    heard = []
    monkeypatch.setattr(journal, 'notify_journal_changed', lambda party: heard.append(party.id))
    _, ann, _, _ = _clients(table)
    _write(ann, 'Ada writes.', 'c1')
    ann.post('/party/1/journal/1/edit', data={'text': 'Ada rewrites.', 'day': '0'})
    ann.post('/party/1/journal/1/delete')
    assert heard == [1, 1, 1]


def test_the_calendar_page_lists_the_days_entries(table):
    _, ann, bob, _ = _clients(table)
    _write(ann, 'Today we left the ferry landing and crossed the swamp.', 'c1', title='Through the swamp')
    _write(bob, 'Eel again. ' * 30, 'c2')
    page = ann.get('/party/1/calendar?day=0').get_data(as_text=True)
    day = page[page.index('id="calendar-day"') :]
    assert 'Through the swamp' in day and 'Today we left the ferry landing' in day and 'Ada · ann' in day
    assert '/users/warden/parties/twin-lakes/#journal-entry-1' in day and 'Eel again. Eel again.' in day
    assert '?journal_day=0#journal' in day and 'is-journal' in page
    assert 'has-journal' in ann.get('/party/1/calendar?view=year&year=7728').get_data(as_text=True)
    empty = ann.get('/party/1/calendar?day=5').get_data(as_text=True)
    assert 'Nothing in the journal about this day yet.' in empty and 'journal_day=5' not in empty  # Still to come.
