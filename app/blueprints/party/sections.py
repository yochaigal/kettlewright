"""The party page's sections besides Characters. Each is asked for when it is first opened (party_sections.js): together
they took most of the page's time, and most visits only look at the characters."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from flask import abort, make_response, render_template, request
from flask.typing import ResponseReturnValue
from flask_login import current_user, login_required

from app.lib.party_procedures import wilderness_mounts
from app.lib.party_utils import party_characters
from app.lib.token_form import TokenForm
from app.lib.travel import travel_choices
from app.models import PartyRoll
from kettlewright import system

from .common import board_party, party, watch_view

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.models import Party


def procedures(target: Party) -> dict[str, Any]:
    """The Warden's Actions: the wilderness's (the party's watch, the day's weather, Travel on its maps) and the
    dungeon's."""
    from app.lib import weather

    characters = party_characters(target)
    context = {'characters': characters, 'wilderness_mounts': wilderness_mounts(target, characters)}
    if system().has('wilderness'):
        context |= {
            'party_watch': watch_view(target),
            'weather_panel': weather.panel(target),
            'travel_maps': travel_choices(target),
        }
    return context


def monsters(target: Party) -> dict[str, Any]:
    """The party's monsters. Those to add load when their dialog opens (companions.monster_choices)."""
    from app.lib.module_monsters import campaign_monsters

    return {'module_monsters': campaign_monsters(target.campaign, target.monster_art), 'lazy_choices': True}


def journal(target: Party) -> dict[str, Any]:
    """The party's journal (#655): its entries, its author filter, and its composer's choices (who to write as, which
    day: ?journal_day= from the calendar picks one)."""
    from app.lib import journal as party_journal

    asked = request.args.get('journal_day', '')
    digits = asked[1:] if asked.startswith('-') else asked
    picked = int(asked) if digits.isdigit() and len(digits) < 8 else None
    return {
        'journal': party_journal.thread(target, current_user.id),
        'journal_authors': party_journal.authors(target),
        'journal_voices': party_journal.voices(target, current_user.id),
        'journal_days': party_journal.day_choices(target, picked),
        'journal_picked': picked,
    }


def jobs(target: Party) -> dict[str, Any]:
    """The campaign's job board (#465)."""
    from app.lib.campaigns import known_entries
    from app.lib.jobs import board

    if target.campaign is None:
        abort(404)
    return {'jobs': board(target.campaign, target), 'known_ids': set(known_entries(target.id))}


def roll_history(target: Party) -> dict[str, Any]:
    return {'rolls': PartyRoll.latest(target.id, current_user.id)}


# By the id of its panel on the page: its template, what it shows, and whether it is only for the Warden.
SECTIONS: dict[str, tuple[str, Callable[[Party], dict[str, Any]], bool]] = {
    'procedures': ('partial/partyview/procedures.html', procedures, True),
    'monsters': ('partial/companions/monster_catalog.html', monsters, True),
    'journal': ('partial/partyview/journal.html', journal, False),
    'jobs': ('partial/partyview/jobs.html', jobs, False),
    'roll-history': ('partial/partyview/roll_history.html', roll_history, False),
}


@party.get('/party/<int:party_id>/section/<name>')
@login_required
def section(party_id: int, name: str) -> ResponseReturnValue:
    if name not in SECTIONS:
        abort(404)
    template, shows, for_the_warden = SECTIONS[name]
    target = board_party(party_id, owner=for_the_warden)
    response = make_response(
        render_template(
            template,
            party=target,
            is_owner=target.owner == current_user.id,
            form=TokenForm(),
            roll_form=TokenForm(),
            **shows(target),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response
