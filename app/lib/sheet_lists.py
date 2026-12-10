"""The sheet's lists (kettlewright, #487): spells, talents, class features, as the game system declares them (SheetList).

A character keeps them in sheet_lists, {list key: [entry, ...]}; an entry:
    id          a short id
    name, note  what it is (the player's words: no system text ships with the app)
    uses        uses left, and uses_max its maximum, for a list with uses (refilled by a rest)
    stat        the stat its check rolls against, for a list with checks
    lost        lost until the next rest (a failed check, for a list that loses on failure)
"""

from __future__ import annotations

import uuid

from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.character import Character
    from werkzeug.datastructures import MultiDict

NAME_LIMIT, NOTE_LIMIT, ENTRIES_LIMIT = 100, 1000, 100


def _number(value: Any, lowest: int, highest: int) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if lowest <= number <= highest else None


def add_entry(character: Character, list_key: str, form: MultiDict[str, Any]) -> dict[str, Any] | None:
    """A new entry from the form ({name, note, uses_max, stat}); None if the list or the name isn't valid."""
    rules = system()
    sheet_list = rules.sheet_list(list_key)
    name = ' '.join((form.get('name') or '').split())[:NAME_LIMIT]
    if sheet_list is None or not name:
        return None
    lists = character.lists()
    if len(lists[list_key]) >= ENTRIES_LIMIT:
        return None
    entry = {
        'id': uuid.uuid4().hex[:10],
        'name': name,
        'note': (form.get('note') or '').strip()[:NOTE_LIMIT],
        'lost': False,
    }
    if sheet_list.uses:
        uses = _number(form.get('uses_max'), 0, 99)
        entry['uses_max'] = entry['uses'] = uses if uses is not None else 1
    if sheet_list.check_stats:
        stat = form.get('stat')
        entry['stat'] = stat if stat in sheet_list.check_stats else sheet_list.check_stats[0]
    lists[list_key].append(entry)
    character.save_lists(lists)
    return entry


def find(character: Character, list_key: str, entry_id: str) -> tuple[dict[str, list[Any]], dict[str, Any] | None]:
    lists = character.lists()
    entry = next((e for e in lists.get(list_key, []) if e.get('id') == entry_id), None)
    return lists, entry


def remove_entry(character: Character, list_key: str, entry_id: str) -> bool:
    lists, entry = find(character, list_key, entry_id)
    if entry is None:
        return False
    lists[list_key].remove(entry)
    character.save_lists(lists)
    return True


def change_uses(character: Character, list_key: str, entry_id: str, step: int) -> bool:
    """One use spent (step -1) or back (+1), within 0 and the entry's maximum. False if it has no uses."""
    lists, entry = find(character, list_key, entry_id)
    if entry is None or entry.get('uses_max') is None:
        return False
    entry['uses'] = max(0, min(entry['uses_max'], (entry.get('uses') or 0) + step))
    character.save_lists(lists)
    return True


def set_lost(character: Character, list_key: str, entry_id: str, lost: bool) -> bool:
    lists, entry = find(character, list_key, entry_id)
    if entry is None:
        return False
    entry['lost'] = bool(lost)
    character.save_lists(lists)
    return True


def check(
    character: Character, list_key: str, entry_id: str, chosen_target: str | None = None
) -> tuple[str, int | None, dict[str, Any]] | None:
    """Use an entry with a check (a spell): the roll against its stat, at the list's difficulty or the sheet's. A failure
    loses it until a rest when the list says so. Returns (save, target, entry) for the roll, or None."""
    from app.lib.character_rolls import save_target

    rules = system()
    sheet_list = rules.sheet_list(list_key)
    lists, entry = find(character, list_key, entry_id)
    if sheet_list is None or entry is None or entry.get('lost') or not entry.get('stat'):
        return None
    target = (
        sheet_list.check_target
        if sheet_list.check_target is not None
        else save_target(character, entry['stat'], chosen_target)
    )
    return entry['stat'], target, entry


def after_check(character: Character, list_key: str, entry_id: str, success: bool) -> None:
    """A failed check loses the entry until a rest (SheetList.lose_on_failure); a use is spent either way."""
    sheet_list = system().sheet_list(list_key)
    lists, entry = find(character, list_key, entry_id)
    if entry is None:
        return
    if not success and sheet_list is not None and sheet_list.lose_on_failure:
        entry['lost'] = True
    if entry.get('uses_max') is not None:
        entry['uses'] = max(0, (entry.get('uses') or 0) - 1)
    character.save_lists(lists)


def clean_lists(lists: dict[str, list[dict[Any, Any]]]) -> dict[str, list[dict[Any, Any]]]:
    """An imported character's lists: only the system's lists, and only well-formed entries."""
    clean = {}
    for sheet_list in system().sheet_lists:
        entries = []
        for entry in (lists or {}).get(sheet_list.key, [])[:ENTRIES_LIMIT]:
            if not isinstance(entry, dict) or not isinstance(entry.get('name'), str) or not entry['name'].strip():
                continue
            kept = {
                'id': str(entry.get('id') or uuid.uuid4().hex[:10])[:20],
                'name': entry['name'].strip()[:NAME_LIMIT],
                'note': str(entry.get('note') or '')[:NOTE_LIMIT],
                'lost': entry.get('lost') is True,
            }
            if sheet_list.uses:
                top = _number(entry.get('uses_max'), 0, 99)
                kept['uses_max'] = top if top is not None else 1
                used = _number(entry.get('uses'), 0, kept['uses_max'])
                kept['uses'] = used if used is not None else kept['uses_max']
            if sheet_list.check_stats:
                kept['stat'] = (
                    entry.get('stat') if entry.get('stat') in sheet_list.check_stats else sheet_list.check_stats[0]
                )
            entries.append(kept)
        clean[sheet_list.key] = entries
    return clean
