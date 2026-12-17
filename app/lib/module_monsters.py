"""Module monsters (#567): the monsters a module holds, to add to a party as it meets them. Like its items.

Monsters live in Module.monsters (name -> monster, in the stats of a party's monster: its hit points, Armor and
attributes, attack and notes; `source` is the article it was found in, if any). Modules bring them as Markdown
(type: Monsters): each monster a ### heading with the game system's stat line below it, then its notes:

    ### Blood Olm
    8 HP, 14 STR, 11 DEX, 4 WIL, claws (d8+d8)
    - Blind, carnivorous humanoids that hunt by heat signature.

A module's articles may hold stat blocks too (the CAS adventures do): importing a module finds them there as well, and
adds each one the module doesn't already have. The Warden adds copies to a party from its Add monsters, where each
module's monsters are listed beside the bestiary; the module keeps its monster.
"""

from __future__ import annotations

import re

from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.campaign import Campaign
    from app.models.campaign import Module

MAX_MONSTERS = 200

HEADING = re.compile(r'^(#{1,6})\s+(\S.*?)\s*#*\s*$')
EMPHASIS = re.compile(r'^[*_\s]+|[*_\s]+$')
PICTURE = re.compile(r'^\s*!\[[^\]]*\]\([^)]*\)\s*$')
INLINE = re.compile(r'^\s*[-*+]\s+\*\*([^*]+?)\*\*\s*(\(x?\d+\))?\s*:?\s*(.+)$')
NEAR = 3  # A stat line is among the first lines under its heading (a picture or a sentence may come first).
MAX_NOTES = 4000  # Notes beyond this are cut at a line: the article keeps the rest.

# What "New monster" starts from: a complete, valid example to change.
MONSTER_TEMPLATE = """### Bog Hag
7 HP, 1 Armor, 10 STR, 12 DEX, 15 WIL, filthy claws (d6)
- Lures travelers into the marsh with a child's voice.
- **Critical Damage**: The target is dragged under the black water.
"""


class MonsterError(ValueError):
    pass


# ----- Reading monsters: a Monsters file, or the stat blocks in articles -----


def _stat_line(line: str) -> str | None:
    """The line as a stat line (without **bold** or _italics_ around it), or None. A stat line starts with its hit
    points ("6 HP, 12 STR, …"), so a sentence that mentions some ("it costs 6 HP to cross") isn't one."""
    text = EMPHASIS.sub('', line)
    return text if re.match(r'\d+\s+' + re.escape(system().hit_points.abbr) + r'\b', text, re.I) else None


def _plain(name: str) -> str:
    """A heading as a name: links and emphasis become their text."""
    name = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]*)\]\]', r'\1', name)
    name = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', name)
    return re.sub(r'[*_`]', '', name).strip()


def stat_blocks(title: str, body: str) -> list[tuple[str, str, str]]:
    """[(name, stat line, notes)] for the monsters in one article, in order. An article whose stat line comes before
    any heading (an NPC's own article) is that monster, named after the article."""
    lines = (body or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    # The article's title heads its first lines; real headings take over after it.
    headings = [(-1, 0, title)] + [
        (i, len(match[1]), match[2]) for i, line in enumerate(lines) for match in [HEADING.match(line)] if match
    ]
    found = []
    for n, (start, level, name) in enumerate(headings):
        following = headings[n + 1 :]
        stop = following[0][0] if following else len(lines)
        near = [i for i in range(start + 1, stop) if lines[i].strip()][:NEAR]
        block = next(((i, text) for i in near for text in [_stat_line(lines[i])] if text), None)
        if block is None:
            continue
        # The notes run to the next heading as deep or deeper in the outline (the title's: the next heading at all).
        end = next((i for i, depth, _ in following if level and depth <= level), stop if not level else len(lines))
        # A picture on its own line belongs to the article (a map, a portrait), not to a copy for the party.
        notes = '\n'.join(line for line in lines[block[0] + 1 : end] if not PICTURE.match(line)).strip()
        if len(notes) > MAX_NOTES:
            notes = (
                notes[: notes.rfind('\n', 0, MAX_NOTES)].rstrip() if '\n' in notes[:MAX_NOTES] else notes[:MAX_NOTES]
            )
        found.append((_plain(name), block[1], notes))
    # A stat block in a list: "- **Bandit Leader:** 6 HP, 2 Armor, 13 STR, …" (or "**Bandits** (x2): …").
    for line in lines:
        match = INLINE.match(line)
        stats = _stat_line(match[3]) if match else None
        if match and stats:
            found.append((_plain(match[1].rstrip(': ')), stats, ''))
    return found


def _monster(name: str, stats: str, notes: str) -> dict[str, Any]:
    """A monster from its name, stat line and notes. Raises ValueError (parse_monster) if they aren't one."""
    from app.lib.monsters import parse_monster

    monster = parse_monster(f'# {name}\n{stats}\n{notes}')
    # "sharpened piton (d6). A lanky, haughty Scrivener." The attack ends at its sentence; the rest is a note.
    attack, _, more = monster['attack'].partition('. ')
    monster['attack'] = attack.strip().rstrip('.')
    if more.strip():
        monster['notes'] = '\n\n'.join(part for part in (more.strip(), monster['notes']) if part)
    return monster


def article_monsters(articles: Any) -> dict[str, dict[str, Any]]:
    """{name: monster} from the stat blocks in (title, body) articles, in order; one per name."""
    monsters = {}
    for title, body in articles:
        for name, stats, notes in stat_blocks(title, body):
            if not name or name in monsters:
                continue
            try:
                monsters[name] = dict(_monster(name, stats, notes), source=title)
            except ValueError:
                continue  # Not a stat block after all.
    return monsters


def monsters_from_markdown(body: str, where: str = 'Monsters') -> dict[str, dict[str, Any]]:
    """Monsters from a Monsters file's body (after any front matter): {name: monster}, in order. Raises MonsterError."""
    lines = (body or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    starts = [i for i, line in enumerate(lines) if re.match(r'^###\s+(?!#)\S', line)]
    if any(line.strip() for line in lines[: starts[0] if starts else len(lines)]):
        raise MonsterError(f'{where}: each monster starts with a ### heading with its name.')
    found = {}
    for n, start in enumerate(starts):
        name = _plain(re.sub(r'^###\s+', '', lines[start]))
        block = [line for line in lines[start + 1 : starts[n + 1] if n + 1 < len(starts) else len(lines)]]
        stat = next((i for i, line in enumerate(block) if line.strip()), None)
        stats = _stat_line(block[stat]) if stat is not None else None
        if not name or stat is None or stats is None:
            example = monster_line(
                {'hp': 8, 'armor': 0, 'attack': 'claws (d6)', **{stat.key: 10 for stat in system().attributes}}
            )
            raise MonsterError(f'{where}: "{name or "?"}" needs a stat line below its heading, such as {example}.')
        if name in found:
            raise MonsterError(f'{where}: monster "{name}" is defined twice.')
        try:
            found[name] = _monster(name, stats, '\n'.join(block[stat + 1 :]).strip())
        except ValueError as problem:
            raise MonsterError(f'{where}: {name}: {problem}') from problem
    return found


def parse_monster_text(text: str) -> tuple[str, dict[str, Any]]:
    """One monster written in the editor: (name, monster). Raises MonsterError."""
    found = monsters_from_markdown(text)
    if len(found) != 1:
        raise MonsterError('Write one monster: a ### heading with its stat line below it.')
    return next(iter(found.items()))


# ----- Writing monsters: the editor and export -----


def monster_line(monster: dict[str, Any]) -> str:
    """Its stat line, in the game system's labels: "8 HP, 14 STR, 11 DEX, 4 WIL, claws (d8+d8)"."""
    rules = system()
    parts = [f"{monster.get(rules.hit_points.key, 0)} {rules.hit_points.abbr}"]
    if monster.get('armor'):
        parts.append(f"{monster['armor']} Armor")
    parts += [f"{monster.get(stat.key)} {stat.abbr}" for stat in rules.attributes if monster.get(stat.key) is not None]
    if monster.get('attack'):
        parts.append(monster['attack'])
    return ', '.join(parts)


def monster_markdown(name: str, monster: dict[str, Any]) -> str:
    """A monster as the editor and export write it: ### name, stat line, notes."""
    notes = (monster.get('notes') or '').strip()
    return f'### {name}\n{monster_line(monster)}\n' + (f'{notes}\n' if notes else '')


def monster_template() -> str:
    return MONSTER_TEMPLATE


def monsters_file(title: str, monsters: dict[str, dict[str, Any]]) -> str:
    """A Monsters file (type: Monsters) with every monster, for export."""
    body = '\n'.join(monster_markdown(name, monster) for name, monster in monsters.items())
    return f'---\nlayout: default\ntitle: "{title}"\ntype: Monsters\n---\n{body}'


# ----- A module's monsters -----


def add_monsters(module: Module, monsters: dict[str, dict[str, Any]], replace: bool = True) -> None:
    """Add a module's monsters by name (replacing those of the same name, unless replace=False). The caller commits."""
    merged = dict(module.monsters or {})
    for name, monster in monsters.items():
        if replace or name not in merged:
            merged[name] = monster
    if len(merged) > MAX_MONSTERS:
        raise MonsterError(f'An adventure can have at most {MAX_MONSTERS} monsters.')
    module.monsters = merged or None


def remove_monster(module: Module, name: str) -> None:
    remaining = {key: value for key, value in (module.monsters or {}).items() if key != name}
    module.monsters = remaining or None


def monster_anchor(name: str) -> str:
    from slugify import slugify

    return 'monster-' + (slugify(name) or 'unnamed')


def sorted_monsters(module: Module) -> list[tuple[str, dict[Any, Any]]]:
    return sorted((module.monsters or {}).items(), key=lambda pair: pair[0].casefold())


def module_monsters(module: Module) -> dict[str, dict[str, Any]]:
    """The module's monsters for a party's Add monsters: {key: template}, by name, with their art."""
    from slugify import slugify
    from app.lib.monsters import monster_portrait, MONSTER_ARTS

    monsters = {}
    for name, monster in sorted_monsters(module):
        key = f'module-{module.id}-{slugify(name)[:60] or "monster"}'
        if key in monsters:
            continue
        monsters[key] = dict(
            monster,
            name=name,
            art={art: monster_portrait(name, art) for art in MONSTER_ARTS},
            origin={'module': module.title, 'module_id': module.id},
        )
        monsters[key].pop('source', None)
    return monsters


def campaign_monsters(campaign: Campaign | None, art: str = 'kettlewright') -> list[tuple[Module, dict[Any, Any]]]:
    """[(module, {key: template})] for the campaign's modules that have monsters, in the reader's language, with the
    party's art. What a party's Add monsters lists beside the bestiary."""
    from flask_babel import gettext

    if campaign is None:
        return []
    rules = system()
    labels = {
        rules.hit_points.key: gettext(rules.hit_points.abbr),
        'armor': gettext('Armor'),
        **{stat.key: gettext(stat.abbr) for stat in rules.attributes},
    }
    groups = []
    for module in sorted(campaign.modules, key=lambda module: (module.title.casefold(), module.id)):
        monsters = module_monsters(module)
        for template in monsters.values():
            template.update(labels=labels, image_url=template['art'].get(art, template['art']['kettlewright']))
        if monsters:
            groups.append((module, monsters))
    return groups
