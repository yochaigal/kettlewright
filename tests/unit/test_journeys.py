"""Travel between the points of a map (#604): a journey in watches, with Cairn 2e's path, distance and terrain."""

import pytest

from app.lib import journeys
from app.models import db, PartyRoll, PointcrawlMap
from tests.helpers import login
from tests.unit.test_campaigns import setup, create_map, reveal, map_entry_id  # noqa: F401 (fixture)


class Dice:
    def __init__(self, *rolls):
        self.rolls = list(rolls)

    def randint(self, low, high):
        return self.rolls.pop(0)


@pytest.mark.parametrize(
    'choices,expected',
    [
        (('road', 'short', 'easy', 0), 1),
        (('trail', 'medium', 'tough', 0), 4),
        (('wilderness', 'long', 'perilous', 2), 9),
    ],
)
def test_a_journey_takes_the_sum_of_its_penalties_in_watches(choices, expected):
    assert journeys.watches(*choices) == expected


def test_a_journey_needs_its_choices():
    with pytest.raises(ValueError):
        journeys.watches('teleport', 'short', 'easy')
    with pytest.raises(ValueError):
        journeys.watches('road', 'short', 'easy', 3)


def test_each_travel_spends_a_watch_until_the_party_arrives():
    travel = journeys.set_goal(journeys.place(None, 1, by='w'), 2)
    travel, report = journeys.travel_watch(travel, path='trail', distance='short', terrain='easy', rng=Dice(5))
    assert (report['roll'], report['lost'], report['done'], report['watches'], report['arrived']) == (
        5,
        False,
        1,
        2,
        False,
    )
    assert travel['node'] == 1 and travel['journey']['done'] == 1
    # The journey keeps its length: later choices don't change it.
    travel, report = journeys.travel_watch(travel, path='road', distance='long', terrain='perilous', rng=Dice(2))
    assert report['lost'] and report['done'] == 1  # Lost: no progress this watch (trail: 1–2).
    travel, report = journeys.travel_watch(travel, path='road', distance='long', terrain='perilous', rng=Dice(6))
    assert report['arrived'] and travel['node'] == 2 and 'goal' not in travel and 'journey' not in travel
    assert [move['node'] for move in travel['log']] == [2, 1]


def test_a_road_never_gets_lost():
    travel = journeys.set_goal(journeys.place(None, 1, by='w'), 2)
    travel, report = journeys.travel_watch(travel, path='road', distance='short', terrain='easy', rng=Dice())
    assert report['roll'] is None and report['arrived']


def test_a_new_destination_or_place_starts_a_new_journey():
    travel = journeys.set_goal(journeys.place(None, 1, by='w'), 2)
    travel, _ = journeys.travel_watch(travel, path='road', distance='long', terrain='easy', rng=Dice())
    assert journeys.set_goal(travel, 2)['journey']['done'] == 1  # The same destination: the same journey.
    assert 'journey' not in journeys.set_goal(travel, 3)
    assert 'journey' not in journeys.place(travel, 3, by='w')
    with pytest.raises(ValueError):
        journeys.travel_watch(journeys.place(None, 1, by='w'), path='road', distance='short', terrain='easy')


def point_map(app, client, kind='forest'):
    map_id, graph = create_map(client, title='Old Roads', nodes=2, kind=kind)
    reveal(client, map_entry_id(app, map_id))
    for node in graph['nodes']:  # The points the party was shown.
        reveal(client, node['entry_id'])
    return map_id, [node['id'] for node in graph['nodes']]


def move(client, map_id, **data):
    return client.post(f'/party/1/map/{map_id}/travel', data=data)


@pytest.mark.parametrize('kind', ['forest', 'freeform'])
def test_the_party_is_placed_at_a_point_and_the_warden_marks_where_it_heads(setup, kind):
    app, client = setup
    map_id, (first, second) = point_map(app, client, kind)
    assert client.get(f'/party/1/map/{map_id}/state').json['travel'] == {'node': None, 'log': []}
    assert move(client, map_id, node=str(first)).json['travel']['node'] == first
    assert move(client, map_id, goal=str(second)).json['travel']['goal'] == second
    assert move(client, map_id, goal='999999').status_code == 400
    page = client.get(f'/party/1/map/{map_id}/').text
    assert 'party-map-travel' in page and 'movePartyToPoint()' in page
    login(client, 2)  # A player moves the party too (#611), but only the Warden heads it somewhere or clears the log.
    assert move(client, map_id, node=str(second)).json['travel']['node'] == second
    assert move(client, map_id, node='999999').status_code == 400
    assert move(client, map_id, goal='').status_code == 403
    assert move(client, map_id, node=str(first), goal=str(first)).status_code == 403
    assert move(client, map_id, clear='1').status_code == 403
    page = client.get(f'/party/1/map/{map_id}/').text
    assert 'movePartyToPoint()' in page and 'setGoal(selected)' not in page
    login(client, 4)
    assert move(client, map_id, node=str(first)).status_code in (403, 404)


def test_travel_on_the_party_page_goes_to_a_point_a_watch_at_a_time(setup):
    app, client = setup
    map_id, (first, second) = point_map(app, client)
    with app.app_context():
        from app.models import Character

        character = db.session.get(Character, 1)
        character.owner_username, character.url_name = 'user2', 'player-a'
        db.session.commit()
    page = client.get('/users/user1/parties/party1/').get_data(as_text=True)
    assert 'Place the party on this map first' in page
    move(client, map_id, node=str(first))
    page = client.get('/users/user1/parties/party1/').get_data(as_text=True)
    dialog = page[page.index('id="wilderness-travel-modal"') :]
    assert f'<option value="{map_id}:{second}">SECRET ROOM 1</option>' in dialog
    form = {
        'action': 'travel',
        'participants': ['1'],
        'destination': f'{map_id}:{second}',
        'path': 'road',
        'distance': 'medium',
        'terrain': 'easy',
        'vast': '0',
    }
    assert client.post('/party/1/wilderness', data={**form, 'version': '0'}).status_code == 302
    travel = client.get(f'/party/1/map/{map_id}/state').json['travel']
    assert (travel['node'], travel['goal'], travel['journey']['done'], travel['journey']['watches']) == (
        first,
        second,
        1,
        2,
    )
    with app.app_context():
        assert PartyRoll.query.order_by(PartyRoll.id.desc()).first().result == (
            'Travel by Road toward SECRET ROOM 1 on Old Roads (Player A). No risk of getting lost. '
            'Journey: 1 of 2 watches. Now: Afternoon watch.'
        )
    # The next Travel continues the journey: the destination is the map alone.
    page = client.get('/users/user1/parties/party1/').get_data(as_text=True)
    assert f'<option value="{map_id}">SECRET ROOM 1 (marked on the map)</option>' in page
    assert (
        client.post('/party/1/wilderness', data={**form, 'version': '1', 'destination': str(map_id)}).status_code == 302
    )
    assert client.get(f'/party/1/map/{map_id}/state').json['travel']['node'] == second
    with app.app_context():
        assert (
            PartyRoll.query.order_by(PartyRoll.id.desc())
            .first()
            .result.endswith('Reached SECRET ROOM 1. Now: Night watch.')
        )


def test_travel_refuses_a_point_the_party_was_not_shown_and_dungeon_maps(setup):
    app, client = setup
    map_id, (first, _second) = point_map(app, client)
    move(client, map_id, node=str(first))
    form = {
        'action': 'travel',
        'participants': ['1'],
        'version': '0',
        'path': 'road',
        'distance': 'short',
        'terrain': 'easy',
    }
    assert client.post('/party/1/wilderness', data={**form, 'destination': f'{map_id}:999999'}).status_code == 400
    dungeon_id, _ = create_map(client, title='Crypt', nodes=2, kind='dungeon')
    reveal(client, map_entry_id(app, dungeon_id))
    assert client.post('/party/1/wilderness', data={**form, 'destination': f'{dungeon_id}'}).status_code == 400
    with app.app_context():
        assert db.session.get(PointcrawlMap, dungeon_id).kind == 'dungeon'
