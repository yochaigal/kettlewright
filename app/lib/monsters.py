"""Cairn stat blocks and party-owned monster instances."""

from __future__ import annotations

from kettlewright import system
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, TYPE_CHECKING, cast

from sqlalchemy.engine import CursorResult

from app.models import Companion, Character, db

if TYPE_CHECKING:
    from app.models.party import Party
    from kettlewright.core import Stat


# The art a party's new monsters get: Kettlewright's tokens, or Oozejar's Illustrated Bestiary
# (from the Cairn collection for Atlas VTT, CC BY-SA 4.0), which has one token for each bestiary monster.
MONSTER_ARTS = ('kettlewright', 'oozejar')
MAX_MONSTER_BATCH = 100


def catalog_path() -> Path:
    """The system's bestiary (kettlewright)."""
    return system().content.path('monsters')


def _monster_body(markdown: str) -> str:
    body = markdown.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n').strip()
    # A leading separator before a monster is not YAML front matter.
    front_matter = re.match(r'\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)', body, re.S)
    if front_matter:
        first = next(
            (
                line.strip()
                for line in front_matter[1].splitlines()
                if line.strip() and not line.lstrip().startswith('#')
            ),
            '',
        )
        if re.match(r'[\w-]+[ \t]*:', first):
            return body[front_matter.end() :].strip()
    return body


def parse_monsters(markdown: str) -> list[dict[str, Any]]:
    """Validate the entire import before any instances are created."""
    if not isinstance(markdown, str) or len(markdown.encode('utf-8')) > 65536:
        raise ValueError('Choose a Markdown monster file smaller than 64 KB.')
    blocks: list[str] = []
    lines: list[str] = []
    fence = None
    for line in _monster_body(markdown).splitlines():
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not line[marker.end() :].strip():
                fence = None
        if fence is None and re.fullmatch(r'[ \t]*---[ \t]*', line):
            if '\n'.join(lines).strip():
                blocks.append('\n'.join(lines))
            lines = []
        else:
            lines.append(line)
    if '\n'.join(lines).strip():
        blocks.append('\n'.join(lines))
    if not blocks:
        raise ValueError('Include a Markdown heading with the monster name.')
    if len(blocks) > MAX_MONSTER_BATCH:
        raise ValueError('Add at most 100 monster instances at a time.')
    templates = []
    for index, block in enumerate(blocks, 1):
        try:
            templates.append(parse_monster(block))
        except ValueError as problem:
            raise ValueError(f'Monster {index}: {problem}') from problem
    return templates


def monster_default(stat: Stat) -> int:
    """An attribute a monster's stat line leaves out: 10 (Cairn's average), or 0 when 10 is out of its bounds."""
    return 10 if stat.minimum <= 10 <= stat.maximum else max(stat.minimum, 0)


def parse_monster(markdown: str) -> dict[str, Any]:
    if not isinstance(markdown, str) or len(markdown.encode('utf-8')) > 65536:
        raise ValueError('Choose a Markdown monster file smaller than 64 KB.')
    body = _monster_body(markdown)
    lines = body.splitlines()
    heading = next((i for i, line in enumerate(lines) if re.match(r'^#{1,6}\s+\S', line)), None)
    if heading is None:
        raise ValueError('Include a Markdown heading with the monster name.')
    name = re.sub(r'^#{1,6}\s+', '', lines[heading]).strip()
    stats_line = next((i for i in range(heading + 1, len(lines)) if re.search(r'\b\d+\s+HP\b', lines[i], re.I)), None)
    rules = system()
    if stats_line is None or not name or len(name) > 100:
        example = ', '.join(
            [f'8 {rules.hit_points.abbr}']
            + [f'{monster_default(stat) + 1} {stat.abbr}' for stat in rules.attributes if stat.save][:3]
        )
        raise ValueError(f'Include a monster name and a stat line such as {example}, vines (d4).')
    stats = lines[stats_line]
    # The stat line's labels are the game system's (kettlewright): HP, Armor, STR, DEX and WIL in Cairn; its armor's
    # name too (AC). A number may be signed (a modifier: -1 SPD). An attribute that isn't given
    # is its default (monster_default: 10 in Cairn, 0 for a modifier).
    result: dict[str, Any] = dict(name=name, armor=0, **{stat.key: monster_default(stat) for stat in rules.attributes})
    fields = {
        rules.hit_points.abbr: rules.hit_points.key,
        'Armor': 'armor',
        rules.armor_name: 'armor',
        **{stat.abbr: stat.key for stat in rules.attributes},
    }
    seen = set()
    for label, field in fields.items():
        matches = re.findall(r'(?<![\w+-])([+-]?\d+)\s+' + re.escape(label) + r'\b', stats, re.I)
        if len(matches) > 1 or (matches and field in seen):
            raise ValueError('Each stat must appear only once.')
        if matches:
            seen.add(field)
            result[field] = int(matches[0])
        stat = rules.stat(field)
        lowest = stat.minimum if stat is not None else 0
        if not lowest <= result.get(field, 0) <= ((rules.armor_max or 100000) if field == 'armor' else 100000):
            raise ValueError('Monster stats are outside the allowed range.')
    attack = re.sub(
        r'(?<![\w+-])[+-]?\d+\s+(?:' + '|'.join(map(re.escape, fields)) + r')\b\s*,?\s*', '', stats, flags=re.I
    ).strip(' ,')
    result['attack'] = attack
    result['notes'] = '\n'.join(lines[stats_line + 1 :]).strip()
    if len(attack) > 200 or len(result['notes']) > 10000:
        raise ValueError('Monster attack or notes are too long.')
    return result


def monster_catalog(art: str = 'kettlewright') -> dict[str, dict[str, Any]]:
    templates = system().content.load('monsters', {})  # A system without a bestiary has an empty one (kettlewright).
    for template in templates.values():
        template['art'] = {choice: monster_portrait(template['name'], choice) for choice in MONSTER_ARTS}
        template['image_url'] = template['art'].get(art, template['art']['kettlewright'])
    return templates


def localized_monster_catalog(art: str = 'kettlewright') -> dict[str, dict[str, Any]]:
    """The bestiary in the reader's language, for pages and new monsters: made once per language and art, and each
    caller's monsters are its own to change."""
    from app.lib.translations import files_key, kept_by_language

    rules = system()
    files = [rules.content.path(name) for name in ('monsters', 'monster-portraits')] if rules.content.folder else []
    key = ('monsters', rules.key, art, files_key(files))
    catalog = kept_by_language(key, lambda: _localized_monster_catalog(art))
    return {key: dict(monster) for key, monster in catalog.items()}


def _localized_monster_catalog(art: str) -> dict[str, dict[str, Any]]:
    """Portraits and keys stay tied to the English names, so they are set before translating."""
    from flask_babel import gettext

    templates = monster_catalog(art)
    rules = system()
    labels = {
        rules.hit_points.key: gettext(rules.hit_points.abbr),
        'armor': gettext('Armor'),
        **{stat.key: gettext(stat.abbr) for stat in rules.attributes},
    }
    for template in templates.values():
        template['labels'] = labels
        for field in ('name', 'attack', 'notes'):
            if template.get(field):
                template[field] = gettext(template[field])
    return templates


@lru_cache(maxsize=1)
def _monster_portraits(version: int) -> dict[str, str]:
    return json.loads(catalog_path().with_name('monster-portraits.json').read_text())


def monster_portraits() -> dict[str, str]:
    path = catalog_path().with_name('monster-portraits.json')
    return _monster_portraits(path.stat().st_mtime_ns) if path.is_file() else {}  # None in a system without them.


@lru_cache(maxsize=1)
def module_monster_portraits() -> dict[str, str]:
    """The bundled modules' monsters and NPCs that aren't in the bestiary (#630): {name slug: portrait}."""
    path = Path(__file__).resolve().parent.parent / 'modules' / 'monster-portraits.json'
    return json.loads(path.read_text()) if path.is_file() else {}


def monster_portrait(name: str, art: str = 'kettlewright') -> str:
    """A bestiary monster's portrait in the given art. A name outside the bestiary has no Oozejar
    token, so it gets Kettlewright's: the bundled modules' own (#630), else a generic one. By name, so modules
    added to a campaign before a portrait was chosen get it too."""
    from slugify import slugify

    slug = slugify(name or '')
    if art == 'oozejar' and slug in monster_portraits():
        return f'oozejar/{slug}.webp'
    return monster_portraits().get(slug) or module_monster_portraits().get(slug, 'monster/monster11.png')


def new_monster(party: Party | None, template: dict[str, Any]) -> Companion:
    from app.lib.companions import STATS, import_pet

    data = dict(
        template,
        role=template['name'],
        gold=0,
        items=[],
        containers=[dict(id=0, name='Main', slots=10)],
        image_url=template.get('image_url')
        or monster_portrait(template['name'], party.monster_art if party else 'kettlewright'),
    )
    data.pop('labels', None)
    data.pop('art', None)
    data.pop('origin', None)  # A module monster's module and article (#567).
    # The game system's stats (#487): each starts at its maximum; a stat the bestiary doesn't have stays empty, and
    # one the system doesn't have is left out.
    for stat in STATS:
        if stat not in system().stat_keys:
            data.pop(stat, None)
    for stat in system().stat_keys:
        data[stat + '_max'] = data.get(stat)
    c = import_pet(data)
    c.kind, c.party, c.shared = 'monster', party, False
    return c


def number_monsters(party: Party, instances: list[Companion]) -> None:
    """Several of the same monster at once get numbers (Goblin 1, Goblin 2…), so their tokens, rolls and
    HP can be told apart (#375). Numbering continues after the party's monsters already numbered."""
    import re
    from collections import Counter

    counts = Counter(c.name for c in instances)
    taken: dict[str, int] = {}
    for c in party.monsters:
        if c in instances:
            continue
        match = re.fullmatch(r'(.+) ([0-9]{1,4})', c.name or '')
        if match:
            taken[match[1]] = max(taken.get(match[1], 0), int(match[2]))
    for c in instances:
        if counts[c.name] < 2 and c.name not in taken:
            continue
        base = c.name[:94]
        taken[base] = taken.get(base, 0) + 1
        c.name = f'{base} {taken[base]}'


def give_monster(c: Companion, character: Character) -> None:
    if (
        c.kind != 'monster'
        or c.party is None
        or character.party_id != c.party_id
        or character.id not in json.loads(c.party.members or '[]')
    ):
        raise ValueError('Choose a current character in this monster’s party.')
    # Avoid delete-orphan cascades when moving between parent collections.
    moved = db.session.execute(
        db.update(Companion)
        .where(Companion.id == c.id, Companion.kind == 'monster')
        .values(
            kind='pet',
            party_id=None,
            character_id=character.id,
            shared=True,
            image_url=c.image_url or monster_portrait(c.role or c.name, c.party.monster_art),
        )
    )
    if cast(CursorResult, moved).rowcount != 1:
        raise ValueError('This monster has already been transferred.')
    db.session.expire_all()


def monster_members(party: Party) -> list[Character]:
    return (
        Character.query.filter(Character.party_id == party.id, Character.id.in_(json.loads(party.members or '[]')))
        .order_by(Character.name)
        .all()
    )


def attack_dice(attack: str) -> list[str]:
    """Extract distinct supported damage expressions without inventing attacks."""
    from app.lib.character_rolls import parse_dice

    expressions = []
    for match in re.finditer(r'(?<![\w+])(?:\d*)d\d+(?:\s*\+\s*(?:\d*)d\d+)*(?!\w)', attack or '', re.I):
        try:
            dice = '+'.join(f'd{side}' for side in parse_dice(match[0]))
        except ValueError:
            continue
        if dice not in expressions:
            expressions.append(dice)
    return expressions
