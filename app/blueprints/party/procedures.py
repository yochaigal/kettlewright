"""Party procedures on the party page: watches, wilderness and dungeon turns, events, and the calendar."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from flask import (
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import _
from flask_login import current_user, login_required

from app.lib.party_procedures import (
    calendar_change,
    dungeon_event_label,
    dungeon_summary,
    event_rolls,
    wilderness_event_label,
    wilderness_summary,
)
from app.lib.party_utils import (
    fit_roll,
    party_characters,
)
from app.lib.token_form import TokenForm
from app.models import Party, PartyRoll, db
from app.socket_events import notify_roll_history_changed
from kettlewright import system

from .common import (
    board_party,
    party,
)
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from werkzeug.wrappers import Response as WerkzeugResponse


def roll_events(
    party_id: int, category: str, roll_event: Callable[..., Any], label: Callable[..., Any], night: bool = False
) -> WerkzeugResponse:
    """The Warden rolls once on an events table; the result goes to the shared roll history."""
    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    result = event_rolls(roll_event, label, night)
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=result))
    db.session.commit()
    notify_roll_history_changed(target)
    flash(result, category)
    return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))


@party.post('/party/<int:party_id>/watch')
@login_required
def party_watch(party_id: int) -> ResponseReturnValue:
    """The Warden moves the party to its next watch (#604); after the night, a new day. It goes to the roll history."""
    from app.lib import calendar

    procedure_or_404('wilderness')
    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    result = calendar.next_watch(target)
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
    db.session.commit()
    notify_roll_history_changed(target)
    flash(result, 'wilderness')
    return redirect(
        url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url) + '#procedures'
    )


@party.post('/party/<int:party_id>/weather')
@login_required
def party_weather(party_id: int) -> ResponseReturnValue:
    """The Warden rolls the weather of the party's day (for the season its calendar is in, or another), or chooses it.
    It goes to the roll history."""
    from app.lib import weather

    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    if not weather.seasons(target):
        abort(404)
    try:
        if request.form.get('action') == 'set':
            weather.set_kind(target, request.form.get('kind', ''))
        elif weather.roll(target, request.form.get('season') or None) is None:
            abort(400)  # A day count, and no season chosen.
    except ValueError:
        abort(400)
    result = weather.line(target)
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
    db.session.commit()
    notify_roll_history_changed(target)
    flash(result, 'wilderness')
    return redirect(
        url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url) + '#procedures'
    )


@party.post('/party/<int:party_id>/calendar')
@login_required
def party_calendar(party_id: int) -> ResponseReturnValue:
    """The party's day in the game system's calendar (#147), for its Warden: the next day, a date, or a note (where
    the party is). Each goes to the roll history."""
    from app.lib import calendar

    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    if calendar.mode(target) == 'off':
        abort(404)
    try:
        result = calendar_change(target, request.form.get('action', ''), request.form)
    except ValueError as reason:  # Reclamation in a year without it (#595): say so, rather than a Bad Request.
        flash(str(reason), 'calendar')
        if request.form.get('back') == 'calendar':
            return redirect(url_for('party.calendar_page', party_id=target.id, day=target.calendar_day))
        return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
    db.session.commit()
    notify_roll_history_changed(target)
    if request.form.get('back') == 'calendar':  # "Make it today" on the calendar page (#581).
        return redirect(url_for('party.calendar_page', party_id=target.id, day=target.calendar_day))
    return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))


def _calendar_party(party_id: int) -> Party:
    """The calendar page's party (#581), for everyone in it; 404 when its calendar is off."""
    from app.lib import calendar

    target = board_party(party_id)
    if calendar.mode(target) == 'off':
        abort(404)
    return target


def _number(name: str, signed: bool = False) -> int | None:
    """A whole number from the query string, or None; signed for a day before the calendar's first (#596)."""
    value = request.args.get(name, '')
    digits = value[1:] if signed and value.startswith('-') else value
    return int(value) if digits.isdigit() and len(digits) < 8 else None


MAX_CALENDAR_DAY = 9_999_999


def _calendar_day(value: str) -> int | None:
    """A calendar_day from a form, or None: back to the calendar's first year (#596), up to MAX_CALENDAR_DAY."""
    from app.lib import calendar

    digits = value[1:] if value.startswith('-') else value
    if not digits.isdigit() or len(digits) > 8:
        return None
    day = int(value)
    return day if min(calendar.first_day(), 0) <= day <= MAX_CALENDAR_DAY else None


@party.get('/party/<int:party_id>/calendar')
@login_required
def calendar_page(party_id: int) -> ResponseReturnValue:
    """The party's calendar (#581), a month (or a year) at a time, for its Warden and players: each day's journal
    entries (#655), history and notes, today and the days to come. ?year=&month= (or ?page= for a day count) picks the month, ?view=year a year,
    ?day= a day (a calendar_day) to read."""
    from app.lib import calendar, journal
    from app.models import CalendarNote, Character, JournalEntry

    target = _calendar_party(party_id)
    selected = _number('day', signed=True)
    if selected is not None and not min(calendar.first_day(), 0) <= selected <= MAX_CALENDAR_DAY:
        selected = None
    show = 'year' if request.args.get('view') == 'year' else 'month'
    month_text = request.args.get('month', '')
    month = int(month_text) if month_text.isdigit() and len(month_text) < 3 else None
    shown = calendar.page(
        target, year=_number('year'), month=month, number=_number('page'), selected=selected, show=show
    )
    if shown is None:
        abort(404)
    cells = shown['cells'] if shown['show'] == 'month' else [c for m in shown['months'] for c in m['cells']]
    first, last = cells[0]['day'], cells[-1]['day']
    if selected is None and shown['show'] == 'month' and first <= shown['today'] <= last:
        selected = shown['today']
    visible = db.or_(PartyRoll.private_user_id.is_(None), PartyRoll.private_user_id == current_user.id)
    in_view = PartyRoll.calendar_day.between(first, last)
    history = dict(
        db.session.query(PartyRoll.calendar_day, db.func.count())
        .filter(PartyRoll.party_id == target.id, visible, in_view)
        .group_by(PartyRoll.calendar_day)
    )
    notes = dict(
        db.session.query(CalendarNote.day, db.func.count())
        .filter(CalendarNote.party_id == target.id, CalendarNote.day.between(first, last))
        .group_by(CalendarNote.day)
    )
    written = dict(
        db.session.query(JournalEntry.day, db.func.count())
        .filter(JournalEntry.party_id == target.id, JournalEntry.day.between(first, last))
        .group_by(JournalEntry.day)
    )
    day: dict[str, Any] | None = None
    if selected is not None:
        day = {
            'day': selected,
            'title': calendar.heading(target, selected),
            'notes': CalendarNote.query.filter_by(party_id=target.id, day=selected).order_by(CalendarNote.id).all(),
            'history': PartyRoll.query.filter(
                PartyRoll.party_id == target.id, visible, PartyRoll.calendar_day == selected
            )
            .order_by(PartyRoll.id)
            .limit(100)
            .all(),
        }
        entries = JournalEntry.query.filter_by(party_id=target.id, day=selected).order_by(JournalEntry.id).all()
        ids = {e.character_id for e in entries if e.character_id}
        characters = {c.id: c for c in Character.query.filter(Character.id.in_(ids))} if ids else {}
        day['journal'] = [journal.show(e, target, current_user.id, characters) for e in entries]
        if calendar.mode(target) == 'system':
            day['when'] = calendar.date(selected)
            day['holidays'] = [
                {
                    'name': calendar.name(h['name']),
                    'when': calendar.name(h['when']),
                    'description': calendar.name(h['description']),
                }
                for h in day['when']['holidays']
            ]
    response = make_response(
        render_template(
            'main/party_calendar.html',
            party=target,
            cal=shown,
            day=day,
            history=history,
            notes=notes,
            written=written,
            is_owner=target.owner == current_user.id,
            form=TokenForm(),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.post('/party/<int:party_id>/calendar/notes')
@login_required
def calendar_note_add(party_id: int) -> ResponseReturnValue:
    """A note on a day of the party's calendar (#581), by anyone in the party."""
    from app.models import CalendarNote

    target = _calendar_party(party_id)
    if not TokenForm().validate_on_submit():
        abort(400)
    day, text = _calendar_day(request.form.get('day', '')), (request.form.get('text') or '').strip()[:500]
    if day is None or not text:
        abort(400)
    db.session.add(CalendarNote(party_id=target.id, day=day, user_id=current_user.id, text=text))
    db.session.commit()
    return redirect(url_for('party.calendar_page', party_id=target.id, day=day) + '#calendar-day')


@party.post('/party/<int:party_id>/calendar/notes/<int:note_id>/delete')
@login_required
def calendar_note_delete(party_id: int, note_id: int) -> ResponseReturnValue:
    """Its writer or the Warden takes a note off the calendar (#581)."""
    from app.models import CalendarNote

    target = _calendar_party(party_id)
    note = db.get_or_404(CalendarNote, note_id)
    if note.party_id != target.id:
        abort(404)
    if current_user.id not in (note.user_id, target.owner):
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    day = note.day
    db.session.delete(note)
    db.session.commit()
    return redirect(url_for('party.calendar_page', party_id=target.id, day=day) + '#calendar-day')


def procedure_or_404(feature: str) -> None:
    """The party procedures are features of the game system (kettlewright): Cairn's. Without one, no such action."""
    if not system().has(feature):
        abort(404)


@party.post('/party/<int:party_id>/wilderness/event')
@login_required
def wilderness_event_roll(party_id: int) -> ResponseReturnValue:
    """Cairn 2e: after everyone acts, the Warden rolls once on Wilderness Events (twice at night)."""
    procedure_or_404('wilderness')
    from app.lib.wilderness import wilderness_event

    return roll_events(
        party_id, 'wilderness', wilderness_event, wilderness_event_label, night=request.form.get('night') == 'on'
    )


@party.post('/party/<int:party_id>/dungeon/event')
@login_required
def dungeon_event_roll(party_id: int) -> ResponseReturnValue:
    """Cairn 2e: rolled when the party lingers, moves fast or loudly, or enters a new area."""
    procedure_or_404('dungeon_turns')
    from app.lib.wilderness import dungeon_event

    return roll_events(party_id, 'dungeon', dungeon_event, dungeon_event_label)


def party_action(
    party_id: int, category: str, actions: tuple[str, ...], summarize: Callable[..., Any]
) -> WerkzeugResponse:
    """Shared checks for wilderness and dungeon actions: Warden only, living members, one submission."""
    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    characters = party_characters(target)
    selected = request.form.getlist('participants')
    # Characters still in play (not Dead in Cairn: kettlewright's out-of-play conditions).
    by_id = {str(c.id): c for c in characters if not system().has_effect(system().active_conditions(c), 'out_of_play')}
    if not selected:
        flash(_('You need to select a PC first'), category)
        return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))
    if len(set(selected)) != len(selected) or any(i not in by_id for i in selected):
        abort(400)
    participants = [by_id[i] for i in selected]
    action = request.form.get('action')
    if action not in actions:
        abort(400)
    try:
        # Compare-and-swap prevents a second submission from spending or awarding twice.
        version = int(request.form.get('version', ''))
    except ValueError:
        abort(400)
    changed = Party.query.filter_by(id=target.id, version=version).update(
        {Party.version: Party.version + 1}, synchronize_session=False
    )
    if not changed:
        db.session.rollback()
        flash(_('The party changed. Review its current resources and try again.'), category)
        return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))
    try:
        result = summarize(action, participants, request.form, target, characters)
        db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
        db.session.commit()
        notify_roll_history_changed(target)  # HP changes reach member lists through the commit hook.
        from flask import g

        if g.pop('notify_party_maps', False):  # Travel moved the party on a hex map (#604).
            from app.lib.campaigns import notify_parties

            notify_parties([target.id])
        flash(result, category)
    except ValueError as error:
        db.session.rollback()
        flash(_(str(error)), category)
    return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))


@party.post('/party/<int:party_id>/dungeon')
@login_required
def dungeon_action(party_id: int) -> ResponseReturnValue:
    procedure_or_404('dungeon_turns')
    return party_action(party_id, 'dungeon', ('search', 'rest'), dungeon_summary)


@party.post('/party/<int:party_id>/wilderness')
@login_required
def wilderness_action(party_id: int) -> ResponseReturnValue:
    procedure_or_404('wilderness')
    if request.form.get('action') == 'camp':
        procedure_or_404('make_camp')
    return party_action(party_id, 'wilderness', ('supply', 'camp', 'travel', 'explore'), wilderness_summary)
