"""A deleted party, character or account takes with it what was only its own."""

import json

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
