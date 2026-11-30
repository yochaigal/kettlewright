"""A party's day in the game system's calendar (#147): Cairn's is the Vald calendar (system/cairn/content/calendar.json).

A party keeps one number, calendar_day: days since the calendar's first day (1 Mourning 7728). Everything else is read
from it: the weekday, month, year, season, a holiday or festival, the Reclamation leap week (once a decade, after
Sunset), and a moon. Make Camp quietly moves the day on (the party page shows it); the Warden's Next day also rolls
the season's weather into the roll history, and the Warden can set the day or note where the party is.

A Warden can choose, in the party's edit form, a plain day count instead ("Day 37": no names, seasons or holidays) or
no calendar at all. A game system without a calendar table offers only those two.

A few small things to notice, nothing to set up: a holiday's name on its day, the moon's phase (a full moon glows),
a tally of the nights camped, and a candle on the party's anniversary.
"""
import random
from datetime import datetime, timezone

from flask_babel import gettext as _, pgettext

from kettlewright import system

MOONS = ('fa-circle', 'fa-moon', 'fa-circle-half-stroke', 'fa-moon', 'fa-circle', 'fa-moon', 'fa-circle-half-stroke',
         'fa-moon')  # Icons for the 8 phases; the template says which is full.
PHASES = ('New moon', 'Waxing crescent', 'First quarter', 'Waxing gibbous', 'Full moon', 'Waning gibbous',
          'Last quarter', 'Waning crescent')


def calendar():
    """The game system's calendar table, or None."""
    data = system().content.load('calendar', None)
    return data if isinstance(data, dict) and data.get('months') else None


def name(text):
    return pgettext('vald calendar', text) if text else text


STYLES = ('', 'days', 'off')  # The game system's calendar, a day count, none.
MOON_DAYS = 28                 # The day count's moon.


def mode(party):
    """What the party page shows: 'system' (the game system's calendar), 'days' (a day count) or 'off'."""
    style = getattr(party, 'calendar_style', '') or ''
    if style in ('days', 'off'):
        return style
    return 'system' if calendar() else 'off'


def day_count(day):
    return _('Day %(num)d', num=(day or 0) + 1)


def today(party):
    """The party's day in words: 'Song Day, 3 Silence 7728' or 'Day 4'."""
    if mode(party) == 'system':
        return describe(date(party.calendar_day))
    return day_count(party.calendar_day)


def year_length(data, year):
    leap = data.get('leap') or {}
    extra = len(leap.get('days') or []) if leap.get('every') and year % leap['every'] == 0 else 0
    return len(data['months']) * data['month_days'] + extra


def date(day, data=None):
    """The date of a party's calendar_day: {'year', 'month' (1-12, or 0 in the leap week), 'day', 'weekday',
    'month_name', 'season', 'holidays', 'moon', 'leap_day'}; None without a calendar."""
    data = data or calendar()
    if data is None:
        return None
    year, remaining = data['year'], max(0, day or 0)
    while remaining >= year_length(data, year):
        remaining -= year_length(data, year)
        year += 1
    month_days, months = data['month_days'], len(data['months'])
    if remaining >= months * month_days:  # The leap week, after the last month: no month, its own day names.
        index = remaining - months * month_days
        leap_day = data['leap']['days'][index]
        return {'year': year, 'month': 0, 'day': index + 1, 'weekday': data['weekdays'][index % len(data['weekdays'])],
                'month_name': data['leap']['name'], 'leap_day': leap_day, 'season': season(data, months, month_days),
                'holidays': [], 'moon': moon(index + 1, month_days)}
    month, day_of_month = remaining // month_days + 1, remaining % month_days + 1
    return {'year': year, 'month': month, 'day': day_of_month,
            'weekday': data['weekdays'][(day_of_month - 1) % len(data['weekdays'])],
            'month_name': data['months'][month - 1], 'leap_day': None, 'season': season(data, month, day_of_month),
            'holidays': holidays(data, month, day_of_month), 'season_begins': season_begins(data, month, day_of_month),
            'moon': moon(day_of_month, month_days)}


def season(data, month, day):
    """The season on this date: the last to begin by it (the year's first days are still the last season's)."""
    seasons = data.get('seasons') or []
    current = seasons[-1]['name'] if seasons else None
    for entry in seasons:
        if (entry['month'], entry['day']) <= (month, day):
            current = entry['name']
    return current


def season_begins(data, month, day):
    return next((entry['name'] for entry in data.get('seasons') or [] if (entry['month'], entry['day']) == (month, day)),
                None)


def holidays(data, month, day):
    """The holidays and festivals on this date (a festival may last several days)."""
    return [entry for entry in data.get('holidays') or []
            if entry['month'] == month and entry['day'] <= day < entry['day'] + entry.get('days', 1)]


def moon(day_of_month, month_days):
    """A moon for the day: new on the 1st, full in the middle of the month, 8 phases. (Vald's calendar has no moons:
    a small joy to notice.)"""
    phase = round((day_of_month - 1) / month_days * 8) % 8 if month_days else 4
    return {'phase': phase, 'full': phase == 4, 'icon': MOONS[phase], 'name': PHASES[phase]}


def describe(when):
    """'Song Day, 3 Silence 7728' (or 'Remember, Reclamation 7730'), in the reader's language."""
    if when['leap_day']:
        return _('%(day)s, %(week)s %(year)s', day=name(when['leap_day']), week=name(when['month_name']),
                 year=when['year'])
    return _('%(weekday)s, %(day)s %(month)s %(year)s', weekday=name(when['weekday']), day=when['day'],
             month=name(when['month_name']), year=when['year'])


def day_line(when, weather=None):
    """The roll history's line for a new day: the date, the season, a holiday, the weather."""
    parts = [describe(when), name(when['season'])]
    if when.get('season_begins'):
        parts.append(_('%(season)s season begins', season=name(when['season_begins'])))
    parts += [name(holiday['name']) for holiday in when['holidays']]
    if weather:
        parts.append(name(weather))
    return ' · '.join(part for part in parts if part)


def advance(party, camped=False, rng=random):
    """The next day (Make Camp moves it on, whatever the party page shows, so turning the calendar back on finds the
    party where it is). Returns the history line: the date and the season's weather, rolled, or 'Day 38'; None when
    the calendar is off."""
    party.calendar_day = (party.calendar_day or 0) + 1
    if camped:
        party.calendar_nights = (party.calendar_nights or 0) + 1
    kind = mode(party)
    if kind == 'days':
        return day_count(party.calendar_day)
    if kind != 'system':
        return None
    data = calendar()
    when = date(party.calendar_day, data)
    table = (data.get('weather') or {}).get(when['season']) or []
    weather = table[rng.randint(1, len(table)) - 1] if table else None
    return day_line(when, weather)


def day_number(data, year, month, day):
    """The calendar_day of a date, or None if it isn't one (month 0 is the leap week)."""
    if year < data['year'] or not isinstance(day, int):
        return None
    total = sum(year_length(data, y) for y in range(data['year'], year))
    if month == 0:
        days = len((data.get('leap') or {}).get('days') or [])
        if not (year_length(data, year) > len(data['months']) * data['month_days'] and 1 <= day <= days):
            return None
        return total + len(data['months']) * data['month_days'] + day - 1
    if not (1 <= month <= len(data['months']) and 1 <= day <= data['month_days']):
        return None
    return total + (month - 1) * data['month_days'] + day - 1


def anniversary(party, today=None):
    """Years since the party was created, if today is its anniversary (and it has had one), else 0."""
    created = party.created_at
    if created is None:
        return 0
    today = today or datetime.now(timezone.utc).date()
    years = today.year - created.year
    return years if years > 0 and (today.month, today.day) == (created.month, created.day) else 0


def view(party):
    """What the party page shows (partial/partyview/calendar.html), in the reader's language; None when it's off."""
    kind = mode(party)
    if kind == 'off':
        return None
    phases = {'New moon': _('New moon'), 'Waxing crescent': _('Waxing crescent'), 'First quarter': _('First quarter'),
              'Waxing gibbous': _('Waxing gibbous'), 'Full moon': _('Full moon'), 'Waning gibbous': _('Waning gibbous'),
              'Last quarter': _('Last quarter'), 'Waning crescent': _('Waning crescent')}
    if kind == 'days':
        day = party.calendar_day or 0
        sky = moon(day % MOON_DAYS + 1, MOON_DAYS)
        return {'days': True, 'number': day + 1, 'text': day_count(day), 'season': None, 'holidays': [],
                'moon': dict(sky, label=phases[sky['name']]), 'nights': party.calendar_nights or 0,
                'anniversary': anniversary(party)}
    data = calendar()
    when = date(party.calendar_day, data)
    return {'days': False, 
        'when': when, 'text': describe(when), 'season': name(when['season']),
        'holidays': [{'name': name(h['name']), 'when': name(h['when']), 'description': name(h['description'])}
                     for h in when['holidays']],
        'moon': dict(when['moon'], label=phases[when['moon']['name']]),
        'nights': party.calendar_nights or 0, 'anniversary': anniversary(party),
        'months': [(index, name(month)) for index, month in enumerate(data['months'], 1)],
        'leap_name': name((data.get('leap') or {}).get('name')), 'month_days': data['month_days'], 'first_year': data['year'],
    }
