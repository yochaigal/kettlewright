"""The party journal (#655): what the party's players and Warden write about its days, read as a thread of the party's
days, newest first (or of real dates while its calendar is off)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from flask_babel import _, format_date

from app.models import Character, JournalEntry, Party, db
from app.static_cache import static_url

if TYPE_CHECKING:
    from flask_sqlalchemy.query import Query

PAGE = 20  # Entries shown at first; Older entries shows this many more.
RECENT_DAYS = 7  # The composer offers the party's day and the days just before it.
MAX_TEXT = 20000
MAX_TITLE = 200


def portrait(character: Character | None) -> str:
    if character is not None and character.custom_image and character.image_url:
        return character.image_url
    image = character.image_url if character is not None else None
    return static_url('images/portraits/' + (image or 'default-portrait.webp'))


def members(party: Party) -> list[Character]:
    """The party's characters, in its members' order."""
    try:
        ids = json.loads(party.members or '[]')
    except ValueError:
        ids = []
    found = (
        {c.id: c for c in Character.query.filter(Character.id.in_(ids), Character.party_id == party.id)} if ids else {}
    )
    return [found[i] for i in ids if i in found]


def voices(party: Party, user_id: int) -> list[dict[str, Any]]:
    """Who this person can write as: each character they play in the party, then themselves (the Warden: as Warden)."""
    own = [
        {'key': f'c{c.id}', 'name': c.name, 'portrait': portrait(c), 'character': c}
        for c in members(party)
        if c.owner == user_id
    ]
    warden = user_id == party.owner
    return [*own, {'key': 'me', 'name': _('Warden') if warden else None, 'portrait': None, 'character': None}]


def voice(party: Party, user_id: int, key: str) -> Character | None:
    """The character a journal form picked ('c<id>'), or None for the writer themselves; LookupError if not theirs."""
    for choice in voices(party, user_id):
        if choice['key'] == key:
            return choice['character']
    raise LookupError(key)


def day_label(party: Party, day: int) -> str:
    from app.lib import calendar

    return calendar.heading(party, day)


def day_choices(party: Party, picked: int | None = None) -> list[dict[str, Any]]:
    """The composer's days: the party's day, the days just before it (a journal is often written after the Warden has
    moved the day on), and the day asked for (from the calendar page) if it is none of those."""
    from app.lib import calendar

    if calendar.mode(party) == 'off':
        return []
    today = party.calendar_day or 0
    days = [today - n for n in range(RECENT_DAYS) if today - n >= calendar.earliest(party)]
    if picked is not None and picked not in days:
        days.append(picked)
    notes = {0: _('today'), 1: _('yesterday')}
    chosen = today if picked is None else picked
    return [{'day': d, 'label': day_label(party, d), 'note': notes.get(today - d), 'picked': d == chosen} for d in days]


def authors(party: Party) -> list[dict[str, Any]]:
    """The filter's chips: everyone who has written in the journal, each character and player once."""
    rows = (
        db.session.query(JournalEntry.character_id, JournalEntry.user_id)
        .filter(JournalEntry.party_id == party.id)
        .distinct()
        .all()
    )
    characters = {c.id: c for c in Character.query.filter(Character.id.in_([c for c, _u in rows if c]))}
    from app.models import User

    users = {u.id: u for u in User.query.filter(User.id.in_([u for c, u in rows if not c and u]))}
    chips: list[dict[str, Any]] = []
    for c in members(party):  # The party's characters first, in its order, then any who have left it.
        if c.id in characters:
            chips.append({'key': f'c{c.id}', 'name': c.name, 'portrait': portrait(c)})
    for c in characters.values():
        if not any(chip['key'] == f'c{c.id}' for chip in chips):
            chips.append({'key': f'c{c.id}', 'name': c.name, 'portrait': portrait(c)})
    if party.owner in users:
        chips.append({'key': f'u{party.owner}', 'name': _('Warden'), 'warden': True})
    for user in users.values():
        if user.id != party.owner:
            chips.append({'key': f'u{user.id}', 'name': user.username, 'player': True})
    return chips


def query(party: Party, by: str = '', by_day: bool = True) -> Query:
    """The party's entries, newest first: by the day they tell of (by_day), then by when they were written."""
    entries = JournalEntry.query.filter_by(party_id=party.id)
    if by.startswith('c') and by[1:].isdigit():
        entries = entries.filter(JournalEntry.character_id == int(by[1:]))
    elif by.startswith('u') and by[1:].isdigit():
        entries = entries.filter(JournalEntry.user_id == int(by[1:]), JournalEntry.character_id.is_(None))
    return (
        entries.order_by(JournalEntry.day.desc(), JournalEntry.id.desc())
        if by_day
        else entries.order_by(JournalEntry.id.desc())
    )


def latest(party: Party, reader_id: int) -> list[int]:
    """The entries the Journal tab opens on, by number, less the reader's own: until it is opened, its mark of new ones
    counts from them alone."""
    from app.lib import calendar

    entries = query(party, by_day=calendar.mode(party) != 'off')
    rows = entries.with_entities(JournalEntry.id, JournalEntry.user_id).limit(PAGE)
    return [entry_id for entry_id, writer in rows if writer != reader_id]


def written_on(entry: JournalEntry) -> datetime:
    return entry.created_at or datetime.now()


def show(entry: JournalEntry, party: Party, viewer_id: int, characters: dict[int, Character]) -> dict[str, Any]:
    """One entry as the journal shows it to this person: who wrote it, as whom, and what they may do with it."""
    character = characters.get(entry.character_id) if entry.character_id else None
    as_warden = not entry.character_name and entry.user_id is not None and entry.user_id == party.owner
    if entry.character_name:
        name, avatar = (character.name if character else entry.character_name), portrait(character)
    else:
        name, avatar = (_('Warden') if as_warden else (entry.user.username if entry.user else '')), None
    player = entry.user.username if entry.user else ''
    return {
        'entry': entry,
        'name': name,
        'portrait': avatar,
        'warden': as_warden,
        'ooc': not entry.character_name and not as_warden,
        'player': player,
        'mine': entry.user_id == viewer_id,
        'can_delete': viewer_id in (entry.user_id, party.owner),
    }


def thread(party: Party, viewer_id: int, limit: int = PAGE, by: str = '') -> dict[str, Any]:
    """What the Journal tab shows: up to `limit` entries in groups, one per day (or real date while the party's calendar
    is off), each with its heading and how many days earlier the group below it is."""
    from app.lib import calendar

    kind = calendar.mode(party)
    rows = query(party, by, by_day=kind != 'off').limit(limit + 1).all()
    more, rows = len(rows) > limit, rows[:limit]
    ids = {e.character_id for e in rows if e.character_id}
    characters = {c.id: c for c in Character.query.filter(Character.id.in_(ids))} if ids else {}
    today = party.calendar_day or 0
    groups: list[dict[str, Any]] = []
    for entry in rows:
        key: Any = entry.day if kind != 'off' else written_on(entry).date()
        if not groups or groups[-1]['key'] != key:
            groups.append({'key': key, 'entries': [], **heading(party, kind, key, today)})
        groups[-1]['entries'].append(show(entry, party, viewer_id, characters))
    # How much earlier the next day down is, unless it is the day before.
    for upper, lower in zip(groups, groups[1:]):
        if kind != 'off' and upper['key'] - lower['key'] > 1:
            upper['gap'] = upper['key'] - lower['key']
    return {'groups': groups, 'more': more, 'limit': limit, 'by': by, 'mode': kind}


def heading(party: Party, kind: str, key: Any, today: int) -> dict[str, Any]:
    from app.lib import calendar

    if kind == 'off':
        return {'title': format_date(key, 'long'), 'today': False}
    shown: dict[str, Any] = {'title': calendar.heading(party, key), 'today': key == today, 'day': key}
    if kind == 'system':
        when = calendar.date(key)
        shown['season'] = calendar.name(when['season'])
        shown['moon'] = dict(when['moon'], label=calendar.phase(when['moon']['name']))
    return shown
