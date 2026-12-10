"""Small guild-only command surface. Mutations commit with the interaction receipt."""

from __future__ import annotations

from kettlewright import system
import math
import re

from flask import current_app, url_for

from app.lib.character_rolls import roll_character
from app.models import DiscordAccount, DiscordChannel, DiscordSelection, Party, User, db
from app.lib.party_utils import party_characters
from app.lib.warden_rolls import roll_warden
from app.lib.discord_character import act, option, player_choices, player_commands
from collections.abc import Sequence
from typing import Any, TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from app.models.character import Character
    from app.models.job import Job

ChoiceT = TypeVar('ChoiceT', 'Character', Party)

# /warden roll kinds besides dice: the system's Warden rolls (Reaction Roll, Die of Fate in Cairn).
WARDEN_ROLLS = {roll.key: roll.label for roll in system().warden_rolls}


def command_definition() -> dict[str, Any]:
    """/kw: the channel's party. /pc has the selected character's commands, /warden the Warden's (#607)."""
    commands = [
        (
            'select',
            'Choose your active character in this channel',
            [option('character', 'Your character in this party', required=True, autocomplete=True)],
        ),
        (
            'party',
            'Show this channel’s party: its roster, where it is and its day',
            [dict(type=4, name='page', description='Roster page', min_value=1)],
        ),
        ('jobs', 'The campaign’s job board: posted jobs and the party’s own', []),
    ]
    return dict(
        name='kw',
        description='Kettlewright: this channel’s party',
        type=1,
        contexts=[0],
        integration_types=[0],
        options=[
            dict(type=1, name=name, description=description, options=options) for name, description, options in commands
        ],
    )


def pc_command_definition() -> dict[str, Any]:
    return dict(
        name='pc',
        description='Your selected character: sheet, dice and inventory',
        type=1,
        contexts=[0],
        integration_types=[0],
        options=[
            dict(type=1, name=name, description=description, options=options)
            for name, description, options in player_commands()
        ],
    )


def warden_roll_options() -> list[dict[str, Any]]:
    """/warden roll's options (#607); its buttons stay kw:warden-roll."""
    return [
        option(
            'kind',
            'Roll type (default: dice)',
            choices=[
                dict(name='Roll Dice', value='dice'),
                *(dict(name=label, value=key) for key, label in WARDEN_ROLLS.items()),
            ],
        ),
        option('dice', 'For example d20, 2d6 or d6+d8; omit to show dice buttons', max_length=30),
        dict(type=5, name='public', description='Share this roll with the channel and party (default: false)'),
    ]


# Which subcommands each command has: /kw select, /pc roll.
COMMANDS = {'kw': ('select', 'party', 'jobs'), 'pc': tuple(name for name, _d, _o in player_commands())}


def not_connected() -> ValueError:
    return ValueError('Connect your Kettlewright account first: ' + site_url(url_for('discord.settings')))


def reply(content: str, private: bool = True) -> dict[str, Any]:
    return {
        'type': 4,
        'data': {'content': content[:2000], 'allowed_mentions': {'parse': []}, **({'flags': 64} if private else {})},
    }


def safe_name(text: str) -> str:
    return re.sub(r'([\\`*_{}\[\]()<>~|])', r'\\\1', str(text or '').replace('\n', ' '))


def site_url(path: str) -> str:
    return current_app.config['DISCORD_BASE_URL'].rstrip('/') + path


def linked_party(guild_id: str | None, channel_id: str | None, lock: bool = False) -> tuple[DiscordChannel, Party]:
    binding = db.session.get(DiscordChannel, (guild_id, channel_id))
    party = None
    if binding is not None:
        query = Party.query.filter_by(id=binding.party_id)
        # Serialize read-modify-write player actions within this party on databases
        # with row locks. SQLite serializes writes when the receipt is inserted.
        party = query.with_for_update().populate_existing().first() if lock else query.first()
    # A transferred party or disconnected Warden must be explicitly bound again.
    if (
        binding is None
        or not party
        or party.owner != binding.linked_by
        or not db.session.get(DiscordAccount, binding.linked_by)
        or not db.session.get(User, binding.linked_by)
    ):
        raise ValueError('This channel needs a party binding. Its Warden can use /warden bind.')
    return binding, party


def resolve_choice(objects: Sequence[ChoiceT], value: object) -> ChoiceT:
    matches = [obj for obj in objects if str(obj.id) == str(value)]
    if not matches:
        matches = [obj for obj in objects if obj.name.casefold() == str(value).casefold()]
    if len(matches) != 1:
        raise ValueError('Choose a matching entry from autocomplete (names may not be unique).')
    return matches[0]


def command_parts(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    data = payload.get('data', {})
    if payload.get('type') == 3:
        if data.get('component_type') != 2:
            raise ValueError('Unknown button.')
        match = re.fullmatch(
            r'kw:warden-roll:(\d+):(\d+):([01]):(d(?:4|6|8|10|12|20|100)|2d6|%s)'
            % '|'.join(map(re.escape, WARDEN_ROLLS)),
            data.get('custom_id', ''),
        )
        if match:
            roll = match[4]
            return 'warden-roll', dict(
                button_user=int(match[1]),
                button_party=int(match[2]),
                public=match[3] == '1',
                kind=roll if roll in WARDEN_ROLLS else 'dice',
                **({} if roll in WARDEN_ROLLS else dict(dice=roll)),
            )
        match = re.fullmatch(r'kw:roll:(\d+):(\d+):(d(?:4|6|8|10|12|20|100)|2d6)', data.get('custom_id', ''))
        if not match:
            raise ValueError('Unknown button. Open /pc roll again.')
        return 'roll', dict(button_user=int(match[1]), button_character=int(match[2]), dice=match[3])
    if data.get('name') not in COMMANDS or len(data.get('options', [])) != 1:
        raise ValueError('Unknown command.')
    subcommand = data['options'][0]
    if subcommand.get('name') not in COMMANDS[data['name']]:
        raise ValueError('Unknown command.')
    return subcommand['name'], {o['name']: o.get('value') for o in subcommand.get('options', [])}


def named_choices(candidates: list[Any], query: str) -> list[dict[str, str]]:
    return [
        dict(name=f'{c.name} (#{c.id})'[:100], value=str(c.id))
        for c in candidates
        if query in c.name.casefold() or query == str(c.id)
    ][:25]


def autocomplete(payload: dict[str, Any], account: DiscordAccount | None) -> dict[str, Any]:
    choices = []
    try:
        name, values = command_parts(payload)
        if not account or not db.session.get(User, account.user_id):
            return {'type': 8, 'data': {'choices': []}}
        if name == 'select':
            _, party = linked_party(payload['guild_id'], payload['channel_id'])
            candidates = [c for c in party_characters(party) if c.owner == account.user_id]
            query = str(values.get('character', '')).casefold()
        else:
            _, party = linked_party(payload['guild_id'], payload['channel_id'])
            characters = party_characters(party)
            selection = db.session.get(DiscordSelection, (account.user_id, payload['guild_id'], payload['channel_id']))
            character = next(
                (c for c in characters if selection and c.id == selection.character_id and c.owner == account.user_id),
                None,
            )
            if character is None:
                return {'type': 8, 'data': {'choices': []}}
            focused = next(
                (o['name'] for o in payload['data']['options'][0].get('options', []) if o.get('focused')), ''
            )
            return {'type': 8, 'data': {'choices': player_choices(name, focused, values, character, characters)}}
        choices = named_choices(candidates, query)
    except (ValueError, KeyError):
        pass
    return {'type': 8, 'data': {'choices': choices}}


def execute(
    payload: dict[str, Any], account: DiscordAccount | None
) -> tuple[dict[str, Any], tuple[Party | None, str, str, int | None] | None]:
    """Return (Discord response, optional post-commit roll notification)."""
    name, values = command_parts(payload)
    if not account or not db.session.get(User, account.user_id):
        raise not_connected()
    user_id = account.user_id
    guild_id, channel_id = payload['guild_id'], payload['channel_id']
    scope = dict(guild_id=guild_id, channel_id=channel_id)
    _, party = linked_party(guild_id, channel_id, lock=True)
    characters = party_characters(party)
    if user_id != party.owner and not any(c.owner == user_id for c in characters):
        raise PermissionError('You are not a member of this party.')
    if name == 'warden-roll':
        return execute_warden_roll(payload, values, user_id, party)
    if name == 'party':  # With where the party is and its day (#607).
        page = values.get('page', 1)
        pages = max(1, math.ceil(len(characters) / 10))
        if type(page) is not int or not 1 <= page <= pages:
            raise ValueError(f'Choose a page between 1 and {pages}.')
        # Each character's attributes in its game system (STR, DEX, WIL in Cairn), then HP.
        roster = (
            '\n'.join(
                f'{safe_name(c.name)} — '
                + ', '.join(f'{stat.abbr} {c.get_stat(stat.key) or 0}' for stat in system().attributes)
                + f', HP {c.hpValue()[0]}/{c.hp_max or 0}'
                for c in characters[(page - 1) * 10 : page * 10]
            )
            or 'No characters yet.'
        )
        where = where_text(party).split('\n', 1)[1]
        return reply(
            f'**{safe_name(party.name)}** ({page}/{pages})\n{roster}\n{where}\n<{party_link(party)}>', private=False
        ), None
    if name == 'jobs':
        return reply(jobs_text(party), private=False), None
    key = (user_id, guild_id, channel_id)
    selection = db.session.get(DiscordSelection, key)
    if name == 'select':
        chosen = resolve_choice([c for c in characters if c.owner == user_id], values.get('character'))
        if not selection:
            selection = DiscordSelection(user_id=user_id, **scope)
            db.session.add(selection)
        selection.character_id = chosen.id
        return reply(
            f'Selected **{safe_name(chosen.name)}** in this channel. Use /pc sheet or /pc roll dice:d20.'
        ), None
    character = next(
        (c for c in characters if selection and c.id == selection.character_id and c.owner == user_id), None
    )
    if character is None:
        raise ValueError('Select one of your characters in this party first: /kw select.')
    if payload.get('type') == 3 and (values['button_user'] != user_id or values['button_character'] != character.id):
        raise PermissionError('These buttons belong to another selection. Open /pc roll for your current character.')
    if name == 'sheet':
        owner = db.session.get_one(User, user_id)
        link = site_url(url_for('main.character', username=owner.username, url_name=character.url_name or ''))
        conditions = (
            ', '.join(condition.label for condition in system().conditions if getattr(character, condition.key))
            or 'None'
        )
        # The character's attributes in its game system (STR, DEX, WIL in Cairn).
        attributes = ' · '.join(
            f'{stat.abbr} {character.get_stat(stat.key) or 0}/{character.get_stat(stat.key + "_max") or 0}'
            for stat in system().attributes
        )
        text = (
            f'**{safe_name(character.name)}**\n'
            f'{attributes}\n'
            f'HP {character.hpValue()[0]}/{character.hp_max or 0} · Armor {character.armorValue()}\n'
            f'Conditions: {conditions}\n<{link}>'
        )
        return reply(text, private=False), None
    if name == 'roll':
        if 'dice' not in values:
            response = reply(f'Roll for **{safe_name(character.name)}**. Results appear in this channel and KW.')
            dice = ('d4', 'd6', 'd8', 'd10', 'd12', 'd20', 'd100', '2d6')
            buttons = [dict(type=2, style=1, label=d, custom_id=f'kw:roll:{user_id}:{character.id}:{d}') for d in dice]
            response['data']['components'] = [
                dict(type=1, components=buttons[:5]),
                dict(type=1, components=buttons[5:]),
            ]
            return response, None
        result, rolled_in = roll_character(user_id, character, values.get('dice'), expected_party=party.id)
        return reply(f'**{safe_name(character.name)}** rolled **{result["result"]}**', private=False), (
            rolled_in,
            character.name,
            result['result'],
            None,
        )
    confirmation = act(name, values, character, characters, safe_name)
    if confirmation is not None:
        return reply(confirmation), None
    raise ValueError('Unknown command.')


def bind_channel(payload: dict[str, Any], user_id: int, name: str, values: dict[str, str]) -> dict[str, Any]:
    """/warden bind and unbind: the channel's party, for its Warden with Manage Channels."""
    guild_id, channel_id = payload['guild_id'], payload['channel_id']
    scope = dict(guild_id=guild_id, channel_id=channel_id)
    permissions = int(payload.get('member', {}).get('permissions', 0))
    if not permissions & (8 | 16):  # ADMINISTRATOR or MANAGE_CHANNELS
        raise PermissionError('You need Manage Channels permission to change the binding.')
    binding = db.session.get(DiscordChannel, (guild_id, channel_id))
    old_party = db.session.get(Party, binding.party_id) if binding else None
    if old_party and old_party.owner != user_id:
        raise PermissionError('Only the current party’s Warden can change this binding.')
    if name == 'unbind':
        if binding:
            db.session.delete(binding)
        DiscordSelection.query.filter_by(**scope).delete()
        return reply('Party unbound. Character selections in this channel were cleared.')
    party = resolve_choice(Party.query.filter_by(owner=user_id).all(), values.get('party'))
    if not binding:
        binding = DiscordChannel(**scope)
        db.session.add(binding)
    binding.party_id, binding.linked_by = party.id, user_id
    DiscordSelection.query.filter_by(**scope).delete()
    return reply(
        f'Bound to **{safe_name(party.name)}**. Party cards and rolls requested here will be visible '
        'to everyone who can read this channel. Each player should use /kw select.'
    )


def execute_warden_roll(
    payload: dict[str, Any], values: dict[str, Any], user_id: int, party: Party
) -> tuple[dict[str, Any], tuple[Party | None, str, str, int | None] | None]:
    if party.owner != user_id:
        raise PermissionError('Only the current party’s Warden can use /warden roll.')
    if payload.get('type') == 3 and (values['button_user'] != user_id or values['button_party'] != party.id):
        raise PermissionError('These buttons belong to another Warden or party. Open /warden roll again.')
    public = values.get('public', False)
    if type(public) is not bool:
        raise ValueError('Choose true or false for public.')
    kind = values.get('kind', 'dice')
    if kind != 'dice' and system().warden_roll(kind) is None:  # The system's rolls (kettlewright).
        raise ValueError('Unknown roll type.')
    if kind != 'dice' and 'dice' in values:
        raise ValueError('Use dice only with kind:dice.')
    if kind == 'dice' and 'dice' not in values:
        visibility = (
            'Public: results appear in this channel and KW’s party history.'
            if public
            else 'Private: only you see the results.'
        )
        response = reply(f'Roll as **Warden** for **{safe_name(party.name)}**. {visibility}')
        rolls = [(d, d) for d in ('d4', 'd6', 'd8', 'd10', 'd12', 'd20', 'd100', '2d6')]
        rolls += [(roll.label, roll.key) for roll in system().warden_rolls]
        buttons = [
            dict(type=2, style=1, label=label, custom_id=f'kw:warden-roll:{user_id}:{party.id}:{int(public)}:{roll}')
            for label, roll in rolls
        ]
        response['data']['components'] = [
            dict(type=1, components=buttons[row : row + 5]) for row in range(0, len(buttons), 5)
        ]
        return response, None
    result = roll_warden(db.session.get(User, user_id), party, kind, values.get('dice'), public=public)
    return reply(f'**Warden** rolled **{result["result"]}**', private=not public), (
        party,
        'Warden',
        result['result'],
        None if public else user_id,
    )


def party_link(party: Party) -> str:
    owner = db.session.get_one(User, party.owner)
    return site_url(url_for('party.party_view', ownername=owner.username, party_url=party.party_url or ''))


def where_text(party: Party) -> str:
    """Where the party is on each of its maps (#604), where it's headed, and its day and watch (#607)."""
    from app.lib.travel import travel_choices
    from app.lib import calendar

    lines = [f'**{safe_name(party.name)}**']
    if calendar.mode(party) != 'off':
        today = calendar.today(party)
        if system().has('wilderness'):
            today += f' · {calendar.watch_name(calendar.watch(party))}'
        lines.append(safe_name(today))
    placed = False
    for choice in travel_choices(party):
        if not choice.get('at') and not choice.get('goal_label'):
            continue
        placed = True
        line = f'{safe_name(choice["title"])}: ' + (
            f'at {safe_name(choice["at"])}' if choice.get('at') else 'not placed yet'
        )
        if choice.get('goal_label'):
            line += f', headed for {safe_name(choice["goal_label"])}'
            journey = choice.get('journey')
            if journey:
                line += f' ({journey.get("done", 0)} of {journey.get("watches", 0)} watches)'
        lines.append(f'{line} <{site_url(choice["url"])}>')
    if not placed:
        lines.append('The party is not on any of its maps yet.')
    return '\n'.join(lines)


def jobs_text(party: Party) -> str:
    """The job board the party sees on its page (#465): its own jobs, then the posted ones."""
    from app.lib.jobs import board

    if party.campaign is None:
        return 'This party is not in a campaign, so it has no job board.'
    columns = board(party.campaign, party)

    def line(job: Job) -> str:
        return f'• **{safe_name(job.title)}**' + (f' — {safe_name(job.pay)}' if job.pay else '')

    lines = [f'**Job board** of {safe_name(party.campaign.name)}']
    if columns['mine']:
        lines += ['Taken by this party:'] + [line(job) for job in columns['mine'][:10]]
    if columns['posted']:
        lines += ['Posted:'] + [line(job) for job in columns['posted'][:15]]
    if not columns['mine'] and not columns['posted']:
        lines.append('No jobs posted.')
    lines.append(f'<{party_link(party)}#jobs>')
    return '\n'.join(lines)
