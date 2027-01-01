"""A character's card: its numbers that change in play, as its pages show them.

The news that a character changed brings its card (app/socket_events.py), and so does the answer to whoever changed it.
A page that shows the character writes the numbers where they go (static/src/js/live_card.js), so it needn't ask for its
characters again. What a page says in words (a condition, a full inventory) is the server's to write: `state` names it,
and a page that is saying something else asks."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from flask import g, has_app_context
from flask_babel import ngettext
from sqlalchemy import inspect
from sqlalchemy.orm import object_session

from app.lib import revisions
from app.models import Character
from kettlewright import system
from kettlewright.web import stat_text

if TYPE_CHECKING:
    from werkzeug.wrappers import Response

    from app.models import Companion

Card = dict[str, Any]

# What only the sheet shows, each in a section of its own.
SECTIONS = {'traits', 'description', 'notes', 'bonds', 'omens', 'scars', 'scar_effects', 'sheet_lists'}
MOST_FREE = 20  # A page has the words for up to this many free slots.


def columns() -> set[str]:
    """The columns of a character that its card is made of."""
    rules = system()
    stats = {stat.key for stat in rules.stats} | {stat.key + '_max' for stat in rules.stats if stat.has_max}
    return stats | {*rules.condition_keys, 'system_stats', 'gold', 'items', 'containers', 'armor'}


def says_all(character: Character) -> bool:
    """Whether what is being saved of this character shows in its card, or only on its sheet."""
    others = set(inspect(character).mapper.attrs.keys()) - columns() - SECTIONS
    return inspect(character).unmodified >= others


def state(character: Character, available: int | None = None) -> str:
    """What the pages say of the character in words, by name. available: its HP that counts, if known."""
    if available is None:
        available = character.hpValue()[0]
    words = list(character.active_conditions())
    if system().inventory.full_means_zero_hp and character.overburdened():
        words.append('full-inventory')
    if available != (character.hp or 0):
        words.append('no-hp')
    return ' '.join(words)


def free_slots() -> list[str]:
    """What a party's page says of 0, 1, 2... free slots."""
    return [ngettext('%(num)s slot free', '%(num)s slots free', free) for free in range(MOST_FREE + 1)]


def weapons(character: Character) -> list[dict[str, str]]:
    """A character's quick damage rolls on the whiteboard (#532): each item it carries in its main inventory that has
    a damage die, as [{'name': 'Sword', 'dice': 'd8'}]. Under a condition that weakens attacks (Panicked in Cairn)
    each rolls the system's weak die instead (a d4), as on its sheet."""
    rules = system()
    weak = rules.attack_die(rules.active_conditions(character))
    found = []
    for item in character.item_list:
        dice = next(
            (tag.replace(' ', '') for tag in item.get('tags') or [] if re.fullmatch(r'd\d+(?: \+ d\d+)?', str(tag))),
            None,
        )
        if item.get('location') == 0 and dice:
            found.append({'name': str(item.get('name') or ''), 'dice': f'd{weak}' if weak else dice})
    return found[:6]


def token_numbers(actor: Character | Companion) -> dict[str, Any]:
    """The numbers under a token on the whiteboard; a character's HP is the HP that counts."""
    stats = {key: values for key, values in actor.stat_values().items() if values[0] is not None}
    if 'hp' in stats and isinstance(actor, Character):
        stats['hp'] = actor.hpValue()
    return {'stats': stats, 'armor': actor.armorValue()}


def roller_numbers(character: Character) -> dict[str, Any]:
    """The numbers of a character in the whiteboard's dice roller (#375)."""
    return {
        'hp': [character.hp or 0, character.hp_max or 0],
        'weapons': weapons(character),
        'attributes': {
            key: [character.get_stat(key) or 0, character.get_stat(key + '_max') or 0]
            for key in system().attribute_keys
        },
    }


def card(character: Character) -> Card:
    """The card of a character that is being saved."""
    session = object_session(character)
    assert session is not None
    # What another worker saved since this request read the character is in the card too.
    session.refresh(character, [name for name in columns() if character.has_column(name)])
    rules = system()
    available = character.hpValue()[0] or 0
    stats = {}
    for stat in rules.stats:
        value, most = character.get_stat(stat.key) or 0, character.get_stat(stat.key + '_max') or 0
        shown = stat_text(character, stat.key, available if stat.key == 'hp' else None)
        stats[stat.key] = [value, most if stat.has_max else None, shown]
    return {
        'id': character.id,
        # While this save has the database to itself, so of two workers' cards the later save's has the later time.
        'at': [revisions.START, time.monotonic_ns() // 1000],
        'state': state(character, available),
        'stats': stats,
        'hp': available,
        'armor': rules.armor_label(character.armorValue()),
        'gold': character.gold or 0,
        'free': character.freeMainSlots(),
        # In the whiteboard's own words (blueprints/party/board.py).
        'board': {'stats': token_numbers(character), 'rollActors': roller_numbers(character)},
    }


def keep(cards: Mapping[int, Card | None]) -> None:
    """The cards of a save, for the answer to whoever made it. None: a change that a card doesn't say."""
    if cards and has_app_context():
        kept = g.setdefault('character_cards', {})
        for character_id, card in cards.items():
            kept[character_id] = card if kept.get(character_id, card) else None


def headers() -> dict[str, str]:
    """What the answer to a change tells its page: the card of each character that it changed. One, or two when one
    gives the other something; a header has no room for many, nor for what only the whiteboard shows."""
    changed = g.get('character_cards', {}).values()
    if not 0 < len(changed) <= 2 or None in changed:
        return {}
    cards = [{key: value for key, value in each.items() if key != 'board'} for each in changed]
    return {'HX-Trigger': json.dumps({'character-cards': cards})}


def answer_with_cards(response: Response) -> Response:
    """after_request: where an answer tells the sheet to ask for its stats, the cards themselves."""
    if response.headers.get('HX-Trigger') == 'refresh-stats':
        response.headers.update(headers())
    return response
