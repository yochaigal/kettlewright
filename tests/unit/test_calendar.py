"""#147: a party's day in the Vald calendar (Cairn's, system/cairn/content/calendar.json), and the small things to notice
on the party page: a holiday, the moon, a tally of nights camped, a candle on the party's anniversary."""

import json
import random
from datetime import date as day_of, datetime, timezone

import pytest

from app.lib import calendar
from app.lib.campaign_parties import DEFAULT_CONTAINERS
from app.models import Party, PartyRoll, User, db
from tests.helpers import login

VALD = json.load(open('system/cairn/content/calendar.json', encoding='utf-8'))


def when(day):
    return calendar.date(day, VALD)


def test_the_vald_calendar_as_the_wardens_guide_gives_it():
    assert len(VALD['months']) == 12 and VALD['month_days'] == 24 and len(VALD['weekdays']) == 6
    assert (
        VALD['year'] == 7728
        and len(VALD['holidays']) == 24
        and set(VALD['weather']) == {'Dead', 'Dry', 'Wet', 'Harvest'}
    )
    assert 'CC BY-SA 4.0' in VALD['source']
    first = when(0)
    assert (first['weekday'], first['day'], first['month_name'], first['year']) == ('Market Day', 1, 'Mourning', 7728)
    # Each month starts on Market Day: its 4th is a Tithe Day and its 24th a Resting Day, as the holidays say.
    assert when(3)['weekday'] == 'Tithe Day' and when(23)['weekday'] == 'Resting Day'
    whisper = when(24 + 10)
    assert (whisper['month_name'], whisper['day'], whisper['weekday']) == ('Silence', 11, 'Bathing Day')
    assert [h['name'] for h in whisper['holidays']] == ['Whisper']


def test_seasons_begin_on_their_days():
    assert when(2)['season'] == 'Harvest' and when(3)['season'] == 'Dead' and when(3)['season_begins'] == 'Dead'
    assert when(3 * 24 + 3)['season'] == 'Dry' and when(6 * 24 + 3)['season'] == 'Wet'
    assert when(9 * 24)['season'] == 'Harvest' and when(9 * 24)['season_begins'] == 'Harvest'


def test_a_festival_lasts_its_days():
    splash = 6 * 24 + 4  # 5 Flood, for 3 days.
    assert [h['name'] for h in when(splash + 2)['holidays']] == ['Splash Festival'] and not when(splash + 3)['holidays']


def test_reclamation_week_once_a_decade_after_sunset():
    assert when(288)['year'] == 7729 and when(288)['month_name'] == 'Mourning'  # 7728 has no leap week.
    week = 288 * 2 + 288  # 7730.
    assert (when(week)['month_name'], when(week)['leap_day']) == ('Reclamation', 'Recognize')
    assert when(week + 5)['leap_day'] == 'Renew' and when(week + 6)['year'] == 7731
    assert calendar.day_number(VALD, 7730, 0, 1) == week and calendar.day_number(VALD, 7729, 0, 1) is None
    assert calendar.day_number(VALD, 7728, 2, 11) == 34 and calendar.day_number(VALD, 7727, 1, 1) == -288
    assert calendar.day_number(VALD, 7728, 13, 1) is None and calendar.day_number(VALD, 7728, 1, 25) is None


def test_years_before_the_first_count_back_from_it():
    """#596: the calendar starts at 1 Mourning 7728, but a party can be in an earlier year, as far back as year 1."""
    assert (when(-1)['day'], when(-1)['month_name'], when(-1)['year']) == (24, 'Sunset', 7727)  # 7727: no leap week.
    assert calendar.day_number(VALD, 7720, 0, 6) == -2310 + 288 + 5 and when(-2017)['leap_day'] == 'Renew'
    assert calendar.day_number(VALD, 7720, 1, 1) == -2310 and when(-2310)['month_name'] == 'Mourning'
    assert (
        calendar.day_number(VALD, 1, 1, 1) == calendar.first_day(VALD) and when(calendar.first_day(VALD))['year'] == 1
    )
    assert calendar.day_number(VALD, 0, 1, 1) is None
    for day in list(range(-3000, 3000, 7)) + [calendar.first_day(VALD), 10_000_000]:
        date = when(day)
        assert calendar.day_number(VALD, date['year'], date['month'], date['day']) == day


def test_the_moon_is_new_on_the_first_and_full_mid_month():
    assert calendar.moon(1, 24)['name'] == 'New moon' and calendar.moon(13, 24)['full']
    assert [calendar.moon(d, 24)['full'] for d in (11, 12, 13, 14, 15)] == [False, True, True, True, False]


def test_an_anniversary_is_the_day_the_party_was_created():
    party = Party(created_at=datetime(2024, 3, 9, 12, 0))
    assert calendar.anniversary(party, day_of(2026, 3, 9)) == 2
    assert (
        calendar.anniversary(party, day_of(2026, 3, 10)) == 0 and calendar.anniversary(party, day_of(2024, 3, 9)) == 0
    )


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


def test_the_party_page_shows_the_day_and_the_warden_changes_it(table):
    warden = login(table.test_client(), 1)
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert 'id="party-calendar"' in page and 'Market Day, 1 Mourning 7728' in page and 'party-calendar-edit' in page
    assert warden.post('/party/1/calendar', data={'action': 'next'}).status_code == 302
    assert (
        warden.post('/party/1/calendar', data={'action': 'set', 'year': '7728', 'month': '11', 'day': '12'}).status_code
        == 302
    )
    assert (
        warden.post('/party/1/calendar', data={'action': 'note', 'note': ' Camped  by the river '}).status_code == 302
    )
    assert (
        warden.post('/party/1/calendar', data={'action': 'set', 'year': '7728', 'month': '13', 'day': '1'}).status_code
        == 400
    )
    with table.app_context():
        party = db.session.get(Party, 1)
        assert party.calendar_day == 10 * 24 + 11 and party.calendar_nights == 0  # Next day is not a night camped.
        history = [roll.result for roll in PartyRoll.query.order_by(PartyRoll.id)]
    assert history[0].startswith('A new day: Garden Day, 2 Mourning 7728 · Harvest · ')
    assert history[1] == 'The date is now Resting Day, 12 Bane 7728 · Harvest · The Golden Hind.'
    assert history[2] == 'Resting Day, 12 Bane 7728: Camped by the river'
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert 'The Golden Hind' in page and 'party-holiday' in page and 'is-full' in page  # 12th: a full moon.


def test_the_warden_sets_a_year_before_the_first(table):
    """#596: earlier years are dates too; the day is negative, and the party page and calendar page show it."""
    warden = login(table.test_client(), 1)
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert 'id="calendar-year" name="year" type="number" min="1"' in page
    assert (
        warden.post('/party/1/calendar', data={'action': 'set', 'year': '7700', 'month': '3', 'day': '9'}).status_code
        == 302
    )
    with table.app_context():
        day = db.session.get(Party, 1).calendar_day
    assert day < 0 and 'Lift the Veil' in warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    calendar_page = warden.get(f'/party/1/calendar?day={day}').get_data(as_text=True)
    assert 'Veil 7700' in calendar_page and 'aria-current="date"' in calendar_page
    assert warden.post('/party/1/calendar/notes', data={'day': str(day), 'text': 'Before it all'}).status_code == 302
    assert 'Before it all' in warden.get(f'/party/1/calendar?day={day}').get_data(as_text=True)
    assert warden.post('/party/1/calendar', data={'action': 'next'}).status_code == 302
    with table.app_context():
        assert db.session.get(Party, 1).calendar_day == day + 1
    assert (
        warden.post('/party/1/calendar', data={'action': 'set', 'year': '0', 'month': '1', 'day': '1'}).status_code
        == 400
    )


def test_reclamation_in_a_year_without_it_says_so(table):
    """#595: Reclamation comes once a decade. Picking it in another year (or past its 6th day) explains why, rather than
    a Bad Request, and leaves the day as it was."""
    warden = login(table.test_client(), 1)
    response = warden.post('/party/1/calendar', data={'action': 'set', 'year': '7728', 'month': '0', 'day': '6'})
    assert response.status_code == 302 and response.headers['Location'].endswith('/users/warden/parties/twin-lakes/')
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert 'Reclamation comes once every 10 years, after Sunset: 7728 has none. The next is in 7730.' in page
    warden.post('/party/1/calendar', data={'action': 'set', 'year': '7730', 'month': '0', 'day': '12'})
    assert 'Reclamation has 6 days.' in warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    with table.app_context():
        assert db.session.get(Party, 1).calendar_day == 0 and PartyRoll.query.count() == 0
    assert (
        warden.post('/party/1/calendar', data={'action': 'set', 'year': '7730', 'month': '0', 'day': '6'}).status_code
        == 302
    )
    with table.app_context():
        assert calendar.date(db.session.get(Party, 1).calendar_day, VALD)['leap_day'] == 'Renew'


def test_nights_camped_are_a_tally_and_only_the_warden_changes_the_day(table):
    with table.app_context():
        party = db.session.get(Party, 1)
        party.calendar_nights, party.members = 7, '[]'
        party.created_at = datetime.now(timezone.utc).replace(
            year=datetime.now(timezone.utc).year - 1
        )  # The app counts in UTC.
        line = calendar.advance(party, camped=True, rng=random.Random(1))
        assert party.calendar_nights == 8 and line.startswith('Garden Day, 2 Mourning 7728 · Harvest · ')
        db.session.commit()
    warden = login(table.test_client(), 1)
    page = warden.get('/party/1/calendar').get_data(as_text=True)
    assert '8 nights camped' in page and page.count('class="tally-five"') == 1 and 'tally-3' in page
    assert 'Harvest season' in page[page.index('class="calendar-today"') : page.index('class="party-tally"')]
    # The party page keeps the day, the watch and the moon; the rest is in the calendar its date opens.
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert 'Garden Day, 2 Mourning 7728' in page and 'party-watch' in page and 'party-moon' in page
    assert 'nights camped' not in page and 'Harvest season' not in page
    assert 'Twin Lakes set out 1 year ago today.' in page
    assert login(table.test_client(), 2).post('/party/1/calendar', data={'action': 'next'}).status_code == 403


def test_a_system_without_a_calendar_has_none(table):
    from dataclasses import dataclass
    from kettlewright import GameSystem, Stat, use_system

    @dataclass(frozen=True)
    class Plain(GameSystem):
        key: str = 'plain'
        name: str = 'Plain'
        hit_points: Stat = Stat('hp', 'HP', 'HP')

    with use_system(Plain()):
        with table.test_request_context():
            assert calendar.calendar() is None and calendar.view(db.session.get(Party, 1)) is None
            assert calendar.advance(db.session.get(Party, 1)) is None
        assert login(table.test_client(), 1).post('/party/1/calendar', data={'action': 'next'}).status_code == 404


def test_the_warden_chooses_a_day_count_or_no_calendar(table):
    warden = login(table.test_client(), 1)
    edit = warden.get('/party/edit/warden/twin-lakes').get_data(as_text=True)
    assert 'name="calendar_style"' in edit and 'Vald calendar' in edit and 'Day count' in edit
    assert (
        warden.post(
            '/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'days'}
        ).status_code
        == 200
    )
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    day = page[page.index('id="party-calendar"') : page.index('id="party-nav"')]
    assert 'Day 1' in day and 'Mourning' not in page and 'season' not in day and 'name="number"' in day
    assert warden.post('/party/1/calendar', data={'action': 'set', 'number': '37'}).status_code == 302
    assert warden.post('/party/1/calendar', data={'action': 'next'}).status_code == 302
    assert warden.post('/party/1/calendar', data={'action': 'note', 'note': 'At the ford'}).status_code == 302
    with table.app_context():
        history = [roll.result for roll in PartyRoll.query.order_by(PartyRoll.id)]
        party = db.session.get(Party, 1)
        assert calendar.advance(party, camped=True) == 'Day 39' and party.calendar_nights == 1
        db.session.rollback()
    assert history == ['The date is now Day 37.', 'A new day: Day 38.', 'Day 38: At the ford']

    # Off: nothing on the party page, and no changing it; camping still counts the days, for when it's back on.
    assert (
        warden.post(
            '/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'off'}
        ).status_code
        == 200
    )
    page = warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    assert 'id="party-calendar"' not in page
    assert warden.post('/party/1/calendar', data={'action': 'next'}).status_code == 404
    with table.app_context():
        party = db.session.get(Party, 1)
        assert calendar.advance(party, camped=True) is None and party.calendar_day == 38
    assert (
        warden.post(
            '/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'moon'}
        ).status_code
        == 400
    )


# The calendar page (#581): a month or a year at a time, each day's history and notes.


def test_months_years_and_the_leap_week_on_the_calendar_page():
    assert calendar.months_of(VALD, 7728) == list(range(1, 13)) and calendar.months_of(VALD, 7730)[-1] == 0
    assert calendar.month_of(VALD, 7728, 2) == list(range(24, 48)) and calendar.month_of(VALD, 7729, 0) == []
    assert calendar.month_of(VALD, 7730, 0) == list(range(288 * 3, 288 * 3 + 6))
    assert calendar.neighbours(VALD, 7728, 1) == ((7727, 12), (7728, 2)) and calendar.neighbours(VALD, 1, 1)[0] is None
    assert calendar.neighbours(VALD, 7730, 12) == ((7730, 11), (7730, 0))  # Sunset, then Reclamation.
    assert calendar.neighbours(VALD, 7731, 1) == ((7730, 0), (7731, 2))
    assert calendar.neighbours(VALD, 7729, 12) == ((7729, 11), (7730, 1))


def test_each_new_history_entry_is_dated_with_the_partys_day(table):
    warden = login(table.test_client(), 1)
    warden.post('/party/1/calendar', data={'action': 'note', 'note': 'Set out'})
    warden.post('/party/1/calendar', data={'action': 'next'})
    with table.app_context():
        assert [roll.calendar_day for roll in PartyRoll.query.order_by(PartyRoll.id)] == [0, 1]


def test_the_calendar_page_shows_a_month_today_and_each_days_history(table):
    warden = login(table.test_client(), 1)
    assert 'id="party-calendar-open"' in warden.get('/users/warden/parties/twin-lakes/').get_data(as_text=True)
    warden.post('/party/1/calendar', data={'action': 'set', 'year': '7728', 'month': '2', 'day': '11'})
    with table.app_context():
        db.session.add(PartyRoll(party_id=1, character_name='ann', result='Secret roll', private_user_id=2))
        db.session.commit()
    page = warden.get('/party/1/calendar').get_data(as_text=True)
    assert 'Silence 7728' in page and page.count('<a class="calendar-cell') == 24
    assert 'aria-current="date"' in page and 'Whisper' in page  # 11 Silence: a holiday.
    day = page[page.index('id="calendar-day"') :]
    assert 'Bathing Day, 11 Silence 7728' in day and 'The date is now' in day and 'Secret roll' not in day
    assert 'calendar-make-today' not in day  # Already today.
    other = warden.get('/party/1/calendar?day=3').get_data(as_text=True)
    assert 'Mourning 7728' in other and 'calendar-make-today' in other and 'Dead season begins' in other
    year = warden.get('/party/1/calendar?view=year&year=7730').get_data(as_text=True)
    assert (
        year.count('<section class="calendar-mini') == 13 and 'Reclamation' in year
    )  # A leap year: 12 months and a week.
    assert 'id="calendar-previous"' in warden.get('/party/1/calendar?year=7728&month=1').get_data(as_text=True)
    assert 'id="calendar-previous"' not in warden.get('/party/1/calendar?year=1&month=1').get_data(as_text=True)
    assert warden.get('/party/1/calendar?year=7728&month=13').status_code == 404
    assert 'Mourning 7700' in warden.get('/party/1/calendar?year=7700&month=1').get_data(as_text=True)  # #596.
    assert warden.get('/party/1/calendar?year=0&month=1').status_code == 404
    assert warden.get('/party/1/calendar?year=7729&month=0').status_code == 404  # No leap week that year.


def test_the_warden_makes_a_day_today_from_the_calendar_page(table):
    warden = login(table.test_client(), 1)
    response = warden.post(
        '/party/1/calendar', data={'action': 'set', 'year': '7728', 'month': '3', 'day': '5', 'back': 'calendar'}
    )
    assert response.status_code == 302 and response.headers['Location'].endswith('/party/1/calendar?day=52')


def _join(app, user_id=2):
    from app.models import Character

    with app.app_context():
        db.session.add(
            Character(id=1, name='Ada', background='Scout', owner=user_id, party_id=1, items='[]', containers='[]')
        )
        db.session.get(Party, 1).members = '[1]'
        db.session.commit()


def test_players_and_the_warden_leave_notes_on_a_day(table):
    from app.models import CalendarNote

    _join(table)
    with table.app_context():
        db.session.add(User(id=3, username='cara', email='c@example.com'))
        db.session.commit()
    warden, ann, cara = (login(table.test_client(), i) for i in (1, 2, 3))
    assert ann.post('/party/1/calendar/notes', data={'day': '40', 'text': 'Festival in town?'}).status_code == 302
    assert warden.post('/party/1/calendar/notes', data={'day': '40', 'text': '<b>Yes</b>'}).status_code == 302
    page = ann.get('/party/1/calendar?day=40').get_data(as_text=True)
    day = page[page.index('id="calendar-day"') :]
    assert 'Festival in town?' in day and '&lt;b&gt;Yes&lt;/b&gt;' in day and 'by warden' in day
    assert day.count('calendar-note-delete') == 1  # Only her own.
    assert 'calendar-make-today' not in day and 'is-note' in page
    year = ann.get('/party/1/calendar?view=year&year=7728').get_data(as_text=True)
    assert 'has-notes' in year
    # Not in the party: no calendar, no notes.
    assert cara.get('/party/1/calendar').status_code == 403
    assert cara.post('/party/1/calendar/notes', data={'day': '1', 'text': 'Hi'}).status_code == 403
    assert ann.post('/party/1/calendar/notes', data={'day': '-99999999', 'text': 'Hi'}).status_code == 400
    assert ann.post('/party/1/calendar/notes', data={'day': 'x', 'text': 'Hi'}).status_code == 400
    assert ann.post('/party/1/calendar/notes', data={'day': '2', 'text': '  '}).status_code == 400
    with table.app_context():
        notes = {note.user_id: note.id for note in CalendarNote.query}
    # The writer or the Warden takes a note off; another player can't.
    assert ann.post(f'/party/1/calendar/notes/{notes[1]}/delete').status_code == 403
    assert warden.post(f'/party/1/calendar/notes/{notes[2]}/delete').status_code == 302
    assert ann.post(f'/party/1/calendar/notes/{notes[1]}/delete').status_code == 403
    assert warden.post(f'/party/1/calendar/notes/{notes[1]}/delete').status_code == 302
    with table.app_context():
        assert CalendarNote.query.count() == 0


def test_only_the_warden_gets_the_link_to_the_calendar_settings(table):
    warden, ann = login(table.test_client(), 1), login(table.test_client(), 2)
    link = 'href="/party/edit/warden/twin-lakes#party-calendar-style"'
    for path in ('/party/1/calendar', '/users/warden/parties/twin-lakes/'):
        assert warden.get(path).get_data(as_text=True).count(link) == 1
        assert link not in ann.get(path).get_data(as_text=True)
    assert 'id="party-calendar-style"' in warden.get('/party/edit/warden/twin-lakes').get_data(as_text=True)


def test_a_day_count_calendar_page_and_none_when_off(table):
    warden = login(table.test_client(), 1)
    warden.post('/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'days'})
    warden.post('/party/1/calendar', data={'action': 'set', 'number': '30'})
    page = warden.get('/party/1/calendar').get_data(as_text=True)
    assert 'Days 29–56' in page and page.count('<a class="calendar-cell') == 28 and 'view=year' not in page
    assert 'Day 30' in page[page.index('id="calendar-day"') :]
    assert 'Days 1–28' in warden.get('/party/1/calendar?page=0').get_data(as_text=True)
    warden.post('/party/edit/warden/twin-lakes/save', data={'name': 'Twin Lakes', 'calendar_style': 'off'})
    assert warden.get('/party/1/calendar').status_code == 404
    assert warden.post('/party/1/calendar/notes', data={'day': '1', 'text': 'Hi'}).status_code == 404
