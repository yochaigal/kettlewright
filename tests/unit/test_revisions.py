"""Pages ask again only for what they missed: each user's count of the changes they were told of (app/lib/revisions.py)."""

import re
from pathlib import Path

import pytest

from app import socketio
from app.lib import revisions
from app.lib.revisions import Revisions
from app.models import Character, Companion, Party, User, db
from tests.helpers import login

ROOT = Path(__file__).resolve().parents[2]


# ----- The count -----


def test_a_count_is_each_user_s_own():
    counts = Revisions()
    before = {user_id: counts.current(user_id) for user_id in (1, 2)}
    counts.bump([1])
    counts.bump([1])
    mark, _, number = before[1].partition('.')
    assert counts.current(1) == f'{mark}.{int(number) + 2}'
    assert counts.current(2) == before[2]


def test_each_worker_has_its_own_count_without_redis():
    # A page of one of them must not take the other's number for its own.
    assert Revisions().current(1) != Revisions().current(1)


class Store:
    """What the counts use of Redis: one hash."""

    def __init__(self):
        self.values = {}
        self.down = False

    def hset(self, key, field, value):
        self.values[str(field)] = str(value).encode()

    def hsetnx(self, key, field, value):
        self.values.setdefault(str(field), str(value).encode())

    def hmget(self, key, *fields):
        return [self.values.get(str(field)) for field in fields]

    def pipeline(self, transaction):
        return Pipe(self)


class Pipe:
    def __init__(self, store):
        self.store = store
        self.users = []

    def hincrby(self, key, field, amount):
        self.users.append(str(field))

    def execute(self):
        if self.store.down:
            raise ConnectionError
        for user in self.users:
            self.store.values[user] = str(int(self.store.values.get(user, 0)) + 1).encode()


def workers(store):
    pair = Revisions(), Revisions()
    for worker in pair:
        worker.redis = store
    return pair


def test_several_workers_count_together_in_redis():
    one, other = workers(Store())
    page = one.current(7)
    assert other.current(7) == page
    other.bump([7, 8])
    assert one.current(7) == other.current(7) != page


def test_an_emptied_redis_starts_again_under_another_mark():
    store = Store()
    one, other = workers(store)
    one.bump([7])
    page = one.current(7)
    store.values.clear()
    other.bump([7])
    assert one.current(7) == other.current(7) != page


def test_a_change_that_could_not_be_counted_makes_every_page_ask():
    store = Store()
    one, other = workers(store)
    page = one.current(7)
    store.down = True
    with pytest.raises(ConnectionError):
        one.bump([7])
    store.down = False
    assert one.current(7) != page
    assert other.current(7) == one.current(7)


def test_a_failing_count_stops_nobody(monkeypatch):
    class Broken:
        def bump(self, user_ids):
            raise ConnectionError

        current = bump

    monkeypatch.setattr(revisions, '_revisions', Broken())
    revisions.bump([1])
    assert revisions.current(1) == ''


# ----- What counts -----


@pytest.fixture
def table(app_with_babel):
    """A Warden (1) and a player (2) at a table; the player's other character and a stranger (3) aren't."""
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=i, username=name) for i, name in [(1, 'warden'), (2, 'ana'), (3, 'stranger')]])
        db.session.add(
            Party(
                id=1,
                owner=1,
                owner_username='warden',
                name='Marches',
                party_url='marches',
                members='[1]',
                items='[]',
                containers='[{"id":0,"name":"Main","slots":10}]',
            )
        )
        for i, party_id in ((1, 1), (2, None)):
            db.session.add(
                Character(
                    id=i,
                    owner=2,
                    owner_username='ana',
                    url_name=f'hero-{i}',
                    name=f'Hero {i}',
                    background='Test',
                    party_id=party_id,
                    hp=4,
                    hp_max=6,
                    items='[]',
                    containers='[{"id":0,"name":"Main","slots":10}]',
                )
            )
        db.session.add_all(
            [
                Companion(id=1, kind='hireling', name='Guide', party_id=1, hp=3, hp_max=3),
                Companion(id=2, kind='pet', name='Hound', character_id=1, hp=3, hp_max=3),
                Companion(id=3, kind='pet', name='Mule', hireling_id=1, hp=3, hp_max=3),
                Companion(id=4, kind='pet', name='Raven', character_id=2, hp=1, hp_max=1),
            ]
        )
        db.session.commit()
    return app


def counted(change):
    """The users for whom this counts as a change."""
    before = {user_id: revisions.current(user_id) for user_id in (1, 2, 3)}
    change()
    return {user_id for user_id in before if revisions.current(user_id) != before[user_id]}


def heard(app, user_id):
    client = app.test_client()
    login(client, user_id)
    return socketio.test_client(app, flask_test_client=client)


@pytest.mark.parametrize(
    ('model', 'row', 'told'),
    [
        (Character, 1, {1, 2}),
        (Character, 2, {2}),  # In no party: there is nobody to tell, but its player may have it open somewhere else.
        (Companion, 1, {1, 2}),
        (Companion, 2, {1, 2}),  # A character's pet is a token on its party's whiteboard.
        (Companion, 3, {1, 2}),  # And so is a hireling's.
        (Companion, 4, {2}),
    ],
)
def test_a_change_counts_for_those_who_may_have_it_open(table, model, row, told):
    def hurt():
        with table.app_context():
            db.session.get(model, row).hp = 0
            db.session.commit()

    assert counted(hurt) == told


def test_a_character_s_change_counts_once_for_its_player_who_was_told(table):
    page = heard(table, 2)
    before = revisions.current(2)
    with table.app_context():
        db.session.get(Character, 1).hp = 1
        db.session.commit()
    assert [event['name'] for event in page.get_received()] == ['party_members_changed']
    mark, _, number = before.partition('.')
    assert revisions.current(2) == f'{mark}.{int(number) + 1}'


def test_a_pet_s_change_reaches_the_whiteboard_at_once(table):
    warden = heard(table, 1)
    with table.app_context():
        db.session.get(Companion, 2).hp = 1
        db.session.commit()
    assert [(event['name'], event['args']) for event in warden.get_received()] == [
        ('party_actors_changed', [{'party_id': 1}])
    ]


def test_an_undone_change_counts_for_nobody(table):
    def undo():
        with table.app_context():
            db.session.get(Character, 2).hp = 0
            db.session.get(Companion, 4).hp = 0
            db.session.flush()
            db.session.rollback()
            db.session.commit()

    assert counted(undo) == set()


def test_a_private_roll_counts_for_its_roller_alone(table):
    def roll():
        client = table.test_client()
        login(client, 1)
        assert client.post('/warden/roll', data={'party_id': 1, 'kind': 'reaction'}).status_code == 200

    assert counted(roll) == {1}


def test_pages_and_server_count_the_same_news():
    source = (ROOT / 'app/static/src/js/socket_notifications.js').read_text(encoding='utf-8')
    news = source[source.index('export const NEWS = {') : source.index('\n};')]
    assert set(re.findall(r'^  (\w+)[:(]', news, re.M)) == revisions.CHANGES


# ----- A page and its connection -----


def made_at(page):
    return re.search(r'<meta name="live-revision" content="([^"]*)">', page).group(1)


def test_a_page_carries_the_number_it_was_made_at(table):
    client = table.test_client()
    login(client, 2)
    page = client.get('/users/ana/characters/hero-1/').get_data(as_text=True)
    assert made_at(page) == revisions.current(2) != ''
    assert 'live-revision' not in table.test_client().get('/login').get_data(as_text=True)


def test_what_a_page_s_scripts_ask_for_does_not_read_the_count(table, monkeypatch):
    read = []
    monkeypatch.setattr(revisions, 'current', lambda user_id: read.append(user_id) or 'a.1')
    client = table.test_client()
    login(client, 2)
    client.get('/charedit/ana/hero-1/stats', headers={'Sec-Fetch-Dest': 'empty'})
    assert read == []
    client.get('/users/ana/characters/hero-1/', headers={'Sec-Fetch-Dest': 'document'})
    assert read == [2]


def test_the_server_says_only_what_a_page_missed(table):
    client = table.test_client()
    login(client, 2)
    page = made_at(client.get('/users/ana/characters/hero-1/').get_data(as_text=True))

    def connect(**auth):
        return socketio.test_client(table, flask_test_client=client, auth=auth).get_received()

    assert connect(seen=page) == []
    with table.app_context():
        db.session.get(Character, 1).hp = 1
        db.session.commit()
    now = revisions.current(2)
    assert connect(seen=page) == [{'name': 'missed', 'args': [now], 'namespace': '/'}]
    assert connect(seen=now) == []
    assert connect() == []  # The whiteboard's own connection, which asks for what it shows.


def test_a_tab_shown_again_learns_whether_it_missed_anything(table):
    page = heard(table, 2)
    now = revisions.current(2)
    assert page.emit('seen', now, callback=True) is True
    with table.app_context():
        db.session.get(Character, 2).hp = 1
        db.session.commit()
    assert page.emit('seen', now, callback=True) == revisions.current(2) != now
    assert page.emit('seen', ['nonsense'], callback=True) == revisions.current(2)


def test_a_page_asks_when_the_count_cannot_be_read(table, monkeypatch):
    page = heard(table, 2)
    monkeypatch.setattr(revisions, 'current', lambda user_id: '')
    assert page.emit('seen', '', callback=True) == ''  # Not "nothing missed": that would be True.


def test_a_page_checks_again_what_nobody_tells_it_of(table):
    def pages(user_id):
        client = table.test_client()
        login(client, user_id)
        sheet, pet, party = (
            client.get(url).get_data(as_text=True)
            for url in ('/users/ana/characters/hero-1/', '/companions/2', '/users/warden/parties/marches/')
        )
        tags = [
            re.search(rf'<div id="{panel}"[^>]*>', page).group(0)
            for page, panel in (
                (sheet, 'character-quick-stats'),
                (pet, 'character-quick-stats'),
                (party, 'party-members'),
            )
        ]
        return ['data-recheck' in tag for tag in tags]

    assert pages(2) == [False, False, False]  # The player is told of all of it.
    assert pages(3) == [True, True, True]  # A stranger, of nothing.
    assert pages(1)[2] is True  # And nobody tells the Warden who has Kettlewright open.
