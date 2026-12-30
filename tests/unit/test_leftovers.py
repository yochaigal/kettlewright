"""A deleted party, character or account takes with it what was only its own."""

import importlib.util
import json
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from app.models import (
    CalendarNote,
    CampaignImport,
    Character,
    DiscordAccount,
    DiscordChannel,
    DiscordSelection,
    JournalEntry,
    Party,
    PartyMap,
    PartyRoll,
    User,
    db,
)
from tests.helpers import clients_for


def person(user_id, name):
    user = User(id=user_id, username=name, email=f'{name}@example.com', confirmed=True)
    user.password = 'password123'
    db.session.add(user)


def character(character_id, owner, party_id=None):
    db.session.add(
        Character(
            id=character_id,
            name=f'C{character_id}',
            url_name=f'c{character_id}',
            background='Custom',
            owner=owner,
            owner_username='x',
            party_id=party_id,
            items='[]',
            containers='[{"id": 0, "name": "Main", "slots": 10}]',
        )
    )


def party(party_id, owner, name, members=(), subowners=()):
    db.session.add(
        Party(
            id=party_id,
            name=name,
            owner=owner,
            owner_username='warden',
            party_url=name.lower(),
            join_code=f'code{party_id}',
            items='[]',
            containers='[{"id": 0, "name": "Main", "slots": 10}]',
            members=json.dumps(list(members)),
            subowners=json.dumps(list(subowners)),
        )
    )


def fill(party_id):
    """One of everything that is only the party's."""
    db.session.add_all(
        [
            JournalEntry(party_id=party_id, user_id=2, character_id=5, character_name='C5', day=0, text='Secret'),
            CalendarNote(party_id=party_id, user_id=2, day=0, text='Secret'),
            PartyRoll(party_id=party_id, character_name='C5', result='12'),
            PartyMap(party_id=party_id, drawing={}),
            DiscordChannel(guild_id='g', channel_id='c', party_id=party_id, linked_by=1),
        ]
    )


OWN = (JournalEntry, CalendarNote, PartyRoll, PartyMap, DiscordChannel)


def world(app):
    with app.app_context():
        for user_id, name in ((1, 'warden'), (2, 'ann')):
            person(user_id, name)
        party(1, 1, 'Old', members=[5], subowners=[2])
        character(5, 2, party_id=1)
        db.session.flush()
        fill(1)
        db.session.commit()


def test_the_next_party_starts_empty(app_with_babel):
    app = app_with_babel
    world(app)
    client = clients_for(app, [1])[1]
    assert client.post('/party/delete/1').status_code == 200
    with app.app_context():
        assert [model.query.count() for model in OWN] == [0] * len(OWN)
        player = db.session.get(Character, 5)  # Characters are kept and leave it.
        assert player is not None and player.party_id is None
        party(1, 1, 'New')
        db.session.commit()
    assert 'Secret' not in client.get('/users/warden/parties/new/').get_data(as_text=True)


def test_another_party_keeps_its_own(app_with_babel):
    app = app_with_babel
    world(app)
    with app.app_context():
        party(2, 1, 'Other')
        db.session.add(JournalEntry(party_id=2, user_id=1, day=0, text='Ours'))
        db.session.commit()
    clients_for(app, [1])[1].post('/party/delete/1')
    with app.app_context():
        assert [entry.text for entry in JournalEntry.query.all()] == ['Ours']


def test_deleting_the_wardens_account_takes_their_parties_things(app_with_babel):
    app = app_with_babel
    world(app)
    response = clients_for(app, [1])[1].post('/delete_account', data={'password': 'password123'})
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(User, 1) is None and Party.query.count() == 0
        assert [model.query.count() for model in OWN] == [0] * len(OWN)
        assert db.session.get(Character, 5).party_id is None


def test_deleting_a_players_account_leaves_the_party_its_story_but_no_way_in(app_with_babel):
    app = app_with_babel
    world(app)
    with app.app_context():
        db.session.add(CampaignImport(id='x' * 32, owner_id=2, payload={}))
        db.session.commit()
    clients_for(app, [2])[2].post('/delete_account', data={'password': 'password123'})
    with app.app_context():
        entry = JournalEntry.query.one()
        assert (entry.user_id, entry.character_id, entry.character_name) == (None, None, 'C5')
        target = db.session.get(Party, 1)
        assert json.loads(target.members) == [] and json.loads(target.subowners) == []
        assert CampaignImport.query.count() == 0


def test_deleting_a_character_unlinks_it(app_with_babel):
    app = app_with_babel
    world(app)
    with app.app_context():
        db.session.add_all(
            [
                DiscordAccount(user_id=2, discord_id='9', display_name='ann'),
                DiscordSelection(user_id=2, guild_id='g', channel_id='c', character_id=5),
            ]
        )
        db.session.commit()
    clients_for(app, [2])[2].post('/delete-character/5/')
    with app.app_context():
        assert DiscordSelection.query.count() == 0 and JournalEntry.query.one().character_id is None
        target = db.session.get(Party, 1)
        assert json.loads(target.members) == [] and json.loads(target.subowners) == []


def test_a_player_with_another_character_stays_in_the_party(app_with_babel):
    app = app_with_babel
    world(app)
    with app.app_context():
        character(6, 2, party_id=1)
        db.session.get(Party, 1).members = '[5, 6, 99]'  # 99 was deleted before: it doesn't stop anything.
        db.session.commit()
    clients_for(app, [2])[2].post('/delete-character/5/')
    with app.app_context():
        target = db.session.get(Party, 1)
        assert json.loads(target.members) == [6, 99] and json.loads(target.subowners) == [2]


def test_the_migration_clears_what_was_already_left_behind(tmp_path):
    spec = importlib.util.spec_from_file_location(
        'leftovers', Path('migrations/versions/675a01_leftovers_of_deleted.py')
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        run = lambda sql: connection.execute(text(sql))
        run('CREATE TABLE users (id INTEGER PRIMARY KEY, created_at TEXT)')
        run('CREATE TABLE parties (id INTEGER PRIMARY KEY, created_at TEXT, members TEXT, subowners TEXT)')
        run('CREATE TABLE characters (id INTEGER PRIMARY KEY, created_at TEXT, owner INTEGER, party_id INTEGER)')
        run(
            'CREATE TABLE journal_entries (id INTEGER PRIMARY KEY, created_at TEXT, party_id INTEGER, '
            'user_id INTEGER, character_id INTEGER)'
        )
        run(
            'CREATE TABLE party_rolls (id INTEGER PRIMARY KEY, created_at TEXT, party_id INTEGER, '
            'private_user_id INTEGER)'
        )
        run('CREATE TABLE calendar_notes (id INTEGER PRIMARY KEY, created_at TEXT, party_id INTEGER, user_id INTEGER)')
        run('CREATE TABLE discord_channels (id INTEGER PRIMARY KEY, party_id INTEGER, linked_by INTEGER)')
        run('CREATE TABLE party_maps (party_id INTEGER PRIMARY KEY)')
        run('CREATE TABLE discord_selections (user_id INTEGER, character_id INTEGER)')
        run('CREATE TABLE campaign_imports (id INTEGER PRIMARY KEY, owner_id INTEGER)')
        run('CREATE TABLE jobs (id INTEGER PRIMARY KEY, party_id INTEGER)')
        run('CREATE TABLE adventure_submissions (id INTEGER PRIMARY KEY, user_id INTEGER)')
        run("INSERT INTO users VALUES (1, '2026-01-01'), (2, '2026-01-01'), (3, '2026-06-01')")
        # 1: 9 is gone, and player 3 has no character left in it. 2 cannot be read. 3 has none.
        run(
            "INSERT INTO parties VALUES (1, '2026-05-01', '[5, 9]', '[2, 3, 8]'), "
            "(2, '2026-05-01', 'oops', ''), (3, '2026-05-01', NULL, NULL)"
        )
        run("INSERT INTO characters VALUES (5, '2026-02-01', 2, 1), (6, '2026-06-01', 3, 77)")
        run(
            "INSERT INTO journal_entries VALUES (1, '2026-05-02', 1, 2, 5), "  # The party's: stays as it is.
            "(2, '2026-04-01', 1, 2, 5), "  # Written before this party was made.
            "(3, '2026-05-02', 77, 2, 5), "  # No such party.
            "(4, '2026-05-02', 1, 88, 99), "  # Its writer and character are gone.
            "(5, '2026-05-02', 1, 3, 6)"  # Older than that account and character: not theirs.
        )
        run("INSERT INTO party_rolls VALUES (1, '2026-05-02 10:00:00.5', 1, NULL), (2, '2026-04-01', 1, NULL)")
        run("INSERT INTO party_rolls VALUES (3, '2026-05-02', 1, 88)")
        run("INSERT INTO calendar_notes VALUES (1, '2026-05-02', 1, 2), (2, '2026-04-01', 1, 2), (3, NULL, 1, 2)")
        run('INSERT INTO discord_channels VALUES (1, 1, 1), (2, 77, 1)')
        run('INSERT INTO party_maps VALUES (1), (77)')
        run('INSERT INTO discord_selections VALUES (2, 5), (2, 99)')
        run('INSERT INTO campaign_imports VALUES (1, 1), (2, 88)')
        run('INSERT INTO jobs VALUES (1, 1), (2, 77)')
        run('INSERT INTO adventure_submissions VALUES (1, 1), (2, 88)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()  # Nothing more to do.
        rows = lambda sql: [tuple(row) for row in run(sql)]
        assert rows('SELECT id, user_id, character_id FROM journal_entries') == [
            (1, 2, 5),
            (4, None, None),
            (5, None, None),
        ]
        assert rows('SELECT id FROM party_rolls') == [(1,)]
        assert rows('SELECT id FROM calendar_notes') == [(1,), (3,)]  # Without a date, it stays.
        assert rows('SELECT id FROM discord_channels') == [(1,)]
        assert rows('SELECT party_id FROM party_maps') == [(1,)]
        assert rows('SELECT character_id FROM discord_selections') == [(5,)]
        assert rows('SELECT id FROM campaign_imports') == [(1,)]
        assert rows('SELECT party_id FROM jobs') == [(1,), (None,)]
        assert rows('SELECT user_id FROM adventure_submissions') == [(1,), (None,)]
        assert rows('SELECT id, party_id FROM characters') == [(5, 1), (6, None)]
        assert rows('SELECT members, subowners FROM parties') == [('[5]', '[2]'), ('oops', ''), (None, None)]
