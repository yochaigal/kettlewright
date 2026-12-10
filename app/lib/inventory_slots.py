"""Stable, backwards-compatible slot positions inside the existing item JSON."""

from __future__ import annotations

from copy import deepcopy

from kettlewright import system
from typing import Any

# The game system's inventory rules (kettlewright): how many slots an item takes, and when coins take one (#507).
PETTY_GOLD_LIMIT = system().inventory.gold_slot_from


def coins_take_a_slot(gold: int | None) -> bool:
    return system().inventory.coins_take_a_slot(gold)


def item_size(item: dict[str, Any]) -> int:
    return system().inventory.item_size(item)


def arrange_slots(items: list[dict[str, Any]], capacity: int, first_id: str | None = None) -> dict[str, Any]:
    """Reserve saved positions, then fill gaps. Keep overloaded items visible."""
    items = [deepcopy(item) for item in items if not item.get('is_empty')]
    capacity = max(0, int(capacity))
    limit = max(capacity, sum(item_size(item) for item in items))
    occupied = {}
    positions = {}
    pending = []
    ordered = sorted(items, key=lambda item: str(item['id']) != str(first_id)) if first_id is not None else items
    for item in ordered:
        size = item_size(item)
        if not size:
            continue
        slot = item.get('slot')
        if (
            type(slot) is int
            and 0 <= slot <= limit - size
            and (size == 1 or slot % 2 == 0)
            and all(index not in occupied for index in range(slot, slot + size))
        ):
            positions[str(item['id'])] = slot
            occupied.update({index: item for index in range(slot, slot + size)})
        else:
            pending.append(item)
    for item in pending:
        size = item_size(item)
        slot = 0
        while (size == 2 and slot % 2) or any(index in occupied for index in range(slot, slot + size)):
            slot += 1
        positions[str(item['id'])] = slot
        occupied.update({index: item for index in range(slot, slot + size)})
    rows = []
    slot = 0
    while slot < max(capacity, max(occupied, default=-1) + 1):
        here = occupied.get(slot)
        span = item_size(here) if here else 1
        rows.append(dict(slot=slot, span=span, item=here, overflow=slot + span > capacity))
        slot += span
    return dict(
        rows=rows,
        petty=[item for item in items if not item_size(item)],
        positions=positions,
        used=sum(item_size(item) for item in items),
        capacity=capacity,
        overflow=any(row['overflow'] for row in rows),
    )
