"""The weather of a party's day: Weather in Vald on its calendar, the Player's Guide's without it (app/lib/weather.py)."""

import json
import random

import pytest

from app.lib import calendar, weather
from app.lib.campaign_parties import DEFAULT_CONTAINERS
from app.models import Party, PartyRoll, User, db
from tests.helpers import login

VALD = json.load(open('system/cairn/content/calendar.json', encoding='utf-8'))
TABLE = json.load(open('system/cairn/content/generators/weather.json', encoding='utf-8'))['Weather']


@pytest.fixture
def table(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add_all(
            [User(id=1, username='warden', email='w@example.com'), User(id=2, username='ann', email='a@example.com')]
        )
        db.session.add(
            Party(
                id=1,
                name='Twin Lakes',
                owner=1,
                owner_username='warden',
                party_url='twin-lakes',
                members='[]',
                items='[]',
                containers=DEFAULT_CONTAINERS,
                join_code='JOIN1',
            )
        )
        db.session.commit()
    return app


def test_every_weather_has_an_icon():
    assert set(weather.ICONS) == {sky for row in VALD['weather'].values() for sky in row} | set(TABLE['Difficulty'])


def test_on_the_vald_calendar_a_new_day_rolls_weather_in_vald(table):
    with table.test_request_context():
        party = db.session.get(Party, 1)
        assert weather.today(party) is None and calendar.view(party)['weather'] is None
        seen = set()
        for seed in range(60):
            line = calendar.advance(party, rng=random.Random(seed))
            season = calendar.date(party.calendar_day, VALD)['season']
            today = weather.today(party)
            assert today['season'] == season and today['kind'] in VALD['weather'][season]
            assert line.endswith(today['kind'])
            assert weather.view(party)['effect'] == ''  # The Vald table gives none.
            seen.add(season)
        assert len(seen) > 1


def test_each_face_of_the_die_is_a_row_of_the_vald_table(table):
    class Die:
        def __init__(self, face):
            self.face = face

        def randint(self, low, high):
            assert (low, high) == (1, 6)
            return self.face

    with table.test_request_context():
        party = db.session.get(Party, 1)
        for season, row in VALD['weather'].items():
            assert [weather.roll(party, season, Die(face))['kind'] for face in range(1, 7)] == row


def test_weather_belongs_to_its_day(table):
    with table.test_request_context():
        party = db.session.get(Party, 1)
        weather.set_kind(party, 'Thunderstorms')
        assert weather.view(party)['text'] == 'Thunderstorms'
        party.calendar_day += 5
        assert weather.view(party) is None


def test_without_the_vald_calendar_the_players_guides_table_is_rolled(table):
    with table.test_request_context():
        party = db.session.get(Party, 1)
        weather.set_kind(party, 'Light rain')
        party.calendar_style = 'days'
        assert weather.today(party) is None  # The other table's.
        assert calendar.advance(party) == 'Day 2' and weather.today(party) is None
        assert weather.roll(party) is None  # No season is known yet.
        weather.roll(party, 'Winter')
        assert calendar.advance(party).startswith('Day 3 · ')  # And from then on, the season rolled for.
        today = weather.today(party)
        assert today['season'] == 'Winter' and today['kind'] in TABLE['Types']['Winter']
        assert weather.view(party)['effect'] == TABLE['Difficulty'][today['kind']]['Effect']
        with pytest.raises(ValueError):
            weather.roll(party, 'Harvest')


def test_the_warden_rolls_or_chooses_it_and_everyone_sees_it(table):
    warden, stranger = login(table.test_client(), 1), login(table.test_client(), 2)
    party_page = '/users/warden/parties/twin-lakes/'
    page = warden.get(party_page).get_data(as_text=True)
    panel = page[page.index('id="party-weather"') : page.index('class="wilderness-tiles"')]
    assert 'not rolled yet' in panel and '<option value="Harvest" selected>' in panel and 'Winter' not in panel
    assert panel.index('Mild and sunny') < panel.index('Cold and clear')  # The day's season first.
    assert stranger.post('/party/1/weather', data={'action': 'roll'}).status_code == 403
    for wrong in ({'action': 'roll', 'season': 'Winter'}, {'action': 'set', 'kind': 'Catastrophic'}):
        assert warden.post('/party/1/weather', data=wrong).status_code == 400
    assert warden.post('/party/1/weather', data={'action': 'roll'}).status_code == 302
    assert warden.post('/party/1/weather', data={'action': 'set', 'kind': 'Heavy rain'}).status_code == 302
    with table.app_context():
        assert [r.result for r in PartyRoll.query.order_by(PartyRoll.id)][-1] == 'Weather: Heavy rain.'
    page = warden.get(party_page).get_data(as_text=True)
    side = page[page.index('id="party-calendar"') : page.index('id="party-nav"')]
    assert 'party-weather' in side and 'Heavy rain' in side
    assert 'travel-weather' in page  # Said again where the party travels.
    assert 'calendar-weather' in warden.get('/party/1/calendar').get_data(as_text=True)


def test_the_guides_weather_says_what_it_does_to_a_journey(table):
    warden = login(table.test_client(), 1)
    with table.app_context():
        db.session.get(Party, 1).calendar_style = 'days'
        db.session.commit()
    assert warden.post('/party/1/weather', data={'action': 'set', 'kind': 'Catastrophic'}).status_code == 302
    effect = 'Most parties cannot travel under these conditions.'
    with table.app_context():
        assert PartyRoll.query.one().result == f'Weather: Catastrophic. {effect}'
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert effect in page[page.index('travel-weather') :]


def test_a_system_without_a_weather_table_has_none(table, monkeypatch):
    monkeypatch.setattr(weather, '_guide_table', lambda translated=False: None)
    with table.app_context():
        db.session.get(Party, 1).calendar_style = 'days'
        db.session.commit()
    warden = login(table.test_client(), 1)
    assert 'id="party-weather"' not in warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert warden.post('/party/1/weather', data={'action': 'roll'}).status_code == 404
    with table.test_request_context():
        assert calendar.advance(db.session.get(Party, 1)) == 'Day 2'
