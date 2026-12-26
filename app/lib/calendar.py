"""A party's day in the game system's calendar (#147): Cairn's is the Vald calendar (system/cairn/content/calendar.json).

A party keeps one number, calendar_day: days since the calendar's first day (1 Mourning 7728), negative before it (back
to year 1). Everything else is read from it: the weekday, month, year, season, a holiday or festival, the Reclamation
leap week (once a decade, after Sunset), and a moon. Make Camp quietly moves the day on (the party page shows it); the Warden's Next day also rolls
the season's weather into the roll history, and the Warden can set the day or note where the party is.

A Warden can choose, in the party's edit form, a plain day count instead ("Day 37": no names, seasons or holidays) or
no calendar at all. A game system without a calendar table offers only those two.

A few small things to notice, nothing to set up: a holiday's name on its day, the moon's phase (a full moon glows),
a tally of the nights camped, and a candle on the party's anniversary.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone

from flask_babel import gettext as _, pgettext

from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.party import Party
    from datetime import date as Date
    from random import Random
    from types import ModuleType

MOONS = (
    'fa-circle',
    'fa-moon',
    'fa-circle-half-stroke',
    'fa-moon',
    'fa-circle',
    'fa-moon',
    'fa-circle-half-stroke',
    'fa-moon',
)  # Icons for the 8 phases; the template says which is full.
PHASES = (
    'New moon',
    'Waxing crescent',
    'First quarter',
    'Waxing gibbous',
    'Full moon',
    'Waning gibbous',
    'Last quarter',
    'Waning crescent',
)


def calendar() -> dict[str, Any] | None:
    """The game system's calendar table, or None."""
    data = system().content.load('calendar', None)
    return data if isinstance(data, dict) and data.get('months') else None


def loaded() -> dict[str, Any]:
    """The game system's calendar table, where the caller has checked there is one (mode 'system')."""
    data = calendar()
    if data is None:
        raise LookupError('The game system has no calendar.')
    return data


def name(text: str | None) -> str | None:
    return pgettext('vald calendar', text) if text else text


STYLES = ('', 'days', 'off')  # The game system's calendar, a day count, none.
MOON_DAYS = 28  # The day count's moon.


def mode(party: Party) -> str:
    """What the party page shows: 'system' (the game system's calendar), 'days' (a day count) or 'off'."""
    style = getattr(party, 'calendar_style', '') or ''
    if style in ('days', 'off'):
        return style
    return 'system' if calendar() else 'off'


def day_count(day: int) -> str:
    return _('Day %(num)d', num=(day or 0) + 1)


def today(party: Party) -> str:
    """The party's day in words: 'Song Day, 3 Silence 7728' or 'Day 4'."""
    if mode(party) == 'system':
        return describe(date(party.calendar_day))
    return day_count(party.calendar_day)


def year_length(data: dict[str, Any], year: int) -> int:
    leap = data.get('leap') or {}
    extra = len(leap.get('days') or []) if leap.get('every') and year % leap['every'] == 0 else 0
    return len(data['months']) * data['month_days'] + extra


FIRST_YEAR = 1  # A party can go back before the calendar's first day (#596), as far as year 1.


def is_leap(data: dict[str, Any], year: int) -> bool:
    return year_length(data, year) > len(data['months']) * data['month_days']


def year_start(data: dict[str, Any], year: int) -> int:
    """The calendar_day of the first day of a year: negative before the calendar's first year (#596)."""
    leap = data.get('leap') or {}
    every, extra = leap.get('every'), len(leap.get('days') or [])
    days = (year - data['year']) * len(data['months']) * data['month_days']
    if every and extra:  # The leap years from the first year up to this one (or back to it, counted negative).
        days += extra * ((year - 1) // every - (data['year'] - 1) // every)
    return days


def first_day(data: dict[str, Any] | None = None) -> int:
    """The earliest calendar_day a party can be on: 1st of the first month of year 1."""
    data = data or calendar()
    return year_start(data, FIRST_YEAR) if data else 0


def earliest(party: Party) -> int:
    """The earliest calendar_day to offer this party: the calendar's first, or Day 1 of a day count (or the party's own
    day, if the game system's calendar took it back before that, #596)."""
    return first_day() if mode(party) == 'system' else min(0, party.calendar_day or 0)


def date(day: int, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """The date of a party's calendar_day: {'year', 'month' (1-12, or 0 in the leap week), 'day', 'weekday',
    'month_name', 'season', 'holidays', 'moon', 'leap_day'}. Days before the calendar's first are negative (#596).
    Needs a calendar: the game system's when data is None (LookupError without one)."""
    data = data or loaded()
    day = day or 0
    leap = data.get('leap') or {}
    average = len(data['months']) * data['month_days'] + (
        len(leap.get('days') or []) / leap['every'] if leap.get('every') else 0
    )
    year = data['year'] + int(day // average)
    while year_start(data, year) > day:
        year -= 1
    while year_start(data, year + 1) <= day:
        year += 1
    remaining = day - year_start(data, year)
    month_days, months = data['month_days'], len(data['months'])
    if remaining >= months * month_days:  # The leap week, after the last month: no month, its own day names.
        index = remaining - months * month_days
        leap_day = data['leap']['days'][index]
        return {
            'year': year,
            'month': 0,
            'day': index + 1,
            'weekday': data['weekdays'][index % len(data['weekdays'])],
            'month_name': data['leap']['name'],
            'leap_day': leap_day,
            'season': season(data, months, month_days),
            'holidays': [],
            'moon': moon(index + 1, month_days),
        }
    month, day_of_month = remaining // month_days + 1, remaining % month_days + 1
    return {
        'year': year,
        'month': month,
        'day': day_of_month,
        'weekday': data['weekdays'][(day_of_month - 1) % len(data['weekdays'])],
        'month_name': data['months'][month - 1],
        'leap_day': None,
        'season': season(data, month, day_of_month),
        'holidays': holidays(data, month, day_of_month),
        'season_begins': season_begins(data, month, day_of_month),
        'moon': moon(day_of_month, month_days),
    }


def season(data: dict[str, Any], month: int, day: int) -> str | None:
    """The season on this date: the last to begin by it (the year's first days are still the last season's)."""
    seasons = data.get('seasons') or []
    current = seasons[-1]['name'] if seasons else None
    for entry in seasons:
        if (entry['month'], entry['day']) <= (month, day):
            current = entry['name']
    return current


def season_begins(data: dict[str, Any], month: int, day: int) -> str | None:
    return next(
        (entry['name'] for entry in data.get('seasons') or [] if (entry['month'], entry['day']) == (month, day)), None
    )


def holidays(data: dict[str, Any], month: int, day: int) -> list[dict[str, Any]]:
    """The holidays and festivals on this date (a festival may last several days)."""
    return [
        entry
        for entry in data.get('holidays') or []
        if entry['month'] == month and entry['day'] <= day < entry['day'] + entry.get('days', 1)
    ]


def moon(day_of_month: int, month_days: int) -> dict[str, Any]:
    """A moon for the day: new on the 1st, full in the middle of the month, 8 phases. (Vald's calendar has no moons:
    a small joy to notice.)"""
    phase = round((day_of_month - 1) / month_days * 8) % 8 if month_days else 4
    return {'phase': phase, 'full': phase == 4, 'icon': MOONS[phase], 'name': PHASES[phase]}


def describe(when: dict[str, Any]) -> str:
    """'Song Day, 3 Silence 7728' (or 'Remember, Reclamation 7730'), in the reader's language."""
    if when['leap_day']:
        return _(
            '%(day)s, %(week)s %(year)s', day=name(when['leap_day']), week=name(when['month_name']), year=when['year']
        )
    return _(
        '%(weekday)s, %(day)s %(month)s %(year)s',
        weekday=name(when['weekday']),
        day=when['day'],
        month=name(when['month_name']),
        year=when['year'],
    )


def day_line(when: dict[str, Any], weather: str | None = None) -> str:
    """The roll history's line for a new day: the date, the season, a holiday, the weather (in the reader's words)."""
    parts = [describe(when), name(when['season'])]
    if when.get('season_begins'):
        parts.append(_('%(season)s season begins', season=name(when['season_begins'])))
    parts += [name(holiday['name']) for holiday in when['holidays']]
    if weather:
        parts.append(weather)
    return ' · '.join(part for part in parts if part)


def advance(party: Party, camped: bool = False, rng: ModuleType | Random = random) -> str | None:
    """The next day (Make Camp moves it on, whatever the party page shows, so turning the calendar back on finds the
    party where it is). The new day's weather is rolled too, when its season is known (app/lib/weather.py). Returns the
    history line: the date and the weather, or 'Day 38'; None when the calendar is off."""
    from app.lib import weather

    party.calendar_day = (party.calendar_day or 0) + 1
    party.calendar_watch = 0  # A new day starts in the morning (#604).
    if camped:
        party.calendar_nights = (party.calendar_nights or 0) + 1
    kind = mode(party)
    weather.roll(party, rng=rng)
    shown = weather.view(party)
    if kind == 'days':
        return ' · '.join([day_count(party.calendar_day)] + ([shown['text']] if shown else []))
    if kind != 'system':
        return None
    data = loaded()
    when = date(party.calendar_day, data)
    return day_line(when, shown['text'] if shown else None)


# The three watches of a day (#604), in the Wilderness procedures: each character takes one action per watch.
WATCHES = ('morning', 'afternoon', 'night')
WATCH_ICONS = {'morning': 'fa-sun', 'afternoon': 'fa-cloud-sun', 'night': 'fa-moon'}


def watch(party: Party) -> str:
    """The party's watch of the day: 'morning', 'afternoon' or 'night'."""
    index = getattr(party, 'calendar_watch', 0) or 0
    return WATCHES[index] if 0 <= index < len(WATCHES) else WATCHES[0]


def watch_name(key: str) -> str:
    return {'morning': _('Morning watch'), 'afternoon': _('Afternoon watch'), 'night': _('Night watch')}[key]


def next_watch(party: Party, rng: ModuleType = random) -> str:
    """The party spends its watch (Travel, or the Warden's Next watch). After the night a new day begins (not camped:
    Make Camp is the rest). Returns the history line: the new watch, or the new day."""
    index = WATCHES.index(watch(party))
    if index + 1 < len(WATCHES):
        party.calendar_watch = index + 1
        return _('Now: %(watch)s.', watch=watch_name(WATCHES[index + 1]))
    day = advance(party, rng=rng)
    return _('A new day: %(day)s.', day=day) if day else _('Now: %(watch)s.', watch=watch_name(WATCHES[0]))


def day_number(data: dict[str, Any], year: int, month: int, day: int) -> int | None:
    """The calendar_day of a date, or None if it isn't one (month 0 is the leap week)."""
    if not isinstance(year, int) or year < FIRST_YEAR or not isinstance(day, int):
        return None
    total = year_start(data, year)
    if month == 0:
        days = len((data.get('leap') or {}).get('days') or [])
        if not (is_leap(data, year) and 1 <= day <= days):
            return None
        return total + len(data['months']) * data['month_days'] + day - 1
    if not (1 <= month <= len(data['months']) and 1 <= day <= data['month_days']):
        return None
    return total + (month - 1) * data['month_days'] + day - 1


def not_a_date(data: dict[str, Any], year: int, month: int, day: int) -> str | None:
    """Why a date the Warden picked isn't one, in words (#595): the leap week in a year without one, or past its last
    day; else None (any other date the form offers is one)."""
    leap = data.get('leap') or {}
    if month != 0 or not leap.get('days'):
        return None
    if year >= FIRST_YEAR and not is_leap(data, year):
        every = leap['every']
        return _(
            '%(week)s comes once every %(every)d years, after %(month)s: %(year)d has none. The next is in %(next)d.',
            week=name(leap['name']),
            every=every,
            month=name(data['months'][-1]),
            year=year,
            next=(year // every + 1) * every,
        )
    if day > len(leap['days']):
        return _('%(week)s has %(num)d days.', week=name(leap['name']), num=len(leap['days']))
    return None


def anniversary(party: Party, today: Date | None = None) -> int:
    """Years since the party was created, if today is its anniversary (and it has had one), else 0."""
    created = party.created_at
    if created is None:
        return 0
    today = today or datetime.now(timezone.utc).date()
    years = today.year - created.year
    return years if years > 0 and (today.month, today.day) == (created.month, created.day) else 0


def phase(key: str) -> str:
    """A moon phase's name in the reader's language."""
    return {
        'New moon': _('New moon'),
        'Waxing crescent': _('Waxing crescent'),
        'First quarter': _('First quarter'),
        'Waxing gibbous': _('Waxing gibbous'),
        'Full moon': _('Full moon'),
        'Waning gibbous': _('Waning gibbous'),
        'Last quarter': _('Last quarter'),
        'Waning crescent': _('Waning crescent'),
    }[key]


def view(party: Party) -> dict[str, Any] | None:
    """What the party page shows (partial/partyview/calendar.html), in the reader's language; None when it's off."""
    from app.lib import weather

    kind = mode(party)
    if kind == 'off':
        return None
    if kind == 'days':
        day = party.calendar_day or 0
        sky = moon(day % MOON_DAYS + 1, MOON_DAYS)
        return {
            'days': True,
            'number': day + 1,
            'text': day_count(day),
            'season': None,
            'holidays': [],
            'moon': dict(sky, label=phase(sky['name'])),
            'nights': party.calendar_nights or 0,
            'anniversary': anniversary(party),
            'weather': weather.view(party),
        }
    data = loaded()
    when = date(party.calendar_day, data)
    return {
        'days': False,
        'when': when,
        'text': describe(when),
        'season': name(when['season']),
        'holidays': [
            {'name': name(h['name']), 'when': name(h['when']), 'description': name(h['description'])}
            for h in when['holidays']
        ],
        'moon': dict(when['moon'], label=phase(when['moon']['name'])),
        'nights': party.calendar_nights or 0,
        'anniversary': anniversary(party),
        'weather': weather.view(party),
        'months': [(index, name(month)) for index, month in enumerate(data['months'], 1)],
        'leap_name': name((data.get('leap') or {}).get('name')),
        'month_days': data['month_days'],
        'first_year': FIRST_YEAR,
    }


# The calendar page (#581): the party's calendar a month or a year at a time, what happened on each day (the roll
# history since it began counting days) and the notes the Warden and players leave on a day, past or to come.
PAGE_DAYS = MOON_DAYS  # The day count's "month": a moon of 28 days, a week of 7 to a row.


def months_of(data: dict[str, Any], year: int) -> list[int]:
    """The months of a year, in order: 1 to 12, then the leap week (0) in a leap year."""
    months = list(range(1, len(data['months']) + 1))
    return months + [0] if is_leap(data, year) else months


def month_of(data: dict[str, Any], year: int, month: int) -> list[int]:
    """The calendar_days of a month (or of the leap week), in order; [] if it isn't one."""
    first = day_number(data, year, month, 1)
    if first is None:
        return []
    length = len(data['leap']['days']) if month == 0 else data['month_days']
    return list(range(first, first + length))


def neighbours(data: dict[str, Any], year: int, month: int) -> tuple[tuple[int, int] | None, tuple[int, int]]:
    """The months before and after this one, as (year, month); None before the calendar's first."""
    order = [(year - 1, m) for m in months_of(data, year - 1)] if year > FIRST_YEAR else []
    order += [(year, m) for m in months_of(data, year)] + [(year + 1, m) for m in months_of(data, year + 1)]
    index = order.index((year, month))
    return (order[index - 1] if index else None), order[index + 1]


def month_name(data: dict[str, Any], month: int) -> str:
    return name(data['leap']['name'] if month == 0 else data['months'][month - 1]) or ''


def cell(day: int, data: dict[str, Any], today: int) -> dict[str, Any]:
    """One day in the grid: its number, the moon, holidays, a season beginning, and whether it's today or still to
    come."""
    when = date(day, data)
    return {
        'day': day,
        'number': when['day'],
        'today': day == today,
        'future': day > today,
        'label': describe(when),
        'weekday': name(when['leap_day'] or when['weekday']),
        'moon': when['moon'],
        'holidays': [name(h['name']) for h in when['holidays']],
        'season_begins': name(when.get('season_begins')),
    }


def count_cell(day: int, today: int) -> dict[str, Any]:
    sky = moon(day % MOON_DAYS + 1, MOON_DAYS)
    return {
        'day': day,
        'number': day + 1,
        'today': day == today,
        'future': day > today,
        'label': day_count(day),
        'weekday': None,
        'moon': sky,
        'holidays': [],
        'season_begins': None,
    }


def page(
    party: Party,
    year: int | None = None,
    month: int | None = None,
    number: int | None = None,
    selected: int | None = None,
    show: str = 'month',
) -> dict[str, Any] | None:
    """What the calendar page shows (main/party_calendar.html): a month of the game system's calendar (or a year of
    them), or a moon of the day count. year/month (or number, the day count's page) pick it; else the selected day's,
    else today's. None when the calendar is off or the month isn't one."""
    kind = mode(party)
    if kind == 'off':
        return None
    today = party.calendar_day or 0
    if kind == 'days':
        if number is None:
            number = (selected if selected is not None else today) // PAGE_DAYS
        if number < min(0, today // PAGE_DAYS):  # A day count from before the calendar's first day (#596).
            return None
        days = list(range(number * PAGE_DAYS, (number + 1) * PAGE_DAYS))
        return {
            'days': True,
            'show': 'month',
            'today': today,
            'number': number,
            'columns': 7,
            'title': _('Days %(first)d–%(last)d', first=days[0] + 1, last=days[-1] + 1),
            'previous': {'page': number - 1} if number > min(0, today // PAGE_DAYS) else None,
            'next': {'page': number + 1},
            'cells': [count_cell(day, today) for day in days],
            'weekdays': [],
        }
    data = loaded()
    if year is None or (month is None and show == 'month'):
        when = date(selected if selected is not None else today, data)
        year = when['year'] if year is None else year
        month = when['month'] if month is None else month
    if year < FIRST_YEAR:
        return None
    weekdays = [name(day) for day in data['weekdays']]
    if show == 'year':
        months = [
            {
                'month': m,
                'name': month_name(data, m),
                'leap': m == 0,
                'cells': [cell(day, data, today) for day in month_of(data, year, m)],
            }
            for m in months_of(data, year)
        ]
        return {
            'days': False,
            'show': 'year',
            'today': today,
            'year': year,
            'title': str(year),
            'calendar_name': name(data.get('name')),
            'weekdays': weekdays,
            'columns': len(weekdays),
            'previous': {'year': year - 1} if year > FIRST_YEAR else None,
            'next': {'year': year + 1},
            'months': months,
        }
    assert month is not None  # Set from the selected day above when the month page has none.
    days = month_of(data, year, month)
    if not days:
        return None
    before, after = neighbours(data, year, month)
    return {
        'days': False,
        'show': 'month',
        'today': today,
        'year': year,
        'month': month,
        'title': _('%(month)s %(year)s', month=month_name(data, month), year=year),
        'calendar_name': name(data.get('name')),
        'weekdays': weekdays,
        'columns': len(weekdays),
        'previous': {'year': before[0], 'month': before[1]} if before else None,
        'next': {'year': after[0], 'month': after[1]},
        'cells': [cell(day, data, today) for day in days],
    }


def heading(party: Party, day: int) -> str:
    """A day's heading on the calendar page: 'Song Day, 3 Silence 7728' or 'Day 4'."""
    if mode(party) == 'system':
        return describe(date(day))
    return day_count(day)
