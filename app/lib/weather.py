"""The weather of a party's day, kept on the party's current day. A party on the game system's calendar rolls the
calendar's own table (Cairn's Weather in Vald, a d6 for each season: calendar.json's "weather"); one on a day count, or
with no calendar, rolls the Player's Guide's (the one in Tools), which also says what the weather does to a journey.

Party.weather is {'day', 'season', 'kind'}: the calendar_day it is for (another day has no weather until it is rolled),
the season and the weather, as its table names them in English ('Harvest', 'Light rain'; 'Fall', 'Unpleasant').
view() and line() say them in the reader's language.

A new day rolls its weather by itself when the season is known: the calendar's, or, without one, the season the Warden
last rolled for. What it does to a journey is the Warden's to apply: nothing changes the travel rolls.
"""

from __future__ import annotations

import random
from typing import Any, TYPE_CHECKING

from flask_babel import _

from app.lib.translations import translate_term

if TYPE_CHECKING:
    from random import Random
    from types import ModuleType

    from app.models.party import Party

ICONS = {
    # The Player's Guide's kinds.
    'Nice': 'fa-sun',
    'Fair': 'fa-cloud-sun',
    'Unpleasant': 'fa-cloud-rain',
    'Inclement': 'fa-cloud-showers-heavy',
    'Extreme': 'fa-wind',
    'Catastrophic': 'fa-tornado',
    # Weather in Vald.
    'Cold and clear': 'fa-sun',
    'Frosty mornings': 'fa-snowflake',
    'Overcast skies': 'fa-cloud',
    'Light snow': 'fa-snowflake',
    'Snow showers': 'fa-snowflake',
    'Freezing rain': 'fa-cloud-showers-heavy',
    'Hot and sunny': 'fa-sun',
    'Warm and sunny': 'fa-sun',
    'Warm and breezy': 'fa-wind',
    'Hot and humid': 'fa-temperature-high',
    'Occasional heatwave': 'fa-temperature-high',
    'Dry and windy': 'fa-wind',
    'Light rain': 'fa-cloud-rain',
    'Overcast': 'fa-cloud',
    'Breezy': 'fa-wind',
    'Heavy rain': 'fa-cloud-showers-heavy',
    'Thunderstorms': 'fa-cloud-bolt',
    'Occasional showers': 'fa-cloud-sun-rain',
    'Mild and sunny': 'fa-sun',
    'Cool and clear': 'fa-sun',
}


def _calendar_table(party: Party) -> dict[str, list[str]] | None:
    """The weather of the calendar the party keeps ({season: what a die gives}); None on a day count or without one."""
    from app.lib import calendar

    return (calendar.loaded().get('weather') or None) if calendar.mode(party) == 'system' else None


def _guide_table(translated: bool = False) -> dict[str, Any] | None:
    """The Player's Guide's Weather table ({'Types': {season: kinds}, 'Difficulty': {kind: effect}}), or None."""
    from app.lib.tool_tables import load_tables

    data = load_tables(translated).get('Weather')
    return data if isinstance(data, dict) and data.get('Types') and data.get('Difficulty') else None


def seasons(party: Party) -> dict[str, list[str]]:
    """The table the party rolls on: {season: what a die gives}; {} if the game system has none."""
    return _calendar_table(party) or (_guide_table() or {}).get('Types') or {}


def kinds(party: Party) -> list[str]:
    """Every weather the party's day can have: the calendar's, the season's own first, or the Guide's, by difficulty."""
    table = _calendar_table(party)
    if table is None:
        return list((_guide_table() or {}).get('Difficulty') or {})
    return list(dict.fromkeys(kind for row in [table.get(season(party) or '', []), *table.values()] for kind in row))


def label(party: Party, term: str) -> str:
    """A season's or a weather's name in the reader's language, as the calendar or Tools says it."""
    from app.lib import calendar
    from app.lib.generator_labels import TERMS

    if _calendar_table(party):
        return calendar.name(term) or term
    context, text = TERMS.get(term, (None, term))
    return translate_term(text, context)


def season(party: Party) -> str | None:
    """The season to roll for: the calendar's, else the last one the Warden chose."""
    from app.lib import calendar

    if _calendar_table(party):
        found = calendar.date(party.calendar_day, calendar.loaded())['season']
    else:
        found = (party.weather or {}).get('season')
    return found if found in seasons(party) else None


def set_kind(party: Party, kind: str, season_name: str | None = None) -> dict[str, Any]:
    """Give the party's day this weather; ValueError if its table has no such one."""
    if kind not in kinds(party):
        raise ValueError('No such weather.')
    weather = {'day': party.calendar_day or 0, 'season': season_name or season(party), 'kind': kind}
    party.weather = weather
    return weather


def roll(party: Party, season_name: str | None = None, rng: ModuleType | Random = random) -> dict[str, Any] | None:
    """Roll the day's weather for a season (the day's own by default). None when the season isn't known; ValueError if
    the table has no such season."""
    table = seasons(party)
    chosen = season_name or season(party)
    if not table or chosen is None:
        return None
    if chosen not in table:
        raise ValueError('No such season.')
    return set_kind(party, table[chosen][rng.randint(1, len(table[chosen])) - 1], chosen)


def today(party: Party) -> dict[str, Any] | None:
    """What Party.weather says of the party's current day, or None (not rolled, another day's, or from the table of a
    calendar the party no longer keeps)."""
    saved = party.weather
    if not saved or saved.get('day') != (party.calendar_day or 0) or saved.get('kind') not in kinds(party):
        return None
    return saved


def view(party: Party) -> dict[str, Any] | None:
    """The day's weather for the party page: {'text', 'icon', 'effect'}, or None. The effect on a journey is '' for the
    calendar's weather: its table gives none."""
    saved = today(party)
    if saved is None:
        return None
    details = {} if _calendar_table(party) else (_guide_table(translated=True) or {})['Difficulty'][saved['kind']]
    return {
        'text': label(party, saved['kind']),
        'icon': ICONS.get(saved['kind'], 'fa-cloud'),
        'effect': details.get('Effect', ''),
    }


def panel(party: Party) -> dict[str, Any] | None:
    """What the Warden's controls need: the day's weather, and the seasons and weathers to choose from; None if the
    game system has no table."""
    if not seasons(party):
        return None
    return {
        'today': view(party),
        'season': season(party),
        'seasons': [(key, label(party, key)) for key in seasons(party)],
        'kinds': [(key, label(party, key)) for key in kinds(party)],
        'kind': (today(party) or {}).get('kind'),
    }


def line(party: Party) -> str:
    """The roll history's line for weather the Warden rolled or chose."""
    shown = view(party)
    if shown is None:
        return ''
    return _('Weather: %(weather)s. %(effect)s', weather=shown['text'], effect=shown['effect']).strip()
