"""/warden: the Warden runs the party's procedures from its Discord channel (#607).

The channel's binding and the Warden's own dice, then the same procedures as the party page, for play by post: wilderness (travel, supply, make camp, explore, events,
the next watch), dungeon (search, rest, events), the calendar, a pin on one of the party's maps, revealing an
article, and whether the website's rolls post to the channel. Each result goes to the party's roll history and,
publicly, to the channel. Only the bound party's Warden can use it.
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from flask import g, url_for
from werkzeug.datastructures import MultiDict

from kettlewright import system
from app.lib.discord_character import integer, option
from app.models import (
    ContentEntry,
    DiscordChannel,
    MapPin,
    Party,
    PartyPresentation,
    PartyRoll,
    PointcrawlMap,
    User,
    db,
)

if TYPE_CHECKING:
    from app.models.character import Character
    from app.models.discord import DiscordAccount
    from collections.abc import Callable

PATHS = [
    dict(name='Road', value='road'),
    dict(name='Trail', value='trail'),
    dict(name='Wilderness', value='wilderness'),
]
DISTANCES = [dict(name='Short', value='short'), dict(name='Medium', value='medium'), dict(name='Long', value='long')]
LEVELS = [dict(name='Easy', value='easy'), dict(name='Tough', value='tough'), dict(name='Perilous', value='perilous')]
PIN_COLORS = ('red', 'orange', 'yellow', 'green', 'blue', 'purple')


def subcommand(name: str, description: str, options: list[dict[str, Any]] | tuple[Any, ...] = ()) -> dict[str, Any]:
    return dict(type=1, name=name, description=description, options=list(options))


def group(name: str, description: str, subcommands: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(type=2, name=name, description=description, options=subcommands)


def command_definition() -> dict[str, Any]:
    from app.lib.discord_commands import warden_roll_options

    return dict(
        name='warden',
        description='Run your party’s procedures as its Warden',
        type=1,
        contexts=[0],
        integration_types=[0],
        options=[
            subcommand(
                'bind',
                'Bind this channel to a party you own; shares cards here',
                [option('party', 'Your party', required=True, autocomplete=True)],
            ),
            subcommand('unbind', 'Remove this channel’s party binding'),
            subcommand('roll', 'Roll as the party’s Warden (private by default)', warden_roll_options()),
            group(
                'wilderness',
                'Wilderness procedures',
                [
                    subcommand(
                        'travel',
                        'One watch of travel: toward a place on a map, or by a path',
                        [
                            option(
                                'destination',
                                'A place on one of the party’s maps (default: its marked destination)',
                                autocomplete=True,
                            ),
                            option('path', 'Road, trail or wilderness', choices=PATHS),
                            option('distance', 'A new journey’s distance on a map of points', choices=DISTANCES),
                            option('terrain', 'A new journey’s terrain on a map of points', choices=LEVELS),
                            integer('vast', 'Extra watches for vast distances (0 to 2)', 0, 2),
                            option(
                                'difficulty',
                                'On a hex map: the hex’s difficulty (default: its terrain)',
                                choices=LEVELS,
                            ),
                        ],
                    ),
                    subcommand(
                        'supply',
                        'Forage, hunt or buy: Rations for the whole party',
                        [integer('bonus', 'Extra die steps (0 to 4)', 0, 4)],
                    ),
                    subcommand(
                        'camp',
                        'Make Camp: the party rests and eats',
                        [
                            dict(type=5, name='feed-mounts', description='Feed the party’s mounts too (default: true)'),
                            dict(
                                type=5,
                                name='resolve-deprivation',
                                description='Resolve Deprivation first (default: false)',
                            ),
                        ],
                    ),
                    subcommand('explore', 'The party searches the area for hidden features'),
                    subcommand(
                        'event',
                        'Roll on Wilderness Events',
                        [
                            dict(
                                type=5,
                                name='night',
                                description='At night: roll twice (default: when it is the night watch)',
                            )
                        ],
                    ),
                    subcommand('watch', 'Move to the next watch; after the night, a new day'),
                ],
            ),
            group(
                'dungeon',
                'Dungeon procedures',
                [
                    subcommand(
                        'search',
                        'The party searches',
                        [option('target', 'What it searches (optional)', max_length=100)],
                    ),
                    subcommand('rest', 'The party rests a turn and recovers HP'),
                    subcommand('event', 'Roll on Dungeon Events'),
                ],
            ),
            group(
                'calendar',
                'The party’s calendar',
                [
                    subcommand('next-day', 'Move to the next day'),
                    subcommand(
                        'set',
                        'Set the date: a day number, or a year, month and day',
                        [
                            integer('day', 'The day: of the count, or of the month', 1, 999999, required=True),
                            integer('month', 'The month (calendar dates)', 1, 99),
                            integer('year', 'The year (calendar dates)', 1, 99999),
                        ],
                    ),
                    subcommand(
                        'note',
                        'Note something on today’s date',
                        [option('text', 'The note', required=True, max_length=200)],
                    ),
                ],
            ),
            subcommand(
                'pin',
                'Put a pin in a hex of one of the party’s hex maps',
                [
                    option('map', 'A hex map the party was shown', required=True, autocomplete=True),
                    option('hex', 'The hex number, e.g. 0304', required=True, max_length=4, min_length=4),
                    option('title', 'The pin’s title', required=True, max_length=200),
                    option('note', 'Its note (optional)', max_length=1000),
                    option(
                        'color',
                        'Its colour (default: red)',
                        choices=[dict(name=c.title(), value=c) for c in PIN_COLORS],
                    ),
                ],
            ),
            subcommand(
                'reveal',
                'Reveal an article to the party and share it here',
                [
                    option('article', 'An article of the campaign', required=True, autocomplete=True),
                    dict(
                        type=5, name='contents', description='A map: also reveal its points and paths (default: false)'
                    ),
                ],
            ),
            subcommand(
                'feed',
                'Post the party’s rolls and procedures from the website here',
                [dict(type=5, name='on', description='True to post them here, false to stop', required=True)],
            ),
        ],
    )


def command_parts(payload: dict[str, Any]) -> tuple[tuple[str, ...], dict[str, Any]]:
    """('wilderness', 'travel') and the values of a /warden command; ('pin',) for a subcommand without a group."""
    data = payload.get('data', {})
    if data.get('name') != 'warden' or len(data.get('options', [])) != 1:
        raise ValueError('Unknown command.')
    first = data['options'][0]
    if first.get('type') == 2:
        if len(first.get('options', [])) != 1:
            raise ValueError('Unknown command.')
        second = first['options'][0]
        return (first['name'], second['name']), {o['name']: o.get('value') for o in second.get('options', [])}
    return (first['name'],), {o['name']: o.get('value') for o in first.get('options', [])}


def warden_party(payload: dict[str, Any], account: DiscordAccount | None) -> Party:
    from app.lib.discord_commands import linked_party, not_connected

    if not account or not db.session.get(User, account.user_id):
        raise not_connected()
    _binding, party = linked_party(payload['guild_id'], payload['channel_id'], lock=True)
    if party.owner != account.user_id:
        raise PermissionError('Only the party’s Warden can use /warden.')
    return party


def autocomplete(payload: dict[str, Any], account: DiscordAccount | None) -> dict[str, Any]:
    """Places for travel, hex maps for a pin, articles to reveal: the bound party's, for its Warden."""
    try:
        path, values = command_parts(payload)
        if path == ('bind',):
            from app.lib.discord_commands import named_choices

            if not account or not db.session.get(User, account.user_id):
                return {'type': 8, 'data': {'choices': []}}
            return {
                'type': 8,
                'data': {
                    'choices': named_choices(
                        Party.query.filter_by(owner=account.user_id).all(), str(values.get('party', '')).casefold()
                    )
                },
            }
        party = warden_party(payload, account)
        focused: dict[str, Any] = next((o for o in _leaf(payload).get('options', []) if o.get('focused')), {})
        query = str(focused.get('value') or '').casefold()
        if path == ('wilderness', 'travel'):
            choices = travel_places(party)
        elif path == ('pin',):
            choices = [
                (str(pointcrawl.id), row.title) for pointcrawl, row in party_maps(party) if pointcrawl.kind == 'hex'
            ]
        elif path == ('reveal',):
            choices = [(str(entry.id), entry.title or 'Untitled') for entry in campaign_articles(party, query)]
        else:
            choices = []
        return {
            'type': 8,
            'data': {
                'choices': [
                    dict(name=label[:100], value=value)
                    for value, label in choices
                    if not query or query in label.casefold()
                ][:25]
            },
        }
    except (ValueError, PermissionError, KeyError, TypeError):
        return {'type': 8, 'data': {'choices': []}}


def _leaf(payload: dict[str, Any]) -> dict[str, Any]:
    first = payload['data']['options'][0]
    return first['options'][0] if first.get('type') == 2 else first


def party_maps(party: Party) -> list[tuple[PointcrawlMap, PartyPresentation]]:
    from app.lib.campaigns import revealed_maps

    return revealed_maps(party.id)


def travel_places(party: Party) -> list[tuple[str, str]]:
    """('map id', 'Map: toward its destination') and ('map id:place', 'Map: Place') for the party's maps."""
    from app.lib.travel import travel_choices

    places = []
    for choice in travel_choices(party):
        if choice.get('goal') is not None:
            places.append(
                (str(choice['id']), f'{choice["title"]}: toward {choice.get("goal_label") or "its destination"}')
            )
        places += [(f'{choice["id"]}:{key}', f'{choice["title"]}: {label}') for key, label in choice['places']]
    return places


def campaign_articles(party: Party, query: str = '') -> list[ContentEntry]:
    """The campaign's articles the Warden can reveal: not pin notes or party notes."""
    from app.lib.content_types import MAP_NOTE, PARTY_NOTE

    if party.campaign_id is None:
        return []
    entries = ContentEntry.query.filter(
        ContentEntry.campaign_id == party.campaign_id, ContentEntry.category.notin_((MAP_NOTE, PARTY_NOTE))
    )
    if query:
        entries = entries.filter(ContentEntry.title.ilike(f'%{query}%'))
    return entries.order_by(ContentEntry.title, ContentEntry.id).limit(25).all()


def execute(payload: dict[str, Any], account: DiscordAccount | None) -> tuple[dict[str, Any], Any]:
    """Return (Discord response, a callable to run after the commit, or a roll's notification)."""
    from app.lib.discord_commands import reply, safe_name

    path, values = command_parts(payload)
    if path in (('bind',), ('unbind',)):  # Before a binding: the channel may have none yet.
        from app.lib.discord_commands import bind_channel, not_connected

        if not account or not db.session.get(User, account.user_id):
            raise not_connected()
        return bind_channel(payload, account.user_id, path[0], values), None
    party = warden_party(payload, account)
    assert account is not None  # warden_party raised without one.
    if path == ('roll',):  # A tuple: the roll's notification, as for /pc roll.
        from app.lib.discord_commands import execute_warden_roll

        return execute_warden_roll(payload, values, account.user_id, party)
    warden = db.session.get_one(User, account.user_id)
    g.acting_name = warden.username  # Travel logs say who moved the party.
    if path == ('feed',):
        return feed(payload, party, values), None
    if path == ('reveal',):
        return reveal(party, values), notify(party)
    if path == ('pin',):
        return pin(party, warden, values), notify(party)
    result = procedure(party, warden, path, values)
    party_roll(party, warden, result)
    return reply(f'**Warden**: {safe_name(result)}', private=False), notify(party)


def notify(party: Party) -> Callable[..., Any]:
    def after_commit() -> None:
        from app.lib.campaigns import notify_parties
        from app.socket_events import notify_roll_history_changed

        notify_roll_history_changed(party)
        notify_parties([party.id])  # Its maps move the marker or show the pin.

    return after_commit


def party_roll(party: Party, warden: User, result: str) -> None:
    from app.lib.party_utils import fit_roll

    db.session.add(PartyRoll(party_id=party.id, character_name=warden.username, result=fit_roll(result)))


def in_play(characters: list[Character]) -> list[Character]:
    """Characters still in play (not Dead in Cairn): they take part in the party's procedures."""
    return [c for c in characters if not system().has_effect(system().active_conditions(c), 'out_of_play')]


def procedure(party: Party, warden: User, path: tuple[str, ...], values: dict[str, Any]) -> str:
    """Run one procedure with the party page's own code and return its line for the roll history."""
    from app.lib import party_procedures as procedures
    from app.lib.party_utils import party_characters
    from app.lib import calendar
    from app.lib.wilderness import dungeon_event, wilderness_event

    group_name, name = path
    feature = {'wilderness': 'wilderness', 'dungeon': 'dungeon_turns'}.get(group_name)
    if feature and not system().has(feature) or name == 'camp' and not system().has('make_camp'):
        raise ValueError('This game system has no such procedure.')
    if group_name == 'calendar':
        if calendar.mode(party) == 'off':
            raise ValueError('This party’s calendar is off. Turn it on from the party page.')
        action = {'next-day': 'next', 'set': 'set', 'note': 'note'}[name]
        form = {
            'number': values.get('day'),
            'day': values.get('day'),
            'month': values.get('month'),
            'year': values.get('year'),
            'note': values.get('text'),
        }
        if name == 'set' and calendar.mode(party) == 'system' and (form['month'] is None or form['year'] is None):
            raise ValueError('Give the year, month and day of the date.')
        return procedures.calendar_change(party, action, {k: v for k, v in form.items() if v is not None})
    if (group_name, name) == ('wilderness', 'event'):
        night = values.get('night')
        return procedures.event_rolls(
            wilderness_event,
            procedures.wilderness_event_label,
            calendar.watch(party) == 'night' if night is None else night,
        )
    if (group_name, name) == ('wilderness', 'watch'):
        return calendar.next_watch(party)
    if (group_name, name) == ('dungeon', 'event'):
        return procedures.event_rolls(dungeon_event, procedures.dungeon_event_label)
    characters = party_characters(party)
    participants = in_play(characters)
    if not participants:
        raise ValueError('The party has no characters in play.')
    form = MultiDict()
    if group_name == 'wilderness':
        summarize, action = procedures.wilderness_summary, name
        if name == 'supply':
            form['bonus'] = str(values.get('bonus', 0))
        elif name == 'camp':
            if values.get('feed-mounts', True):
                form.setlist('mounts', [str(m.id) for m in procedures.wilderness_mounts(party, characters)])
            if values.get('resolve-deprivation'):
                form['resolve_deprivation'] = 'on'
        elif name == 'travel':
            for key in ('destination', 'path', 'distance', 'terrain', 'difficulty'):
                if values.get(key):
                    form[key] = str(values[key])
            form['vast'] = str(values.get('vast', 0))
            if not form.get('destination') and not form.get('path'):
                raise ValueError('Choose a destination on one of the party’s maps, or a path.')
    else:
        summarize, action = procedures.dungeon_summary, name
        if values.get('target'):
            form['target'] = str(values['target'])
    # Bump the party's version as the page does: an open party page then sees its resources changed.
    from app.models import Party

    Party.query.filter_by(id=party.id).update({Party.version: Party.version + 1}, synchronize_session=False)
    return summarize(action, participants, form, party, characters)


def pin(party: Party, warden: User, values: dict[str, str]) -> dict[str, Any]:
    """A pin in a hex of a party's hex map: a party note, as a member's pin on the map page."""
    from app.lib import hexes
    from app.lib.content_types import PARTY_NOTE
    from app.lib.discord_commands import reply, safe_name, site_url
    from app.lib.rich_content import normalize_content

    pointcrawl = db.session.get(PointcrawlMap, int(values['map'])) if str(values.get('map', '')).isdigit() else None
    row = (
        PartyPresentation.query.filter_by(entry_id=pointcrawl.entry_id, party_id=party.id, published=True).first()
        if pointcrawl is not None and pointcrawl.kind == 'hex'
        else None
    )
    if pointcrawl is None or row is None:
        raise ValueError('Choose one of the party’s hex maps from the list.')
    grid = pointcrawl.hex_grid or hexes.default_grid()
    label = str(values.get('hex', ''))
    if not (len(label) == 4 and label.isdigit()) or not hexes.inside(grid, int(label[:2]) - 1, int(label[2:]) - 1):
        raise ValueError('Give a hex of this map by its number, e.g. 0304.')
    if MapPin.query.filter_by(map_id=pointcrawl.id, party_id=party.id).count() >= 500:
        raise ValueError('This map has too many pins.')
    col, row_index = int(label[:2]) - 1, int(label[2:]) - 1
    x, y = hexes.center(grid, col, row_index)
    title = ' '.join(str(values.get('title', '')).split())[:200]
    if not title:
        raise ValueError('Give the pin a title.')
    body = normalize_content(str(values.get('note') or ''))
    color = values.get('color') if values.get('color') in PIN_COLORS else PIN_COLORS[0]
    note = ContentEntry(owner_id=party.owner, category=PARTY_NOTE, title=title, body=body)
    note.presentations.append(PartyPresentation(party=party, title=title, body=body))
    db.session.add(note)
    db.session.add(
        MapPin(
            map_id=pointcrawl.id,
            party_id=party.id,
            entry=note,
            created_by=warden.id,
            x=round(x, 2),
            y=round(y, 2),
            color=color,
        )
    )
    link = site_url(url_for('campaigns.party_map_view', party_id=party.id, map_id=pointcrawl.id))
    return reply(
        f'**Warden** pinned **{safe_name(title)}** in hex {label} of **{safe_name(row.title)}**.\n<{link}>',
        private=False,
    )


def reveal(party: Party, values: dict[str, str]) -> dict[str, Any]:
    """Reveal one of the campaign's articles to the party (its pins marked Reveal with the map too), and share its
    title, the start of its text and a link in the channel."""
    from app.lib.campaigns import reveal_entry, reveal_with_map
    from app.lib.discord_commands import reply, safe_name, site_url

    value = str(values.get('article', ''))
    entry = db.session.get(ContentEntry, int(value)) if value.isdigit() else None
    if entry is None or not _is_article(party, entry):
        raise ValueError('Choose an article of this party’s campaign from the list.')
    reveal_entry(entry, party)
    reveal_with_map(entry, party)
    count = 0
    if values.get('contents') and entry.pointcrawl is not None:
        for item in [node.entry for node in entry.pointcrawl.nodes] + [edge.entry for edge in entry.pointcrawl.edges]:
            reveal_entry(item, party)
            count += 1
    link = site_url(url_for('campaigns.party_entry', party_id=party.id, entry_id=entry.id))
    lines = [
        f'**Warden** revealed **{safe_name(entry.title or "Untitled")}**'
        + (f' and {count} of its points and paths' if count else '')
        + '.'
    ]
    summary = summary_text(entry.body)
    if summary:
        lines.append(f'> {safe_name(summary)}')
    lines.append(f'<{link}>')
    return reply('\n'.join(lines), private=False)


def _is_article(party: Party, entry: ContentEntry) -> bool:
    from app.lib.content_types import MAP_NOTE, PARTY_NOTE

    return (
        entry.campaign_id == party.campaign_id
        and party.campaign_id is not None
        and entry.category not in (MAP_NOTE, PARTY_NOTE)
    )


def summary_text(body: str, limit: int = 280) -> str:
    """The first paragraph of an article's Markdown, without headings, images or markup, cut at a word."""
    import re

    for block in re.split(r'\n\s*\n', body or ''):
        text = block.strip()
        if not text or text.startswith(('#', '!', '|', '```', '---')):
            continue
        text = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', text)
        text = re.sub(r'\[\[([^\]|]+)(?:\|([^\]]+))?\]\]', lambda m: m.group(2) or m.group(1), text)
        text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
        text = re.sub(r'<[^>]+>|[*_`>]', '', text)
        text = ' '.join(text.split())
        if not text:
            continue
        return text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + '…'
    return ''


def feed(payload: dict[str, Any], party: Party, values: dict[str, bool]) -> dict[str, Any]:
    """Whether the website's rolls and procedures for this party post to this channel."""
    from flask import current_app
    from app.lib.discord_commands import reply

    on = values.get('on')
    if type(on) is not bool:
        raise ValueError('Choose true or false.')
    if on and not current_app.config.get('DISCORD_BOT_TOKEN'):
        raise ValueError('This site cannot post to Discord: its administrator has not set a bot token.')
    binding = db.session.get_one(DiscordChannel, (payload['guild_id'], payload['channel_id']))
    binding.feed = on
    if on:
        return reply(
            'Rolls and procedures from the website now post here, except private ones. '
            'The Kettlewright app needs permission to send messages in this channel.',
            private=False,
        )
    return reply('Rolls and procedures from the website no longer post here.', private=False)
