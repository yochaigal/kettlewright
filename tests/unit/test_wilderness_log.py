"""Wilderness actions record who did what in the party's roll history (#305, #306)."""

import json
from unittest.mock import patch

import pytest

from app.models import Character, Party, PartyRoll, User, db
from tests.helpers import party_page

CONTAINERS = '[{"id":0,"name":"Main","slots":10}]'
ACTION = '/party/1/wilderness'


@pytest.fixture
def party(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add_all(User(id=i, username=f'user{i}') for i in range(1, 4))
        db.session.add(
            Party(
                id=1,
                owner=1,
                owner_username='user1',
                name='Party',
                party_url='party',
                members='[1, 2]',
                subowners='[]',
                items='[]',
                containers=CONTAINERS,
            )
        )
        for i, name in ((1, 'Aldous'), (2, 'Wren')):
            db.session.add(
                Character(
                    id=i,
                    owner=i + 1,
                    owner_username=f'user{i + 1}',
                    name=name,
                    url_name=f'hero{i}',
                    background='Test',
                    party_id=1,
                    items='[]',
                    containers=CONTAINERS,
                    hp=3,
                    hp_max=6,
                )
            )
        db.session.commit()
    clients = {}
    for i in range(1, 4):
        clients[i] = app.test_client()
        with clients[i].session_transaction() as session:
            session['_user_id'] = str(i)
            session['_fresh'] = True
    return app, clients


def act(clients, action, version=0, **extra):
    data = {'action': action, 'participants': ['1', '2'], 'version': str(version), **extra}
    return clients[1].post(ACTION, data=data)


def last_entry(app):
    with app.app_context():
        return PartyRoll.query.order_by(PartyRoll.id.desc()).first().result


def test_supply_names_the_foragers_and_die_steps(party):
    app, clients = party
    with patch('app.lib.wilderness.secrets.randbelow', return_value=2):
        assert act(clients, 'supply', bonus='1').status_code == 302
    assert last_entry(app) == (
        'Supply by Aldous, Wren (+1 die steps): d8 → 3 Rations (3 uses each), added to party storage.'
    )


def test_make_camp_is_recorded_with_its_details(party):
    app, clients = party
    with app.app_context():
        aldous, wren = db.session.get(Character, 1), db.session.get(Character, 2)
        aldous.items = json.dumps(
            [
                dict(id='f', name='Fatigue', tags=[], location=0),
                dict(id='r', name='Rations', tags=['uses'], uses=3, location=0),
            ]
        )
        wren.items = json.dumps([dict(id='g', name='Fatigue', tags=[], location=0)])
        wren.deprived = True
        db.session.get(Party, 1).items = json.dumps([dict(id='s', name='Rations', tags=['uses'], uses=3, location=0)])
        db.session.commit()
    assert act(clients, 'camp').status_code == 302
    entry = last_entry(app)
    assert entry == (
        'Make Camp: Aldous, Wren rested. Ration uses: 1 from their own packs, 1 from party storage. '
        'Fatigue removed: Aldous. Still deprived, Fatigue kept: Wren.'
    )
    # A night camped quietly moves the party's calendar to the next day (#147), without a word in the message.
    with app.app_context():
        party = db.session.get(Party, 1)
        assert (party.calendar_day, party.calendar_nights) == (1, 1)
    # Players see it too, not only the Warden (user3 plays Wren).
    assert 'Fatigue removed: Aldous.' in clients[3].get('/party/1/roll-history').get_data(as_text=True)
    with app.app_context():
        assert PartyRoll.query.filter_by(party_id=1).one().private_user_id is None


@pytest.mark.parametrize(
    'path,roll,expected',
    [
        ('road', None, 'Travel by Road (Aldous, Wren): no risk of getting lost. Now: Afternoon watch.'),
        (
            'trail',
            1,
            'Travel by Trail (Aldous, Wren): rolled 2 on d6 and got lost. Recovering may take another action. '
            'Now: Afternoon watch.',
        ),
        ('trail', 2, 'Travel by Trail (Aldous, Wren): rolled 3 on d6 and stayed on course. Now: Afternoon watch.'),
        (
            'wilderness',
            2,
            'Travel by Wilderness (Aldous, Wren): rolled 3 on d6 and got lost. Recovering may take another '
            'action. Now: Afternoon watch.',
        ),
    ],
)
def test_travel_rolls_to_stay_on_course(party, path, roll, expected):
    app, clients = party
    with patch('app.lib.wilderness.secrets.randbelow', return_value=roll if roll is not None else 0) as rolled:
        assert act(clients, 'travel', path=path).status_code == 302
    assert last_entry(app) == expected
    assert rolled.called == (path != 'road')


def test_travel_rejects_an_unknown_path(party):
    _, clients = party
    assert act(clients, 'travel', path='teleport').status_code == 400


def test_explore_is_recorded(party):
    app, clients = party
    assert act(clients, 'explore').status_code == 302
    assert last_entry(app) == 'Explore by Aldous, Wren: searched the area for hidden features.'


def test_actions_never_roll_a_wilderness_event(party):
    app, clients = party
    act(clients, 'explore', wilderness_event='on')
    assert 'Wilderness event' not in last_entry(app)


EVENT = '/party/1/wilderness/event'


def test_warden_rolls_one_wilderness_event_per_cycle(party):
    app, clients = party
    with patch('app.lib.wilderness.secrets.randbelow', return_value=2):
        assert clients[1].post(EVENT).status_code == 302
    assert last_entry(app) == 'Wilderness event (d6: 3): Environment: A shift in weather or terrain.'
    with app.app_context():
        assert db.session.get(Party, 1).items == '[]'  # Nothing else changes.
    assert 'Environment: A shift in weather' in clients[3].get('/party/1/roll-history').get_data(as_text=True)


def test_night_rolls_twice(party):
    app, clients = party
    with patch('app.lib.wilderness.secrets.randbelow', side_effect=[0, 4]):
        assert clients[1].post(EVENT, data={'night': 'on'}).status_code == 302
    entry = last_entry(app)
    assert entry.startswith('Night watch, rolled twice: Wilderness event (d6: 1): Encounter:')
    assert 'Wilderness event (d6: 5): Exhaustion:' in entry
    assert len(entry) <= 500


@pytest.mark.parametrize('user_id', [2, 3])
def test_only_the_warden_rolls_wilderness_events(party, user_id):
    app, clients = party
    assert clients[user_id].post(EVENT).status_code == 403
    with app.app_context():
        assert PartyRoll.query.count() == 0


def test_long_name_lists_stay_within_the_history_limit(party):
    app, clients = party
    with app.app_context():
        ids = []
        for i in range(3, 13):
            db.session.add(
                Character(
                    id=i,
                    owner=2,
                    owner_username='user2',
                    name='N' * 90 + str(i),
                    url_name=f'h{i}',
                    background='Test',
                    party_id=1,
                    items='[]',
                    containers=CONTAINERS,
                )
            )
            ids.append(i)
        db.session.get(Party, 1).members = json.dumps([1, 2, *ids])
        db.session.commit()
    data = {'action': 'explore', 'participants': [str(i) for i in (1, 2, *ids)], 'version': '0'}
    assert clients[1].post(ACTION, data=data).status_code == 302
    entry = last_entry(app)
    assert len(entry) <= 500
    assert 'and 8 more' in entry


WATCH = '/party/1/watch'


def watch_of(app):
    with app.app_context():
        party = db.session.get(Party, 1)
        return party.calendar_watch, party.calendar_day


def test_travel_spends_the_watch_and_the_night_ends_the_day(party):
    """#604: each Travel spends a watch; after the night watch a new day begins, in the morning."""
    app, clients = party
    for version, expected in enumerate([(1, 0), (2, 0), (0, 1)]):
        assert act(clients, 'travel', version=version, path='road').status_code == 302
        assert watch_of(app) == expected
    assert last_entry(app).startswith(
        'Travel by Road (Aldous, Wren): no risk of getting lost. A new day: Garden Day, 2 Mourning'
    )


def test_explore_and_supply_leave_the_watch_to_the_warden(party):
    app, clients = party
    act(clients, 'explore')
    assert watch_of(app) == (0, 0)


def test_the_warden_moves_to_the_next_watch(party):
    app, clients = party
    assert clients[1].post(WATCH).status_code == 302
    assert watch_of(app) == (1, 0)
    assert last_entry(app) == 'Now: Afternoon watch.'
    page = party_page(clients[1], '/users/user1/parties/party/')
    section = page[page.index('class="wilderness-watch"') :]
    assert 'Afternoon watch' in section[:600]
    assert clients[1].post(WATCH).status_code == 302
    page = party_page(clients[1], '/users/user1/parties/party/')
    assert '<input type="checkbox" name="night" checked>' in page  # The night's events roll twice.


@pytest.mark.parametrize('user_id', [2, 3])
def test_only_the_warden_moves_the_watch(party, user_id):
    app, clients = party
    assert clients[user_id].post(WATCH).status_code == 403
    assert watch_of(app) == (0, 0)


def test_make_camp_starts_the_next_morning(party):
    app, clients = party
    with app.app_context():
        target = db.session.get(Party, 1)
        target.calendar_watch = 2
        target.items = json.dumps([dict(id='s', name='Rations', tags=['uses'], uses=3, location=0)])
        db.session.commit()
    assert act(clients, 'camp').status_code == 302
    assert watch_of(app) == (0, 1)
