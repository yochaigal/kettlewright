"""Cairn 2e Supply and Make Camp inventory changes (no implicit commits)."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING
import json

from kettlewright import NO_RECOVERY, system
import secrets
import uuid
from app.lib.translations import N_

if TYPE_CHECKING:
    from app.models.character import Character
    from app.models.companion import Companion
    from app.models.party import Party

DICE = (4, 6, 8, 10, 12)


def supply(party: Party, participants: list[Any], bonus: int = 0) -> tuple[int, int]:
    if not participants or not 0 <= bonus <= 4:
        raise ValueError(N_('Select at least one participant.'))
    sides = DICE[min(len(participants) - 1 + bonus, len(DICE) - 1)]
    amount = secrets.randbelow(sides) + 1
    items = party.item_list
    if not any(c['id'] == 0 for c in party.container_list):
        raise ValueError(N_('Party storage needs a Main container.'))
    for _ in range(amount):
        items.append(dict(id=uuid.uuid4().hex, name='Rations', tags=['uses'], uses=3, location=0))
    party.item_list = items
    return sides, amount


def consume_ration(items: list[dict[str, Any]]) -> bool:
    for item in items:
        # Names remain canonical in the normal inventory. Accept translated legacy imports too.
        from flask_babel import _

        if item.get('name') not in ('Rations', _('Rations')):
            continue
        uses = item.get('uses', 0)
        try:
            uses = int(uses)
        except (ValueError, TypeError):
            continue
        if uses > 0:
            item['uses'] = uses - 1
            if item['uses'] == 0:
                items.remove(item)
            return True
    return False


def make_camp(
    party: Party,
    participants: list[Character],
    mounts: tuple[Any, ...] | list[Companion] = (),
    resolve_deprivation: bool = False,
) -> dict[str, Any]:
    """Feed everyone, then rest. Returns who ate from where, and who shed or kept Fatigue."""
    if not participants:
        raise ValueError(N_('Select at least one participant.'))
    storage = party.item_list
    inventories = []
    report: dict[str, Any] = dict(
        rested=[c.name for c in participants],
        mounts=[m.name for m in mounts],
        from_packs=0,
        from_storage=0,
        fatigue_removed=[],
        still_deprived=[],
    )
    for member in [*participants, *mounts]:
        items = member.item_list
        if consume_ration(items):
            report['from_packs'] += 1
        elif consume_ration(storage):
            report['from_storage'] += 1
        else:
            raise ValueError(N_('Not enough Rations. Add provisions before making camp.'))
        inventories.append((member, items))
    # Apply only after everyone can eat. Existing deprivation can have other causes.
    for member, items in inventories:
        # Eating ends what keeps a member from recovering (Deprived in Cairn), when the Warden says so (kettlewright).
        rules = system()
        if resolve_deprivation:
            for key in rules.conditions_with(NO_RECOVERY):
                if hasattr(member, key):
                    setattr(member, key, False)
        if not rules.can_recover(rules.active_conditions(member)):
            report['still_deprived'].append(member.name)
        else:
            rested = [item for item in items if item.get('name') != system().fatigue]  # Fatigue (kettlewright).
            if len(rested) != len(items) and member in participants:
                report['fatigue_removed'].append(member.name)
            items = rested
        member.item_list = items
    party.item_list = storage
    return report


# Chance in six of getting lost, by path difficulty (Cairn 2e, Travel).
LOST_ON = {'road': 0, 'trail': 2, 'wilderness': 3}


def travel(path: str) -> tuple[int | None, bool]:
    """Roll to stay on course. Roads cannot be lost, so nothing is rolled."""
    if path not in LOST_ON:
        raise ValueError(N_('Choose a path.'))
    if not LOST_ON[path]:
        return None, False
    roll = secrets.randbelow(6) + 1
    return roll, roll <= LOST_ON[path]


def table_event(filename: str, key: str) -> tuple[int, str]:
    """Roll d6 on an events table, in the viewer's language (same tables as the Tools page)."""
    from app.lib.translations import translate_events_data

    table = json.loads((system().content.subfolder('generators') / filename).read_text())
    roll = secrets.randbelow(len(table[key]))
    event = translate_events_data({key: [table[key][roll]]})[key][0]
    return roll + 1, event['description']


def wilderness_event() -> tuple[int, str]:
    return table_event('wilderness-events.json', 'Wilderness Events')


def dungeon_event() -> tuple[int, str]:
    return table_event('dungeon-events.json', 'Dungeon Events')


def rest(participants: list[Character]) -> dict[str, list[Any]]:
    """Dungeon rest: one turn restores all HP. Deprived characters recover nothing (Cairn 2e).
    Fatigue stays; only Make Camp removes it."""
    if not participants:
        raise ValueError(N_('Select at least one participant.'))
    report: dict[str, list[Any]] = dict(restored=[], already_full=[], deprived=[])
    for character in participants:
        # Whether rest restores HP is the game system's rule (kettlewright): not while Deprived in Cairn.
        if not system().can_recover(system().active_conditions(character)):
            report['deprived'].append(character.name)
        elif character.hp_max is not None and (character.hp or 0) < character.hp_max:
            before = character.hp or 0
            character.take_rest()  # The game system's rest (kettlewright): all HP in Cairn.
            report['restored'].append((character.name, before, character.hp))
        else:
            report['already_full'].append(character.name)
    return report
