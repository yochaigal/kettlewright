"""Shared party ground storage for web and Discord; callers own the transaction."""

from __future__ import annotations

import json
import uuid

from flask import abort
from sqlalchemy import update

from app.lib.inventory import FATIGUE_NAME, Inventory
from app.lib.inventory_slots import item_size
from app.models import Character, Party, db
from app.models.types import json_list
from collections.abc import Mapping
from typing import Any

GROUND_NAME = 'on the ground'


def ground_container(party: Party) -> dict[str, Any] | None:
    return next((c for c in party.container_list if c.get('on_the_ground')), None)


def ground_items(party: Party | None) -> list[dict[str, Any]]:
    if party is None:
        return []
    container = ground_container(party)
    return [i for i in party.item_list if container and i['location'] == container['id']]


def owned_members(party: Party, user_id: int) -> list[Character]:
    return (
        Character.query.filter(
            Character.id.in_(json.loads(party.members or '[]')),
            Character.party_id == party.id,
            Character.owner == user_id,
        )
        .order_by(Character.id)
        .all()
    )


def validate_place(place: str | None) -> str:
    if not isinstance(place, str) or not 1 <= len(place.strip()) <= 200:
        abort(400, description='Describe where it was dropped (1–200 characters).')
    return place.strip()


def ground_revision(containers: str | None) -> int:
    return next((c.get('ground_revision', 0) for c in json_list(containers) if c['id'] == 0), 0)


def mark_ground_change(character: Character) -> None:
    containers = character.container_list
    for container in containers:
        if container['id'] == 0:
            container['ground_revision'] = container.get('ground_revision', 0) + 1
    character.container_list = containers


def preserve_ground(
    party: Party, items: list[dict[str, Any]], containers: list[dict[str, Any]]
) -> tuple[list[dict[Any, Any]], list[dict[Any, Any]]]:
    """An old full-party editor must not undo other players' ground actions."""
    current = ground_container(party)
    ground_ids = {c['id'] for c in containers if c.get('on_the_ground')}
    if current:
        ground_ids.add(current['id'])
    return (
        [i for i in items if i['location'] not in ground_ids] + ground_items(party),
        [c for c in containers if c['id'] not in ground_ids] + ([current] if current else []),
    )


def ensure_ground(party: Party, size: int) -> int:
    containers = party.container_list
    target: dict[str, Any] | None = next((c for c in containers if c.get('on_the_ground')), None)
    if target is None:
        target = dict(
            id=max((c['id'] for c in containers), default=0) + 1, name=GROUND_NAME, slots=0, on_the_ground=True
        )
        containers.append(target)
    target['slots'] = sum(item_size(i) for i in ground_items(party)) + size
    party.container_list = containers
    party.items = party.items or '[]'
    return target['id']


def locked_party(party_id: int | None) -> Party | None:
    # Every entry point locks the party first. A second pickup must reload the
    # party inventory after the first transaction has completed.
    if db.session.get_bind().dialect.name == 'sqlite':
        # SQLite ignores FOR UPDATE. Acquire its write lock before re-reading
        # the source, so simultaneous web pickups cannot both use an old copy.
        db.session.execute(
            update(Party)
            .where(Party.id == party_id)
            .values(items=Party.items)
            .execution_options(synchronize_session=False)
        )
    return Party.query.filter_by(id=party_id).with_for_update().populate_existing().first()


def locked_context(character_id: int, user_id: int | None, party_id: int | None) -> tuple[Character, Party]:
    # Both entry points lock in party -> character order.
    party = locked_party(party_id)
    character = Character.query.filter_by(id=character_id).with_for_update().populate_existing().first()
    if not character or character.owner != user_id:
        abort(403, description='You can only manage your own character.')
    if not party or character.party_id != party.id or character.id not in json.loads(party.members or '[]'):
        abort(400, description='Your character must belong to this party.')
    return character, party


def drop_item(
    character_id: int, user_id: int | None, party_id: int | None, item_id: str, place: str | None
) -> tuple[dict[str, Any], Party]:
    place = validate_place(place)
    character, party = locked_context(character_id, user_id, party_id)
    inventory = Inventory(character)
    item = inventory.get_item(item_id)
    if item is None:
        abort(404, description='This item is no longer in your inventory.')
    if 'carrying' in item or item['name'] == FATIGUE_NAME:
        abort(400, description='Fatigue and carrying markers cannot be dropped.')
    target_id = ensure_ground(party, item_size(item))
    inventory.pin_slots(item['location'])
    moved = inventory.transfer_item(item_id, party, target_id, commit=False, ground_action=True)
    entries = party.item_list
    for entry in entries:
        if str(entry['id']) == str(item_id):
            entry.pop('slot', None)
            entry['ground_place'] = place
            entry['dropped_by'] = character.name
    party.item_list = entries
    mark_ground_change(character)
    return moved, party


def drop_container(
    character_id: int, user_id: int | None, party_id: int | None, container_id: int | str, place: str | None
) -> tuple[dict[str, Any], Party]:
    place = validate_place(place)
    character, party = locked_context(character_id, user_id, party_id)
    containers = character.container_list
    root = next((c for c in containers if str(c['id']) == str(container_id)), None)
    if root is None:
        abort(404, description='This container is no longer in your inventory.')
    if root['id'] == 0:
        abort(400, description='The main inventory cannot be dropped.')
    included = {root['id']}
    while True:
        children = {c['id'] for c in containers if str(c.get('carried_by')) in {str(i) for i in included}}
        if children <= included:
            break
        included.update(children)
    if 0 in included:
        abort(400, description='The main inventory cannot be dropped.')
    items = character.item_list
    contents = [i for i in items if i['location'] in included]
    if any(i['name'] == FATIGUE_NAME for i in contents):
        abort(400, description='Clear Fatigue before dropping this container.')
    # Carrying markers in containers left on the character are detached with
    # the bundle. Picking it up places those markers in the new owner's main bag.
    markers = [
        i for i in items if i['location'] not in included and str(i.get('carrying')) in {str(c) for c in included}
    ]
    bundle = dict(containers=[c for c in containers if c['id'] in included], items=contents, markers=markers)
    entry = dict(
        id=uuid.uuid4().hex,
        name=root['name'],
        location=ensure_ground(party, 1),
        tags=[],
        ground_place=place,
        dropped_by=character.name,
        ground_bundle=bundle,
    )
    removed = {str(i['id']) for i in contents + markers}
    character.item_list = [i for i in items if str(i['id']) not in removed]
    character.container_list = [c for c in containers if c['id'] not in included]
    party.item_list = party.item_list + [entry]
    mark_ground_change(character)
    return entry, party


def pickup_container(character: Character, party: Party, item: dict[str, Any]) -> None:
    bundle = item['ground_bundle']
    containers = character.container_list
    items = character.item_list
    source_items = bundle['items'] + bundle['markers']
    existing_ids = {str(i['id']) for i in items}
    if any(str(i['id']) in existing_ids for i in source_items):
        abort(409, description='An item from this container already exists in your inventory.')
    inventory = Inventory(character)
    main = inventory.get_container(0)
    load = sum(item_size(i) for i in bundle['markers'])
    if load and (main is None or inventory.container_slots(main) + load > int(main['slots'])):
        abort(400, description='Not enough free slots to carry this container.')
    next_id = max((c['id'] for c in containers), default=0) + 1
    mapping = {c['id']: next_id + offset for offset, c in enumerate(bundle['containers'])}
    for container in bundle['containers']:
        container['id'] = mapping[container['id']]
        container.pop('items', None)
        if 'carried_by' in container:
            container['carried_by'] = mapping.get(int(container['carried_by']), 0)
    for entry in bundle['items']:
        entry['location'] = mapping[entry['location']]
        if 'carrying' in entry:
            entry['carrying'] = mapping[int(entry['carrying'])]
    inventory.pin_slots(0)
    items = character.item_list
    for entry in bundle['markers']:
        entry['location'] = 0
        entry['carrying'] = mapping[int(entry['carrying'])]
        entry.pop('slot', None)
    character.container_list = containers + bundle['containers']
    character.item_list = items + source_items
    party.item_list = [i for i in party.item_list if str(i['id']) != str(item['id'])]


def pickup_item(
    character_id: int, user_id: int | None, party_id: int | None, item_id: str
) -> tuple[dict[str, Any], Party]:
    character, party = locked_context(character_id, user_id, party_id)
    item = next((i for i in ground_items(party) if str(i['id']) == str(item_id)), None)
    if item is None:
        abort(404, description='This item is no longer on the ground.')
    if item.get('ground_bundle'):
        pickup_container(character, party, item)
        mark_ground_change(character)
        return item, party
    Inventory(character).pin_slots(0)
    moved = Inventory(party).transfer_item(item_id, character, commit=False, ground_action=True)
    entries = character.item_list
    for entry in entries:
        if str(entry['id']) == str(item_id):
            for key in ('ground_place', 'dropped_by', 'slot'):
                entry.pop(key, None)
    character.item_list = entries
    mark_ground_change(character)
    return moved, party


# --- The Warden looks after the ground: edit, use up or remove what lies there (#637). ---


def warden_ground(user_id: int | None, party_id: int | None, item_id: str) -> tuple[Party, dict[str, Any]]:
    party = locked_party(party_id)
    if party is None:
        abort(404)
    if party.owner != user_id:
        abort(403, description='Only the Warden can change what lies on the ground.')
    item = next((i for i in ground_items(party) if str(i['id']) == str(item_id)), None)
    if item is None:
        abort(404, description='This item is no longer on the ground.')
    return party, item


def keep_place_in_list(party: Party, item_id: str, index: int) -> None:
    """Editing appends the item to the list; put it back where it lay, so the ground keeps its order."""
    items = party.item_list
    moved = next((i for i in items if str(i['id']) == str(item_id)), None)
    if moved is None:
        return
    items.remove(moved)
    items.insert(index, moved)
    party.item_list = items


def edit_ground_item(user_id: int | None, party_id: int | None, item_id: str, values: Mapping[str, str]) -> Party:
    """Edit an item on the ground like one in storage; choosing a storage container takes it off the ground."""
    party, item = warden_ground(user_id, party_id, item_id)
    ground_id = item['location']
    index = next(n for n, i in enumerate(party.item_list) if str(i['id']) == str(item_id))
    target = values.get('edit_item_container', str(ground_id))
    try:
        container = next(c for c in party.container_list if c['id'] == int(target))
    except (ValueError, StopIteration):
        abort(400, description='Destination container does not exist.')
    if item.get('ground_bundle'):
        # A dropped container keeps its contents; only its name and place change.
        if container['id'] != ground_id:
            abort(400, description='A dropped container can only be picked up.')
        name = values.get('edit_item_name', '').strip()
        if not 1 <= len(name) <= 200:
            abort(400, description='Give the container a name (1–200 characters).')
        items = party.item_list
        for entry in items:
            if str(entry['id']) == str(item_id):
                entry['name'] = name
                entry['ground_place'] = validate_place(values.get('place'))
        party.item_list = items
        return party
    on_ground = container['id'] == ground_id
    place = validate_place(values.get('place')) if on_ground else None
    edited = Inventory(party).update_item(
        item_id,
        values.get('edit_item_name', ''),
        values.get('edit_item_tags', ''),
        values.get('edit_item_uses'),
        values.get('edit_item_charges'),
        values.get('edit_item_max_charges'),
        container['id'],
        values.get('edit_item_description', ''),
        armor_active=values.get('edit_item_armor_active') == 'on',
        commit=False,
        ground_action=True,
    )
    if edited is None:
        abort(404, description='This item is no longer on the ground.')
    items = party.item_list
    for entry in items:
        if str(entry['id']) == str(item_id):
            entry.pop('is_empty', None)
            if on_ground:
                entry['ground_place'] = place
            else:
                for key in ('ground_place', 'dropped_by', 'slot'):
                    entry.pop(key, None)
    party.item_list = items
    if on_ground:
        keep_place_in_list(party, item_id, index)
    ensure_ground(party, 0)
    return party


def change_ground_amount(user_id: int | None, party_id: int | None, item_id: str, action: str, prop: str) -> Party:
    party, item = warden_ground(user_id, party_id, item_id)
    if prop not in ('uses', 'charges') or action not in ('plus', 'minus') or prop not in item:
        abort(400)
    index = next(n for n, i in enumerate(party.item_list) if str(i['id']) == str(item_id))
    Inventory(party).change_amount(item_id, action, prop, commit=False, ground_action=True)
    keep_place_in_list(party, item_id, index)
    return party


def remove_ground_item(user_id: int | None, party_id: int | None, item_id: str) -> Party:
    """Remove an item, or a dropped container with everything in it, from the ground for good."""
    party, _item = warden_ground(user_id, party_id, item_id)
    party.item_list = [i for i in party.item_list if str(i['id']) != str(item_id)]
    ensure_ground(party, 0)
    return party
