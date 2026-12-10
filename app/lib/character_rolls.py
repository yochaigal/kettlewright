"""Server-side dice and ownership rules shared by the sheet and Discord."""

from __future__ import annotations

from kettlewright import system
import json
import re
import secrets

from app.models import Party, PartyRoll, db
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.character import Character
    from app.models.companion import Companion


def parse_dice(expression: str | int | None) -> list[int]:
    if not isinstance(expression, str) or len(expression) > 30:
        raise ValueError('Use dice such as d20, 2d6 or d6+d8 (at most two dice).')
    dice = []
    for term in expression.lower().replace(' ', '').split('+'):
        match = re.fullmatch(r'([12]?)d(4|6|8|10|12|20|100)', term)
        if not match:
            raise ValueError('Use dice such as d20, 2d6 or d6+d8 (at most two dice).')
        dice.extend([int(match[2])] * int(match[1] or 1))
    if not 1 <= len(dice) <= 2:
        raise ValueError('Roll at most two dice at a time.')
    return dice


def character_party(character: Character) -> Party | None:
    party = db.session.get(Party, character.party_id) if character.party_id else None
    if party and character.id in json.loads(party.members or '[]'):
        return party
    return None


# The attributes that can be rolled as a save, and their labels: {'strength': 'STR', ...} (kettlewright).
SAVES = {stat.key: stat.abbr for stat in system().attributes if stat.save}


def save_outcome(roll: int, score: int, target: int | None = None, stat: str | None = None) -> bool:
    """Saves: roll a d20; Cairn's saves fail when the die is higher than the attribute's current value. A system
    with a difficulty (a DR or DC) succeeds when the die plus the stat's modifier (the stat itself when it is a
    modifier) reaches it (kettlewright)."""
    rules = system()
    if target is not None:
        return rules.test_succeeds(roll, rules.stat_modifier(stat, score), target)
    return rules.test_succeeds(roll, score, target)


def describe_save(result: str, save: str, score: int, roll: int, target: int | None = None) -> str:
    """'7 (d20)' becomes '7 (d20) · STR 12 · Success'; with a difficulty '14 (d20) · STR +2 · DR 12 · Success', or
    '14 (d20) · STR 15 (+2) · DR 12 · Success' when the score has a modifier."""
    from flask_babel import gettext

    rules = system()
    outcome = gettext('Success') if save_outcome(roll, score, target, save) else gettext('Failure')
    if target is None:
        return f'{result} · {rules.abbr(save)} {score} · {outcome}'
    modifier = rules.stat_modifier(save, score)
    stat = f'{score:+d}' if not rules.score_modifiers else f'{score} ({modifier:+d})'
    return f"{result} · {rules.abbr(save)} {stat} · {gettext(rules.difficulty_name)} {target} · {outcome}"


def roll_label(value: str | None) -> str | None:
    """What was rolled for, e.g. an item's name, kept short and on one line for the roll history."""
    if not isinstance(value, str):
        return None
    return ' '.join(value.split())[:60] or None


def save_target(character: Character, save: str, chosen: str | None = None) -> int | None:
    """What this character's save must reach (kettlewright): None in a system whose target is the stat; else the
    chosen difficulty if the system offers it (or its default), harder when the character is overloaded."""
    rules = system()
    if rules.save_target is None:
        return None
    try:
        difficulty = int(chosen) if chosen not in (None, '') else None
    except (TypeError, ValueError):
        difficulty = None
    if difficulty not in rules.save_targets:
        difficulty = None
    return rules.test_target(save, character.overloaded(), difficulty)


def roll_attack(character: Character, item_id: str, party: Party | None) -> dict[str, Any]:
    """An attack with an item (kettlewright: the system's Attack): its die plus the stat's modifier the weapon's tags
    pick, into the party's roll history, '15 (d20) + 2 = 17 · STR · Attack: Sword'."""
    from flask_babel import gettext

    rules = system()
    if rules.attack is None:
        raise ValueError('This game system has no attack rolls.')
    item = next((it for it in json.loads(character.items or '[]') if str(it.get('id')) == str(item_id)), None)
    if item is None:
        raise ValueError('Unknown item.')
    values = {stat.key: character.get_stat(stat.key) for stat in rules.stats}
    stat = rules.attack_stat(item, values)
    assert stat is not None  # Only None for a system without attacks, checked above.
    bonus = rules.attack_bonus(item, values)
    roll = secrets.randbelow(rules.attack.die) + 1
    name = roll_label(item.get('name')) or gettext('Attack')
    result = f"{roll} (d{rules.attack.die}) {'+' if bonus >= 0 else '−'} {abs(bonus)} = {roll + bonus} · {rules.abbr(stat)} · {gettext('Attack')}: {name}"
    if party:
        db.session.add(PartyRoll(party_id=party.id, character_name=character.name, result=result))
    return {
        'result': result,
        'values': [roll],
        'sides': [rules.attack.die],
        'attack': {'stat': stat, 'label': rules.abbr(stat), 'bonus': bonus, 'total': roll + bonus, 'item': name},
    }


def roll_character(
    user_id: int,
    character: Character | None,
    expression: str | int | None,
    expected_party: int | None = None,
    save: str | None = None,
    label: str | None = None,
    target: str | None = None,
    attack: str | None = None,
) -> tuple[dict[str, Any], Party | None]:
    if character is None or character.owner != user_id:
        raise PermissionError('You can only roll for your own characters.')
    party = character_party(character)
    if expected_party is not None and (not party or party.id != expected_party):
        raise PermissionError('This character is no longer in the channel’s party. Use /kw select again.')
    rules = system()
    if attack is not None:  # An attack roll with an item (kettlewright).
        return roll_attack(character, attack, party), party
    if save is not None:
        # A save is a single die (a d20 in Cairn) against the attribute's current value (#398).
        if save not in rules.save_keys or character.get_stat(save) is None:
            names = ', '.join(rules.abbr(key) for key in rules.save_keys)  # The system's (kettlewright).
            raise ValueError(f'Choose one of {names} to roll a save.')
        expression = f'd{rules.save_die}'
    save_with = (save, character.get_stat(save), save_target(character, save, target)) if save else None
    return roll_for_party(character.name, expression, party, save=save_with, label=label), party


def roll_companion(
    companion: Companion | None, expression: str | None, expected_party: int | None = None
) -> tuple[dict[str, Any], Party | None]:
    from app.lib.companions import can_roll, companion_party

    if companion is not None and companion.kind == 'monster':
        raise PermissionError('Use the monster sheet roller to choose roll visibility.')
    if companion is None or not can_roll(companion):
        raise PermissionError('You cannot roll for this companion.')
    party = companion_party(companion)
    if expected_party is not None and (not party or party.id != expected_party):
        raise PermissionError('This companion is no longer in this party. Reload the sheet.')
    return roll_for_party(companion.name, expression, party), party


def roll_for_party(
    name: str,
    expression: str | int | None,
    party: Party | None,
    save: tuple[str, int, int | None] | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    dice = parse_dice(expression)
    values = [secrets.randbelow(sides) + 1 for sides in dice]
    result = f'{", ".join(map(str, values))} ({"+".join(f"d{sides}" for sides in dice)})'
    outcome = None
    label = roll_label(label)
    if label and save is None:
        result = f'{result} · {label}'  # e.g. '7 (d8) · Sword': the history says what was rolled for.
    if save is not None:
        rules = system()
        stat, score, target = (*save, None)[:3]
        result = describe_save(result, stat, score, values[0], target)
        # For the sheet's notification: which save, against what, and whether it passed.
        outcome = {
            'stat': stat,
            'label': rules.abbr(stat),
            'score': score,
            'success': save_outcome(values[0], score, target, stat),
        }
        if target is not None:  # A test against a difficulty (a DR), with what the stat adds.
            outcome['target'] = target
            outcome['bonus'] = rules.stat_modifier(stat, score)
        if label:  # What the save was for: a spell of the sheet's lists (kettlewright).
            result = f'{result} · {label}'
    if party:
        db.session.add(PartyRoll(party_id=party.id, character_name=name, result=result))
    rolled: dict[str, Any] = {'result': result, 'values': values, 'sides': dice}
    if outcome:
        rolled['save'] = outcome
    return rolled


def publish_roll(party: Party | None, name: str, result: str, private_user_id: int | None = None) -> None:
    if party is None:
        return
    from flask import current_app
    from app import socketio
    from app.socket_events import party_recipient_ids, notify_roll_history_changed

    try:
        if private_user_id is not None:
            # A private roll must not even announce a history change to players.
            socketio.emit('roll_history_changed', {'party_id': party.id}, room=f'user_{private_user_id}')
            return
        for user_id in party_recipient_ids(party):
            socketio.emit('dice_rolled', f'{name} rolled a {result}', room=f'user_{user_id}')
        notify_roll_history_changed(party)
    except Exception:
        current_app.logger.exception('Unable to publish committed roll')
