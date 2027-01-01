"""The party's procedures (wilderness travel, dungeon turns, the calendar) and their roll-history lines.

Shared by the party page (app/blueprints/party.py) and the Warden's Discord commands (discord_warden.py).
"""

from __future__ import annotations

import json

from flask import abort
from flask_babel import _
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.lib.dice_feedback import queue_dice
from app.lib.party_utils import fit_roll
from app.models import db
from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.campaign import PartyPresentation
    from app.models.campaign import PointcrawlMap
    from app.models.character import Character
    from app.models.companion import Companion
    from app.models.party import Party
    from collections.abc import Callable
    from werkzeug.datastructures import MultiDict


def wilderness_mounts(target_party: Party, characters: list[Character]) -> list[Companion]:
    if characters:  # Their pets, read at once.
        from app.models import Character

        db.session.scalars(
            select(Character)
            .where(Character.id.in_([character.id for character in characters]))
            .options(selectinload(Character.pets))
        ).all()
    parents: list[Character | Companion] = [*characters, *target_party.hirelings]
    return [
        pet
        for parent in parents
        for pet in parent.pets
        if any(int(c.get('slots', 0)) > 0 for c in json.loads(pet.containers or '[]'))
    ]


def name_list(names: list[str], shown: int = 4) -> str:
    """Readable list of names that stays short in roll history."""
    if len(names) <= shown:
        return ', '.join(names)
    return _('%(names)s and %(count)s more', names=', '.join(names[:shown]), count=len(names) - shown)


def wilderness_summary(
    action: str, participants: list[Character], form: MultiDict[str, Any], target: Party, characters: list[Character]
) -> str:
    """Apply one wilderness action and describe it for everyone in roll history (#305, #306)."""
    from app.lib.wilderness import make_camp, supply

    who = name_list([c.name for c in participants])
    if action == 'supply':
        try:
            bonus = int(form.get('bonus', '0'))
        except ValueError:
            abort(400)
        if not 0 <= bonus <= 4:
            abort(400)
        sides, amount = supply(target, participants, bonus)
        if bonus:
            return _(
                'Supply by %(who)s (+%(bonus)s die steps): d%(sides)s → %(amount)s Rations (3 uses each), added to party storage.',
                who=who,
                bonus=bonus,
                sides=sides,
                amount=amount,
            )
        return _(
            'Supply by %(who)s: d%(sides)s → %(amount)s Rations (3 uses each), added to party storage.',
            who=who,
            sides=sides,
            amount=amount,
        )
    if action == 'camp':
        allowed_mounts = {str(c.id): c for c in wilderness_mounts(target, characters)}
        mount_ids = form.getlist('mounts')
        if len(set(mount_ids)) != len(mount_ids) or any(i not in allowed_mounts for i in mount_ids):
            abort(400)
        report = make_camp(
            target,
            participants,
            [allowed_mounts[i] for i in mount_ids],
            resolve_deprivation=form.get('resolve_deprivation') == 'on',
        )
        parts = [_('Make Camp: %(who)s rested.', who=who)]
        if report['mounts']:
            parts.append(_('Mounts fed: %(names)s.', names=name_list(report['mounts'])))
        parts.append(
            _(
                'Ration uses: %(packs)s from their own packs, %(storage)s from party storage.',
                packs=report['from_packs'],
                storage=report['from_storage'],
            )
        )
        if report['fatigue_removed']:
            parts.append(_('Fatigue removed: %(names)s.', names=name_list(report['fatigue_removed'])))
        if report['still_deprived']:  # The system's words (kettlewright): still Deprived in Cairn.
            parts.append(_(system().words('camp_blocked'), names=name_list(report['still_deprived'])))
        # A night camped: the party's calendar quietly moves to the next day (#147); the party page shows it.
        from app.lib.calendar import advance

        advance(target, camped=True)
        return ' '.join(parts)
    if action == 'travel':
        # Travel spends the party's watch (#604): the history says which comes next, or that a new day began.
        from app.lib.calendar import next_watch

        if form.get('destination'):
            result = map_travel_summary(target, form['destination'], form, who)
        else:
            result = path_travel_summary(form.get('path', ''), who)
        return f'{result} {next_watch(target)}'
    if action == 'explore':
        return _('Explore by %(who)s: searched the area for hidden features.', who=who)
    abort(400)


def path_travel_summary(path: str, who: str) -> str:
    """Travel without a map: the path's chance of getting lost (Cairn 2e)."""
    from app.lib.wilderness import travel

    labels = {'road': _('Road'), 'trail': _('Trail'), 'wilderness': _('Wilderness')}
    if path not in labels:
        abort(400)
    roll, lost = travel(path)
    if roll is not None:
        queue_dice([roll], 6)
    if roll is None:
        return _('Travel by %(path)s (%(who)s): no risk of getting lost.', path=labels[path], who=who)
    if lost:
        return _(
            'Travel by %(path)s (%(who)s): rolled %(roll)s on d6 and got lost. Recovering may take another action.',
            path=labels[path],
            who=who,
            roll=roll,
        )
    return _(
        'Travel by %(path)s (%(who)s): rolled %(roll)s on d6 and stayed on course.',
        path=labels[path],
        who=who,
        roll=roll,
    )


def map_travel_summary(target: Party, destination: str, form: MultiDict[str, Any], who: str) -> str:
    """One watch of travel on one of the party's maps (#604). destination is 'map id' (its marked destination) or
    'map id:place': a hex ('c,r') of a hex map, with the hexcrawl rules, or a point (its id) of another map, with the
    Player's Guide rules."""
    from app.lib import journeys
    from app.lib.calendar import watch
    from app.lib.campaigns import map_projection
    from app.models import PartyPresentation, PointcrawlMap

    map_id, _sep, place = destination.partition(':')
    if not map_id.isdigit():
        abort(400)
    pointcrawl = db.session.get(PointcrawlMap, int(map_id))
    row = (
        PartyPresentation.query.filter_by(entry_id=pointcrawl.entry_id, party_id=target.id, published=True).first()
        if pointcrawl is not None and pointcrawl.kind in ('hex', *journeys.KINDS)
        else None
    )
    if pointcrawl is None or row is None:
        abort(400)
    night = watch(target) == 'night'
    if pointcrawl.kind == 'hex':
        return hex_travel_summary(target, pointcrawl, row, place, form.get('difficulty', ''), night, who)
    points = {node['id']: node['title'] for node in map_projection(pointcrawl, target.id)['nodes']}
    travel = row.travel
    if place:
        if not place.isdigit() or int(place) not in points:
            abort(400)
        travel = journeys.set_goal(travel, int(place))
    try:
        vast = int(form.get('vast', '0'))
    except ValueError:
        abort(400)
    travel, report = journeys.travel_watch(
        travel,
        path=form.get('path', ''),
        distance=form.get('distance', ''),
        terrain=form.get('terrain', ''),
        vast=vast,
        by=acting_name(),
    )
    row.travel = travel
    flag_map_change()
    if report['roll'] is not None:
        queue_dice([report['roll']], 6)
    paths = {'road': _('Road'), 'trail': _('Trail'), 'wilderness': _('Wilderness')}
    goal = points.get(report['goal'], '?')
    parts = [
        _(
            'Travel by %(path)s toward %(place)s on %(map)s (%(who)s).',
            path=paths[report['path']],
            place=goal,
            map=row.title,
            who=who,
        )
    ]
    if report['roll'] is None:
        parts.append(_('No risk of getting lost.'))
    elif report['lost']:
        parts.append(_('Rolled %(roll)s on d6 and got lost: no progress this watch.', roll=report['roll']))
    else:
        parts.append(_('Rolled %(roll)s on d6 and stayed on course.', roll=report['roll']))
    if report['arrived']:
        parts.append(_('Reached %(place)s.', place=goal))
    else:
        parts.append(_('Journey: %(done)s of %(watches)s watches.', done=report['done'], watches=report['watches']))
    return ' '.join(parts)


def acting_name() -> str:
    """Who acted, for a travel log: the signed-in user, or the Warden acting from Discord (#607)."""
    from flask import g

    return g.get('acting_name') or current_user.username


def flag_map_change() -> None:
    from flask import g

    g.notify_party_maps = True  # Its map pages move the marker once this is saved.


def hex_travel_summary(
    target: Party, pointcrawl: PointcrawlMap, row: PartyPresentation, goal: str, difficulty: str, night: bool, who: str
) -> str:
    """One watch of travel on a hex map (#604), with the hexcrawl rules: the party heads for a hex."""
    from app.lib import hexes
    from app.lib.whiteboard import empty_fog

    if difficulty not in ('', *hexes.DIFFICULTIES):
        abort(400)
    grid = pointcrawl.hex_grid or hexes.default_grid()
    travel = row.travel
    if goal:
        travel = hexes.set_goal(grid, travel, goal)
    fog = row.fog or empty_fog()
    travel, new_fog, report = hexes.hex_travel(
        grid, travel, fog, difficulty=difficulty or None, night=night, by=acting_name()
    )
    row.travel = travel
    if new_fog is not fog:
        row.fog, row.fog_version = new_fog, row.fog_version + 1
    flag_map_change()
    if report['roll'] is not None:
        queue_dice([d for d in (report['roll'], report['face']) if d is not None], 6)

    def label(key: str) -> str:
        name = grid['cells'].get(key, {}).get('name')
        return f'{hexes.hex_label(key)} · {name}' if name else hexes.hex_label(key)

    levels = {'easy': _('Easy'), 'tough': _('Tough'), 'perilous': _('Perilous')}
    parts = [
        _(
            'Travel toward hex %(hex)s on %(map)s (%(who)s): %(difficulty)s.',
            hex=label(report['goal']),
            map=row.title,
            who=who,
            difficulty=levels[report['difficulty']],
        )
    ]
    if report['night']:
        parts.append(_('At night, one step harder.'))
    directions = {
        'N': _('north'),
        'NE': _('northeast'),
        'E': _('east'),
        'SE': _('southeast'),
        'S': _('south'),
        'SW': _('southwest'),
        'W': _('west'),
        'NW': _('northwest'),
    }
    if report['roll'] is None:
        parts.append(_('No risk of getting lost.'))
    elif report['lost'] and report['entered']:
        parts.append(
            _(
                'Rolled %(roll)s on d6 and got lost: wandered %(direction)s into hex %(hex)s.',
                roll=report['roll'],
                direction=directions[hexes.direction_name(grid, report['face'])],
                hex=label(report['entered'][0]),
            )
        )
    elif report['lost']:
        parts.append(
            _('Rolled %(roll)s on d6 and got lost, but the edge of the map turned the party back.', roll=report['roll'])
        )
    else:
        parts.append(_('Rolled %(roll)s on d6 and stayed on course.', roll=report['roll']))
    if not report['lost']:
        if report['arrived']:
            parts.append(_('Reached hex %(hex)s.', hex=label(report['goal'])))
        elif report['partial']:
            parts.append(_('Halfway to hex %(hex)s; another watch reaches it.', hex=label(report['next'])))
        else:
            parts.append(_('Entered %(hexes)s.', hexes=name_list([label(key) for key in report['entered']])))
    return ' '.join(parts)


def wilderness_event_label(roll: int, event: str) -> str:
    return _('Wilderness event (d6: %(roll)s): %(event)s', roll=roll, event=event)


def dungeon_event_label(roll: int, event: str) -> str:
    return _('Dungeon event (d6: %(roll)s): %(event)s', roll=roll, event=event)


def event_rolls(roll_event: Callable[..., Any], label: Callable[..., Any], night: bool = False) -> str:
    """Roll once on an events table (twice at night) and say what came up, for the roll history. Also used from
    Discord (#607)."""
    results = [roll_event() for _i in range(2 if night else 1)]
    queue_dice([roll for roll, _event in results], 6)
    rolls = [label(roll, event) for roll, event in results]
    return fit_roll(' '.join([_('Night watch, rolled twice:')] + rolls if night else rolls))


def calendar_change(target: Party, action: str, form: MultiDict[str, Any] | dict[str, Any]) -> str:
    """Move the party's day: the next day, a date (a day number, or year, month and day), or a note where the party
    is. Returns the line for the roll history; ValueError (its reason) for a date the calendar doesn't have; 400 for
    anything else. Also used from Discord (#607). The caller commits."""
    from app.lib import calendar

    kind, data = calendar.mode(target), calendar.calendar()
    if action == 'next':
        return _('A new day: %(day)s.', day=calendar.advance(target))
    if action == 'set' and kind == 'days':
        number = str(form.get('number', ''))
        if not number.isdigit() or not 1 <= int(number) <= 999999:
            abort(400)
        target.calendar_day = int(number) - 1
        return _('The date is now %(day)s.', day=calendar.day_count(target.calendar_day))
    if action == 'set':
        try:
            year, month, day = (int(form.get(field, '')) for field in ('year', 'month', 'day'))
        except (TypeError, ValueError):
            abort(400)
        if year > 99999 or data is None:
            abort(400)
        reason = calendar.not_a_date(data, year, month, day)
        if reason:
            raise ValueError(reason)
        chosen = calendar.day_number(data, year, month, day)
        if chosen is None:
            abort(400)
        target.calendar_day = chosen
        return _('The date is now %(day)s.', day=calendar.day_line(calendar.date(chosen, data)))
    if action == 'note':
        note = ' '.join(str(form.get('note') or '').split())[:200]
        if not note:
            abort(400)
        return f'{calendar.today(target)}: {note}'
    abort(400)


def dungeon_summary(
    action: str, participants: list[Character], form: MultiDict[str, Any], target: Party, characters: list[Character]
) -> str:
    """Apply one dungeon action and describe it for everyone in roll history."""
    from app.lib.wilderness import rest

    who = name_list([c.name for c in participants])
    if action == 'search':
        searched = ' '.join(form.get('target', '').split())[:100]
        if searched:
            return _('Search by %(who)s: %(target)s.', who=who, target=searched)
        return _('Search by %(who)s.', who=who)
    if action == 'rest':
        report = rest(participants)
        parts = [_('Rest by %(who)s.', who=who)]
        if report['restored']:
            parts.append(
                _(
                    'HP restored: %(names)s.',
                    names=name_list(
                        ['%s (%s → %s)' % (name, before, after) for name, before, after in report['restored']]
                    ),
                )
            )
        if report['already_full']:
            parts.append(_('Already at full HP: %(names)s.', names=name_list(report['already_full'])))
        if report['deprived']:  # The system's words (kettlewright): Deprived in Cairn.
            parts.append(_(system().words('rest_blocked'), names=name_list(report['deprived'])))
        return ' '.join(parts)
    abort(400)
