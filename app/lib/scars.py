"""Scars (#553): the player picks the scar the damage gave, and applies its effect when the scar says so.

take_scar adds the scar to the character's Scars text (as picking it always did) and keeps it, pending, in the
character's scar_effects; a condition the scar gives right away (Deprived for Walloped) is set then. The rest waits
for the player: "Then, roll 1d6" may come after a rest much later. apply_scar rolls what it says, makes any save,
changes the stat and keeps each step, which the sheet's Scars card lists and the party's roll history records.

A scar's effect is data in the game system's scars table (system/cairn/content/scars.json):
    table       a sub-table rolled first: {label, die, entries}; with stat: true its entries are the stat it changes
    save        a save rolled first (with the system's save die); a failed save stops, unless save_fails says why
    roll        the dice, [count, faces]
    stat        the stat whose maximum changes ('hp', 'dexterity'...)
    rule        'higher' (take the roll if higher), 'add' (add the roll) or 'set' (take the roll)
    condition   a condition the scar gives as soon as it is taken ('deprived')
"""

from __future__ import annotations

import json
import random
import uuid

from flask_babel import gettext as _, pgettext

from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.character import Character


def scar_table() -> dict[str, dict[str, Any]]:
    """The game system's scars, by name: {'7 HP - Hamstrung': {'description': ..., 'effect': {...}}}."""
    return {scar['name']: scar for scar in system().content.load('scars', {'Scars': []})['Scars']}


def scar_effects(character: Character) -> list[dict[str, Any]]:
    """The character's scars and what each did: [{'id', 'scar', 'text', 'applied': None (pending) or {'steps': [...]}}]."""
    try:
        effects = json.loads(character.scar_effects or '[]')
    except ValueError:
        return []
    return [effect for effect in effects if isinstance(effect, dict) and effect.get('id') and effect.get('scar')]


def save_effects(character: Character, effects: list[dict[str, Any]]) -> None:
    character.scar_effects = json.dumps(effects)


def _roll(count: int, faces: int, rng: Any) -> tuple[list[int], int]:
    values = [rng.randint(1, faces) for _ in range(count)]
    return values, sum(values)


def _dice(count: int, faces: int) -> str:
    return f"{count if count > 1 else ''}d{faces}"


def _stat_name(key: str) -> str:
    rules = system()
    return 'HP' if key == rules.hit_points.key else rules.abbr(key)


def take_scar(character: Character, name: str) -> list[str] | None:
    """The character takes this scar: its text joins the Scars text, its effect waits for the player, and a condition
    it gives right away is set. Returns what was done (sentences in the reader's language), or None for a scar the
    table doesn't have."""
    scar = scar_table().get(name)
    if not scar or not scar.get('effect'):
        return None
    line = f"{_(name)}: {_(scar['description'])}"
    character.scars = f'{(character.scars or "").rstrip()}\n\n{line}' if (character.scars or '').strip() else line
    effects = scar_effects(character)
    # Its text is kept too, so deleting the scar (a mistake) can take it out again.
    effects.append({'id': uuid.uuid4().hex[:12], 'scar': name, 'applied': None, 'text': line})
    save_effects(character, effects)
    done = [_('Added to your scars. Apply its effect when the scar says so.')]
    condition = system().condition(scar['effect'].get('condition') or '')
    if condition is not None and not getattr(character, condition.key, False):
        setattr(character, condition.key, True)
        done.append(_('You are now %(condition)s.', condition=_(condition.label)))
    return done


def delete_scar(character: Character, effect_id: str) -> bool | None:
    """Undo picking a scar (a mistake): it leaves the list, and the text it added leaves the Scars text, unless the
    player has edited that text since. Whatever its effect changed stays. Returns None if there is no such scar,
    else whether its text was removed."""
    effects = scar_effects(character)
    effect = next((e for e in effects if e['id'] == effect_id), None)
    if effect is None:
        return None
    save_effects(character, [e for e in effects if e is not effect])
    scar = scar_table().get(effect['scar']) or {}
    candidates = [effect.get('text')]
    if scar.get('description'):  # Taken before the text was kept: as written then, in this language or English.
        candidates += [f"{_(effect['scar'])}: {_(scar['description'])}", f"{effect['scar']}: {scar['description']}"]
    text = (character.scars or '').replace('\r\n', '\n')
    line = next((c for c in candidates if c and c in text), None)
    if line is None:
        return False
    at = text.rindex(line)  # The latest copy: scars are added at the end.
    before, after = text[:at].rstrip('\n'), text[at + len(line) :].lstrip('\n')
    character.scars = f'{before}\n\n{after}' if before and after else before or after
    return True


def apply_scar(character: Character, effect_id: str, rng: Any = random) -> list[str] | None:
    """Resolve a pending scar: returns its summary (sentences in the reader's language), or None if there is no such
    pending scar. The steps are kept as data, so each reader sees them in their own language."""
    effects = scar_effects(character)
    effect = next((e for e in effects if e['id'] == effect_id and not e.get('applied')), None)
    scar = scar_table().get(effect['scar']) if effect else None
    if effect is None or not scar or not scar.get('effect'):
        return None
    rules = scar['effect']
    steps = []
    stat = rules.get('stat')
    table = rules.get('table')
    if table:
        values, rolled = _roll(1, table['die'], rng)
        entry = table['entries'][rolled - 1]
        if table.get('stat'):
            stat = entry
        steps.append(
            {
                'step': 'table',
                'label': table['label'],
                'entry': entry,
                'is_stat': bool(table.get('stat')),
                'roll': rolled,
                'die': table['die'],
            }
        )
    if rules.get('save'):
        save = rules['save']
        roll = rng.randint(1, system().save_die)
        score = character.get_stat(save) or 0
        passed = system().save_succeeds(roll, score)
        steps.append({'step': 'save', 'stat': save, 'roll': roll, 'score': score, 'passed': passed})
        if not passed:
            steps.append({'step': 'doomed' if rules.get('save_fails') == 'doomed' else 'no_change'})
            return _finish(character, effects, effect, steps)
    count, faces = rules['roll']
    values, total = _roll(count, faces, rng)
    steps.append({'step': 'roll', 'count': count, 'faces': faces, 'values': values})
    maximum = character.get_stat(stat + '_max') or 0
    current = character.get_stat(stat) or 0
    rule = rules['rule']
    if rule == 'higher' and total <= maximum:
        steps.append({'step': 'not_higher', 'stat': stat, 'max': maximum})
        return _finish(character, effects, effect, steps)
    new_max = maximum + total if rule == 'add' else total
    _set_maximum(character, stat, maximum, new_max, current)
    steps.append({'step': rule, 'stat': stat, 'old': maximum, 'roll': total, 'new': new_max})
    return _finish(character, effects, effect, steps)


def describe(step: dict[str, Any]) -> str:
    """One step of a scar's effect, as a sentence in the reader's language."""
    kind = step.get('step')
    stat = _(_stat_name(step['stat'])) if step.get('stat') else ''
    if kind == 'table':
        entry = _(_stat_name(step['entry'])) if step.get('is_stat') else pgettext('scar area', step['entry'])
        return _(
            '%(table)s: %(entry)s (rolled %(roll)s on %(dice)s).',
            table=_(step['label']),
            entry=entry,
            roll=step['roll'],
            dice=_dice(1, step['die']),
        )
    if kind == 'save':
        return _(
            '%(stat)s save: rolled %(roll)s against %(score)s, %(outcome)s.',
            stat=stat,
            roll=step['roll'],
            score=step['score'],
            outcome=_('passed') if step['passed'] else _('failed'),
        )
    if kind == 'doomed':
        return _('By the rules, you die horribly. Nothing else changes.')
    if kind == 'no_change':
        return _('Nothing changes.')
    if kind == 'roll':
        values = step['values']
        shown = ' + '.join(map(str, values)) + (f' = {sum(values)}' if len(values) > 1 else '')
        return _('Rolled %(dice)s: %(values)s.', dice=_dice(step['count'], step['faces']), values=shown)
    if kind == 'not_higher':
        return _('Not higher than your max %(stat)s (%(max)s): nothing changes.', stat=stat, max=step['max'])
    if kind == 'add':
        return _(
            'Max %(stat)s: %(old)s + %(roll)s = %(new)s.',
            stat=stat,
            old=step['old'],
            roll=step['roll'],
            new=step['new'],
        )
    if kind == 'set':
        return _('Max %(stat)s is now %(new)s (was %(old)s).', stat=stat, new=step['new'], old=step['old'])
    if kind == 'higher':
        return _(
            'Higher than your max %(stat)s (%(old)s): max %(stat)s is now %(new)s.',
            stat=stat,
            old=step['old'],
            new=step['new'],
        )
    return ''


def scar_summary(effect: dict[str, Any]) -> list[str]:
    """An applied scar's steps, as sentences in the reader's language."""
    return [describe(step) for step in ((effect.get('applied') or {}).get('steps') or [])]


def _set_maximum(character: Character, stat: str, maximum: int, new_max: int, current: int) -> None:
    """A scar changes a stat's maximum. HP keeps its current value (rest restores it), never above the new maximum;
    an attribute gains what its maximum gained, so the new score is there right away."""
    character.set_stat(stat + '_max', new_max)
    if stat == system().hit_points.key:
        character.set_stat(stat, min(current, new_max))
    else:
        character.set_stat(stat, max(0, min(new_max, current + (new_max - maximum))))


def _finish(
    character: Character, effects: list[dict[str, Any]], effect: dict[str, Any], steps: list[dict[str, Any]]
) -> list[str]:
    effect['applied'] = {'steps': steps}
    save_effects(character, effects)
    return [describe(step) for step in steps]
