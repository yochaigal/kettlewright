"""Player sheet actions. The caller checks ownership and commits the interaction."""

from __future__ import annotations

from kettlewright import system

from collections.abc import Mapping, Sequence
from typing import Any, TYPE_CHECKING, TypeVar

from werkzeug.exceptions import HTTPException

from app.lib.data import load_market, sanitize_data
from app.lib.inventory import FATIGUE_NAME, Inventory
from app.lib.inventory_slots import item_size
from app.lib.ground_items import drop_item, drop_container, ground_items, pickup_item
from app.models import Party, db

if TYPE_CHECKING:
    from app.models.character import Character

EntryT = TypeVar('EntryT', bound=Mapping[str, Any])


# The commands' choices are the game system's (kettlewright). /pc stat names: {'hp': 'hp', 'str': 'strength', ...}.
STATS = {stat.abbr.lower(): stat.key for stat in system().stats}
# /pc condition choices: conditions a player sets (not one that puts a character out of play, like Dead).
CONDITIONS = {
    condition.key: condition.label for condition in system().conditions if 'out_of_play' not in condition.effects
}


def stat_field(character: Character, name: Any) -> str | None:
    """'str' -> 'strength' in the game system; None for a stat it doesn't have."""
    return {stat.abbr.lower(): stat.key for stat in system().stats}.get(name)


ITEM_ACTIONS = ('use', 'remove', 'drop', 'transfer', 'move')
# /pc drop's autocomplete value for a container: it is dropped with its contents.
CONTAINER = 'container:'


def option(name: str, description: str, **kwargs: int | list[dict[Any, Any]]) -> dict[str, Any]:
    return dict(type=3, name=name, description=description, **kwargs)


def integer(name: str, description: str, minimum: int = 0, maximum: int = 9999, **kwargs: bool) -> dict[str, Any]:
    return dict(type=4, name=name, description=description, min_value=minimum, max_value=maximum, **kwargs)


def player_commands() -> list[tuple[str, str, list[Any]]]:
    """/pc: the selected character's sheet, dice and inventory."""
    item = option('item', 'Item in your inventory', required=True, autocomplete=True)
    container = option('container', 'Your destination container (default: main)', autocomplete=True)
    return [
        ('sheet', 'Show your selected character in the channel', []),
        (
            'roll',
            'Roll dice for your selected character',
            [option('dice', 'For example d20, 2d6 or d6+d8; omit to show dice buttons', max_length=30)],
        ),
        (
            'stat',
            'Change a current stat on your selected character',
            [
                option('stat', 'Stat to change', required=True, choices=[dict(name=s.upper(), value=s) for s in STATS]),
                integer('value', 'Amount to add/subtract, or the new value with mode:set', -9999, required=True),
                option(
                    'mode',
                    'Default: change by the amount',
                    choices=[dict(name='Change by amount', value='change'), dict(name='Set value', value='set')],
                ),
            ],
        ),
        (
            'condition',
            'Set or clear a condition on your character',
            [
                option(
                    'condition',
                    'Condition',
                    required=True,
                    choices=[dict(name=label, value=key) for key, label in CONDITIONS.items()],
                ),
                dict(type=5, name='active', description='True to apply, false to clear', required=True),
            ],
        ),
        ('fatigue', 'Add Fatigue to your main inventory', [integer('amount', 'How much Fatigue (default: 1)', 1, 10)]),
        ('inventory', 'Privately list your items and containers', [integer('page', 'Inventory page', 1)]),
        (
            'add',
            'Add a catalog item or a custom item to your inventory',
            [
                option(
                    'name',
                    'Choose from the catalog or enter a custom name',
                    required=True,
                    autocomplete=True,
                    max_length=100,
                ),
                container,
                option('tags', 'Custom tags separated by commas, e.g. bulky,d8,uses', max_length=200),
                integer('uses', 'Remaining uses'),
                integer('charges', 'Remaining and maximum charges'),
                option('description', 'Item description', max_length=1000),
            ],
        ),
        (
            'use',
            'Spend uses or charges; optionally remove the exhausted item',
            [
                item,
                integer('amount', 'How many to spend (default: 1)', 1),
                option(
                    'resource',
                    'Counter to spend (default: uses)',
                    choices=[dict(name=s, value=s) for s in ('uses', 'charges')],
                ),
                dict(type=5, name='remove-empty', description='Remove the item when this counter reaches zero'),
            ],
        ),
        ('remove', 'Permanently remove an item (including Fatigue)', [item]),
        (
            'drop',
            'Leave an item, or a container with its contents, on the ground',
            [
                option('item', 'An item, or one of your containers', required=True, autocomplete=True),
                option('place', 'Where are you leaving it?', required=True, max_length=200),
            ],
        ),
        ('ground', 'List items on the ground and where they were dropped', [integer('page', 'Items page', 1)]),
        (
            'pickup',
            'Pick up an item from the ground into your main inventory',
            [option('item', 'Item on the ground in this party', required=True, autocomplete=True)],
        ),
        (
            'move',
            'Move an item between your personal containers',
            [item, option('container', 'Your destination container', required=True, autocomplete=True)],
        ),
        (
            'transfer',
            'Give one of your items to another character in this party',
            [item, option('character', 'Recipient character (main inventory)', required=True, autocomplete=True)],
        ),
        (
            'note',
            'Append text to your character notes without replacing them',
            [option('text', 'Text to append; not posted to the channel', required=True, max_length=2000)],
        ),
    ]


def text_pages(lines: list[str], limit: int = 1600) -> list[list[str]]:
    """The lines in as few pages as fit in Discord's 2000-character messages, with room for a heading. At least one."""
    pages: list[list[str]] = [[]]
    size = 0
    for line in lines:
        if pages[-1] and size + len(line) + 1 > limit:
            pages.append([])
            size = 0
        pages[-1].append(line)
        size += len(line) + 1
    return pages


def number(value: object, minimum: int = 0, maximum: int = 9999) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise ValueError(f'Enter a whole number between {minimum} and {maximum}.')
    return value


def clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'Enter text between 1 and {limit} characters.')
    return sanitize_data(value.strip())


def choose_entry(entries: Sequence[EntryT], value: object) -> EntryT:
    matches = [entry for entry in entries if str(entry['id']) == str(value)]
    if not matches:
        matches = [entry for entry in entries if entry['name'].casefold() == str(value).casefold()]
    if len(matches) != 1:
        raise ValueError('Choose a matching entry from autocomplete (names may not be unique).')
    return matches[0]


def player_choices(
    name: str, focused: str, values: dict[str, str], character: Character, characters: list[Character]
) -> list[dict[str, str]]:
    """Only called after checking live selection and party membership."""
    query = str(values.get(focused, '')).casefold()
    if name == 'add' and focused == 'name':
        candidates = [(i['name'], i['name']) for i in load_market()]
    elif name == 'pickup' and focused == 'item':
        party = db.session.get(Party, character.party_id)
        candidates = [
            (f'{i["name"][:30]} — {i.get("ground_place", "")[:28]} (#{i["id"]})', str(i['id']))
            for i in ground_items(party)
        ]
    elif name in ITEM_ACTIONS and focused == 'item':
        containers = {c['id']: c['name'] for c in character.container_list}
        candidates = [
            (f'{i["name"][:40]} — {str(containers.get(i["location"], i["location"]))[:15]} (#{i["id"]})', str(i['id']))
            for i in character.item_list
            if 'carrying' not in i
        ]
        if name == 'drop':  # A container goes with its contents (not the main inventory).
            candidates += [
                (f'{name_} — container and contents (#{key})', f'{CONTAINER}{key}')
                for key, name_ in containers.items()
                if key != 0
            ]
    elif name in ('add', 'move') and focused == 'container':
        candidates = [(f'{c["name"]} (#{c["id"]})', str(c['id'])) for c in character.container_list]
    elif name == 'transfer' and focused == 'character':
        candidates = [(f'{c.name} (#{c.id})', str(c.id)) for c in characters if c.id != character.id]
    else:
        candidates = []
    return [
        dict(name=label[:100], value=value)
        for label, value in candidates
        if query in label.casefold() or query == value.casefold()
    ][:25]


def act(
    name: str, values: dict[str, Any], character: Character, characters: list[Character], safe_name: Any
) -> str | None:
    """Return private confirmation text, or None for non-player commands."""
    who = f'**{safe_name(character.name)}**'
    if name == 'drop' and str(values.get('item', '')).startswith(CONTAINER):
        container = choose_entry(character.container_list, values['item'][len(CONTAINER) :])
        try:
            drop_container(character.id, character.owner, character.party_id, container['id'], values.get('place'))
        except HTTPException as error:
            raise ValueError(error.description) from error
        return (
            f'{who}: dropped {safe_name(container["name"])} with its contents — {safe_name(values["place"].strip())}.'
        )
    if name == 'ground':
        items = ground_items(db.session.get(Party, character.party_id))
        pages = max(1, (len(items) + 2) // 3)
        page = number(values.get('page', 1), 1, pages)
        lines = [
            f'• {safe_name(i["name"][:80])} — {safe_name(i.get("ground_place", "")[:200])}'
            for i in items[(page - 1) * 3 : page * 3]
        ]
        return (
            f'**on the ground** ({page}/{pages})\n'
            + ('\n'.join(lines) or 'No items.')
            + '\nUse /pc pickup to pick an item up.'
        )
    if name == 'pickup':
        items = ground_items(db.session.get(Party, character.party_id))
        item = choose_entry(items, values.get('item'))
        try:
            pickup_item(character.id, character.owner, character.party_id, item['id'])
        except HTTPException as error:
            raise ValueError(error.description) from error
        return f'{who}: picked up {safe_name(item["name"])}.'
    if name == 'stat':
        field = stat_field(character, values.get('stat'))
        if not field or values.get('mode', 'change') not in ('change', 'set'):
            names = ', '.join(stat.abbr for stat in system().stats)  # The system's stats (kettlewright).
            raise ValueError(f'Choose one of {names} and a valid mode.')
        amount = number(values.get('value'), -9999)
        old = character.get_stat(field) or 0  # A column, or system_stats for a stat without one (#487).
        value = amount if values.get('mode') == 'set' else old + amount
        # Within the stat's bounds (kettlewright): its maximum, or -3..+3 for a modifier.
        lowest, highest = system().stat_bounds(field, character.get_stat(field + '_max') or 0)
        if not lowest <= value <= highest:
            raise ValueError(
                f'The resulting {values["stat"].upper()} must be between {lowest} and {highest}. '
                'No changes saved; use mode:set to record the intended value.'
            )
        character.set_stat(field, value)
        switched = character.apply_thresholds()
        maximum = character.get_stat(field + '_max') if system().known_stat(field).has_max else None
        text = f'{who}: {values["stat"].upper()} {old} → {value}' + (f'/{maximum}.' if maximum is not None else '.')
        if switched:
            text += ' Now ' + ', '.join(c.label for key in switched if (c := system().condition(key))) + '.'
        if field == 'hp' and character.hpValue()[0] != value:
            text += f' Effective HP is {character.hpValue()[0]} because of panic or inventory load.'
        return text
    if name == 'condition':
        field, active = values.get('condition'), values.get('active')
        # The game system's conditions, but Dead (Deprived and Panicked in Cairn).
        if field not in [key for key in system().condition_keys if key != 'dead'] or type(active) is not bool:
            raise ValueError('Choose deprived or panicked and set active to true or false.')
        setattr(character, field, active)
        return f'{who}: {field.title()} {"applied" if active else "cleared"}. Effective HP: {character.hpValue()[0]}.'
    if name == 'note':
        text = clean_text(values.get('text'), 2000)
        notes = (character.notes or '') + ('\n' if character.notes else '') + text
        if len(notes) > 2000:
            raise ValueError(
                'Character notes would exceed 2000 characters. Edit them in KW first; nothing was appended.'
            )
        character.notes = notes
        return f'Note appended to {who} in KW.'
    if name not in (*ITEM_ACTIONS, 'add', 'fatigue', 'inventory'):
        return None
    inventory = Inventory(character)
    if name == 'inventory':
        items = character.item_list
        containers = {c['id']: c['name'] for c in inventory.containers}
        lines = []
        for item in items:
            counters = ''.join(f' · {key}: {item[key]}' for key in ('uses', 'charges') if key in item)
            location = safe_name(containers.get(item['location'], str(item['location']))[:80])
            lines.append(f'• {safe_name(item["name"][:100])} — {location}{counters}')
        # As many as a message holds (#683): five to a page hid the newest items and the petty ones on later pages.
        pages = text_pages(lines)
        page = number(values.get('page', 1), 1, len(pages))
        return (
            f'{who} — inventory ({page}/{len(pages)})\n'
            + ('\n'.join(pages[page - 1]) or 'No items.')
            + (f'\n**More items: /pc inventory page:{page + 1}**' if page < len(pages) else '')
            + '\nUse /pc use, remove, drop, move or transfer; autocomplete identifies each item.'
        )
    if name in ('add', 'fatigue'):
        container = choose_entry(inventory.containers, values.get('container', '0'))
        amount = number(values.get('amount', 1), 1, 10) if name == 'fatigue' else 1
        if name == 'fatigue':
            if FATIGUE_NAME is None:
                raise ValueError('This game system has no Fatigue.')
            item_name, tags, uses, charges, description = FATIGUE_NAME, [], 0, 0, ''
        else:
            item_name = clean_text(values.get('name'), 100)
            catalog: dict[str, Any] = next(
                (i for i in load_market() if i['name'].casefold() == values['name'].strip().casefold()), {}
            )
            tags = catalog.get('tags', [])
            if 'tags' in values:
                tags = [t.strip() for t in clean_text(values['tags'], 200).split(',') if t.strip()]
            sizes = [tag for tag, _ in system().inventory.sizes if tag in tags]  # petty, bulky in Cairn.
            if len(sizes) > 1:
                raise ValueError(f'An item cannot be both {" and ".join(sizes)}.')
            tags = list(tags)
            uses = number(values.get('uses', catalog.get('uses', 0)))
            charges = number(values.get('charges', catalog.get('charges', 0)))
            for resource in ('uses', 'charges'):
                if resource in values and resource not in tags:
                    tags.append(resource)
            description = (
                clean_text(values['description'], 1000) if 'description' in values else catalog.get('description', '')
            )
        for _ in range(amount):
            created = inventory.create_item(
                item_name, ','.join(tags), uses, charges, charges, container['id'], description, commit=False
            )
            if created is None:
                raise ValueError('Not enough free slots in that container. Nothing was added.')
        return f'{who}: added {amount} × {safe_name(item_name)} to {safe_name(container["name"])}.'
    item = choose_entry(character.item_list, values.get('item'))
    if 'carrying' in item:
        raise ValueError('Manage carrying markers through their container in KW.')
    if name == 'use':
        resource = values.get('resource', 'uses')
        if resource not in ('uses', 'charges') or resource not in item or resource not in item.get('tags', []):
            raise ValueError('This item has no such counter. Choose uses or charges for an appropriate item.')
        amount = number(values.get('amount', 1), 1)
        if item[resource] < amount:
            raise ValueError(f'Only {item[resource]} {resource} remain. Nothing was changed.')
        remove_empty = values.get('remove-empty', False)
        if type(remove_empty) is not bool:
            raise ValueError('Set remove-empty to true or false.')
        remaining = item[resource] - amount
        if remaining == 0 and remove_empty:
            inventory.delete_item(item['location'], item['id'], commit=False)
            return f'{who}: used {safe_name(item["name"])} and removed the exhausted item.'
        items = character.item_list
        for entry in items:
            if str(entry['id']) == str(item['id']):
                if resource == 'uses':
                    entry['max_uses'] = max(entry.get('max_uses', entry['uses']), entry['uses'])
                entry[resource] = remaining
        character.item_list = items
        return f'{who}: {safe_name(item["name"])} — {remaining} {resource} remaining.'
    if name == 'remove':
        inventory.delete_item(item['location'], item['id'], commit=False)
        return f'{who}: removed {safe_name(item["name"])}.'
    if item['name'] == FATIGUE_NAME:
        raise ValueError('Fatigue cannot be dropped, moved or transferred. Use /pc remove when it is cleared.')
    if name == 'transfer':
        recipients = [c for c in characters if c.id != character.id]
        choices = [dict(id=c.id, name=c.name) for c in recipients]
        recipient_id = choose_entry(choices, values.get('character'))['id']
        recipient = next(c for c in recipients if c.id == recipient_id)
        try:
            inventory.transfer_item(item['id'], recipient, commit=False)
        except HTTPException as error:
            raise ValueError(error.description) from error
        return f'{who}: gave {safe_name(item["name"])} to **{safe_name(recipient.name)}**.'
    if name == 'drop':
        try:
            drop_item(character.id, character.owner, character.party_id, item['id'], values.get('place'))
        except HTTPException as error:
            raise ValueError(error.description) from error
        return f'{who}: dropped {safe_name(item["name"])} on the ground — {safe_name(values["place"].strip())}.'
    target = choose_entry(inventory.containers, values.get('container'))
    if item['location'] == target['id']:
        raise ValueError('This item is already in that container.')
    if inventory.container_slots(target) + item_size(item) > int(target['slots']):
        raise ValueError('Destination container has insufficient free slots.')
    inventory.pin_slots(item['location'])
    inventory.pin_slots(target['id'])
    items = character.item_list
    for entry in items:
        if str(entry['id']) == str(item['id']):
            entry['location'] = target['id']
            entry.pop('slot', None)
    character.item_list = items
    return f'{who}: moved {safe_name(item["name"])} to {safe_name(target["name"])}.'
