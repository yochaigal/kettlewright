"""The party journal (#655): its entries for the Journal tab, and adding, editing and deleting them.

Only the party's Warden and the players of its characters read it or write in it. A writer edits their own entries;
the writer or the Warden deletes one. Every change refreshes the Journal tab of everyone in the party."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import abort, make_response, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue
from flask_login import current_user, login_required
from app.lib.token_form import TokenForm

from app.lib import journal
from app.models import JournalEntry, Party, db
from app.socket_events import notify_journal_changed

from .common import board_json, board_party, party

MAX_DAY = 9_999_999


def _limit() -> int:
    value = request.values.get('limit', '')
    return min(max(int(value), journal.PAGE), 1000) if value.isdigit() and len(value) < 5 else journal.PAGE


def _by() -> str:
    value = request.values.get('by', '')
    return value if value[:1] in ('c', 'u') and value[1:].isdigit() and len(value) < 12 else ''


def entries_response(target: Party) -> ResponseReturnValue:
    """The Journal tab's entries (and its author filter, out of band), as htmx swaps them in."""
    response = make_response(
        render_template(
            'partial/partyview/journal_entries.html',
            party=target,
            journal=journal.thread(target, current_user.id, _limit(), _by()),
            journal_authors=journal.authors(target),
            is_owner=target.owner == current_user.id,
            form=TokenForm(),
            oob=True,
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


def _day(target: Party, form: dict[str, str]) -> int:
    """The party's day an entry tells of, from the composer: one it offered, or another day picked on the calendar's own
    controls. While the party's calendar is off, the party's day (kept for when it is turned back on)."""
    from app.lib import calendar

    kind = calendar.mode(target)
    if kind == 'off':
        return target.calendar_day or 0
    value = form.get('day', '')
    if value == 'other' and kind == 'days':
        number = form.get('other_number', '')
        if not number.isdigit() or not 1 <= int(number) <= MAX_DAY:
            abort(400)
        return int(number) - 1
    if value == 'other':
        data = calendar.loaded()
        try:
            year, month, day = (int(form.get(f'other_{field}', '')) for field in ('year', 'month', 'day'))
        except ValueError:
            abort(400)
        chosen = calendar.day_number(data, year, month, day) if 0 < year <= 99999 else None
        if chosen is None:
            abort(400)
        return chosen
    digits = value[1:] if value.startswith('-') else value
    if not digits.isdigit() or len(digits) > 8 or not min(calendar.first_day(), 0) <= int(value) <= MAX_DAY:
        abort(400)
    return int(value)


def _words(form: dict[str, str]) -> tuple[str, str]:
    title = ' '.join((form.get('title') or '').split())[: journal.MAX_TITLE]
    text = (form.get('text') or '').strip().replace('\r\n', '\n')
    if not text or len(text) > journal.MAX_TEXT:
        abort(400)
    return title, text


def _done(target: Party) -> ResponseReturnValue:
    """After a change: everyone's Journal tab refreshes; this one gets its entries (or, without htmx, the party page)."""
    notify_journal_changed(target)
    if request.headers.get('HX-Request'):
        return entries_response(target)
    return redirect(
        url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url) + '#journal'
    )


def _entry(target: Party, entry_id: int) -> JournalEntry:
    entry = db.get_or_404(JournalEntry, entry_id)
    if entry.party_id != target.id:
        abort(404)
    return entry


@party.get('/party/<int:party_id>/journal')
@login_required
def journal_entries(party_id: int) -> ResponseReturnValue:
    """The Journal tab's entries: newest first, ?limit= of them (Older entries), ?by= one author's (the filter)."""
    return entries_response(board_party(party_id))


@party.get('/party/<int:party_id>/journal/latest')
@login_required
def journal_latest(party_id: int) -> ResponseReturnValue:
    """What the tab's mark of new entries counts while the tab hasn't been opened (party_journal.js)."""
    return board_json({'entries': journal.latest(board_party(party_id), current_user.id)})


@party.post('/party/<int:party_id>/journal')
@login_required
def journal_add(party_id: int) -> ResponseReturnValue:
    """Anyone in the party writes an entry: as one of their characters there, or as themselves (the Warden as Warden).
    The day it tells of is the party's unless they picked another; when it was written is kept too."""
    target = board_party(party_id)
    if not TokenForm().validate_on_submit():
        abort(400)
    form = request.form.to_dict()
    try:
        character = journal.voice(target, current_user.id, form.get('as', ''))
    except LookupError:
        abort(400)
    title, text = _words(form)
    db.session.add(
        JournalEntry(
            party_id=target.id,
            user_id=current_user.id,
            character_id=character.id if character else None,
            character_name=character.name if character else '',
            day=_day(target, form),
            title=title,
            text=text,
        )
    )
    db.session.commit()
    return _done(target)


@party.get('/party/<int:party_id>/journal/<int:entry_id>/edit')
@login_required
def journal_edit_form(party_id: int, entry_id: int) -> ResponseReturnValue:
    """Its writer's entry as a form, in its place in the journal."""
    target = board_party(party_id)
    entry = _entry(target, entry_id)
    if entry.user_id != current_user.id:
        abort(403)
    response = make_response(
        render_template(
            'partial/partyview/journal_edit.html',
            party=target,
            entry=entry,
            days=journal.day_choices(target, entry.day),
            form=TokenForm(),
            limit=_limit(),
            by=_by(),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.post('/party/<int:party_id>/journal/<int:entry_id>/edit')
@login_required
def journal_edit(party_id: int, entry_id: int) -> ResponseReturnValue:
    """Only its writer changes an entry: its words and the day it tells of, never who it was written as."""
    target = board_party(party_id)
    entry = _entry(target, entry_id)
    if entry.user_id != current_user.id:
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    form = request.form.to_dict()
    entry.title, entry.text = _words(form)
    if 'day' in form:  # Not while the party's calendar is off: the day it told of stays for when it's back on.
        entry.day = _day(target, form)
    entry.edited_at = datetime.now(timezone.utc)
    db.session.commit()
    return _done(target)


@party.post('/party/<int:party_id>/journal/<int:entry_id>/delete')
@login_required
def journal_delete(party_id: int, entry_id: int) -> ResponseReturnValue:
    """Its writer or the Warden takes an entry out of the journal."""
    target = board_party(party_id)
    entry = _entry(target, entry_id)
    if current_user.id not in (entry.user_id, target.owner):
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    db.session.delete(entry)
    db.session.commit()
    return _done(target)
