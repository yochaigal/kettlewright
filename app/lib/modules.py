"""Modules: the content a campaign is built from.

A module is a package of parts: maps, articles, backgrounds and items for now
(missions and more later). Each part has its own section on the module page, its
own folder in a module archive and its own Markdown type (MODULE_PARTS). A Warden
creates a module in a campaign (blank or randomly generated), adds one from the
Modules Marketplace (bundled in app/modules/<slug>/), or uploads one; any module
can be edited and exported in the same all-Markdown format (docs/campaigns.md).
"""

from __future__ import annotations

import io
import zipfile
from functools import lru_cache
from pathlib import Path

from flask_babel import lazy_gettext as _l
from sqlalchemy import and_, exists, func, not_, select

from app.lib.campaign_import import import_preview, preview_archive
from app.models import ContentEntry, MapNode, Module, PointcrawlMap, db
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.campaign import Campaign

BUNDLES = Path(__file__).resolve().parent.parent / 'modules'

# The parts a module packs, in the order pages show them. To add a part (missions...):
# give it a folder and a Markdown type here, a section on the module page, and its import/export.
MODULE_PARTS: tuple[dict[str, Any], ...] = (
    {
        'key': 'maps',
        'label': _l('Maps'),
        'one': _l('map'),
        'many': _l('maps'),
        'icon': 'fa-map',
        'folder': 'maps',
        'type': 'Map',
    },
    {
        'key': 'backgrounds',
        'label': _l('Backgrounds'),
        'one': _l('background'),
        'many': _l('backgrounds'),
        'icon': 'fa-user-gear',
        'folder': 'backgrounds',
        'type': 'Background',
    },
    {
        'key': 'items',
        'label': _l('Items'),
        'one': _l('item'),
        'many': _l('items'),
        'icon': 'fa-gem',
        'folder': 'items',
        'type': 'Items',
    },
    {
        'key': 'monsters',
        'label': _l('Monsters'),
        'one': _l('monster'),
        'many': _l('monsters'),
        'icon': 'fa-dragon',
        'folder': 'monsters',
        'type': 'Monsters',
    },
    {
        'key': 'jobs',
        'label': _l('Jobs'),
        'one': _l('job'),
        'many': _l('jobs'),
        'icon': 'fa-scroll',
        'folder': 'jobs',
        'type': 'Jobs',
    },
    {
        'key': 'articles',
        'label': _l('Articles'),
        'one': _l('article'),
        'many': _l('articles'),
        'icon': 'fa-file-lines',
        'folder': 'articles',
        'type': None,
    },
)
SOURCE = 'https://cairnrpg.com/adventures/first-party/{}/'

# The Modules Marketplace. Each title must equal the `title:` in the bundle's campaign.md, and `contents` what the
# bundle holds (tests check both): counting it takes reading it all through, half a second and 20 MB.
MODULES = {
    'cas-1': {
        'title': 'CAS-1: Trouble in Twin Lakes',
        'author': 'Yochai Gal · Cairn Press',
        'license': 'CC-BY-SA 4.0',
        'contents': {'maps': 1, 'articles': 62, 'backgrounds': 0, 'items': 7, 'monsters': 6, 'jobs': 0},
        'description': _l(
            'Two central mysteries for the party to solve, with NPCs, antagonists and '
            'locations to explore. Suits new and veteran players.'
        ),
    },
    'cas-2': {
        'title': 'CAS-2: Rise of the Blood Olms',
        'author': 'Yochai Gal · Cairn Press',
        'license': 'CC-BY-SA 4.0',
        'contents': {'maps': 1, 'articles': 28, 'backgrounds': 0, 'items': 2, 'monsters': 4, 'jobs': 0},
        'description': _l(
            'A deadly starting adventure for new and experienced Wardens. Critical thinking '
            'and careful exploration keep characters alive.'
        ),
    },
    'cas-3': {
        'title': 'CAS-3: The Feast of Tegny Wood',
        'author': 'Yochai Gal · Cairn Press',
        'license': 'CC-BY-SA 4.0',
        'contents': {'maps': 1, 'articles': 13, 'backgrounds': 0, 'items': 4, 'monsters': 2, 'jobs': 0},
        'description': _l(
            'Disease, duty and decay in a haunted corner of Vald, where an alchemist\'s '
            'failed experiment is festering in Tegny Wood.'
        ),
    },
    'cas-4': {
        'title': 'CAS-4: The Forgetting of Lockwood Manor',
        'author': 'Yochai Gal · Cairn Press',
        'license': 'CC-BY-SA 4.0',
        'contents': {'maps': 1, 'articles': 26, 'backgrounds': 0, 'items': 24, 'monsters': 4, 'jobs': 0},
        'description': _l(
            'A wealthy family\'s estate fell silent decades ago, and a waterborne illness '
            'now fills victims\' lungs with moss.'
        ),
    },
}


def bundle_archive(path: Path) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(path.rglob('*')):
            if file.is_file() and file.suffix.lower() in ('.md', '.json', '.excalidraw'):
                archive.write(file, file.relative_to(path).as_posix())
    return stream.getvalue()


def preview_counts(payload: dict[str, Any]) -> dict[str, int]:
    """What a staged module holds, part by part (a map that is only a map is not an article)."""
    rows = [row for row in payload['rows'] if row['category'] != 'campaign']
    return {
        'maps': sum(1 for row in rows if row.get('map') or row['category'] == 'map'),
        'articles': sum(1 for row in rows if row['category'] not in ('map', 'map_note')),
        'backgrounds': len(payload.get('backgrounds') or {}),
        'items': len(payload.get('items') or {}),
        'monsters': len(payload.get('monsters') or {}),
        'jobs': len(payload.get('jobs') or {}),
    }


@lru_cache(maxsize=None)
def bundle_cover(slug: str) -> str | None:
    """The module's cover: the first image in its bundled campaign.md (read once)."""
    from app.lib.campaign_wiki import first_image

    return first_image((BUNDLES / slug / 'campaign.md').read_text(encoding='utf-8'))


def campaign_copy(campaign: Campaign, slug: str) -> Module | None:
    """The campaign's copy of a bundled module (older ones: a module named after it), or None."""
    return next(
        (module for module in campaign.modules if module.slug == slug or module.title == MODULES[slug]['title']), None
    )


def marketplace(campaign: Campaign) -> list[dict[str, Any]]:
    """One card per bundled module, with the campaign's copy when it already has it."""
    return [
        {
            'slug': slug,
            'url': SOURCE.format(slug),
            'cover': bundle_cover(slug),
            'module': campaign_copy(campaign, slug),
            **info,
        }
        for slug, info in MODULES.items()
    ]


def create_module(campaign: Campaign, title: str) -> Module:
    """A new, empty module in the campaign. The caller commits."""
    module = Module(campaign=campaign, title=title)
    db.session.add(module)
    return module


def default_module(campaign: Campaign) -> Module:
    """Where an article made without choosing a module goes: the campaign's first module, or a new one."""
    return campaign.modules[0] if campaign.modules else create_module(campaign, campaign.name)


def add_module(campaign: Campaign, slug: str) -> Module:
    """Add a bundled module to the campaign. Returns the module (the existing one if it was already added).

    KeyError for an unknown slug. The caller commits, or rolls back if this raises."""
    MODULES[slug]  # KeyError for an unknown slug.
    existing = campaign_copy(campaign, slug)
    if existing is not None:
        return existing
    payload = preview_archive(bundle_archive(BUNDLES / slug), campaign.owner_id)
    if payload['errors']:
        raise ValueError('; '.join(payload['errors'][:3]))
    import_preview(payload, campaign.owner_id, into=campaign, slug=slug)
    db.session.flush()
    module = next(module for module in campaign.modules if module.slug == slug)
    # Its map is the campaign's World Map when it has none yet (#573), as a generated setting's is (#488).
    from app.lib.campaigns import set_world_map, world_map

    if world_map(campaign) is None:
        first = next(
            (
                entry.pointcrawl
                for entry in sorted(module.entries, key=lambda entry: entry.id)
                if entry.pointcrawl is not None and entry.parent_id is None
            ),
            None,
        )
        if first is not None:
            set_world_map(campaign, first)
    return module


SPACES = ''.join(character for character in map(chr, range(0x3001)) if character.isspace())  # What str.strip() drops.


def module_counts(module: Module) -> dict[str, int]:
    """What a module holds, part by part: its maps, its articles (not the maps), its backgrounds and items. Counted by
    the database: a big module has hundreds of articles."""
    has_map = exists().where(PointcrawlMap.entry_id == ContentEntry.id)
    on_a_map = exists().where(MapNode.entry_id == ContentEntry.id)
    map_only = and_(has_map, not_(on_a_map), func.trim(ContentEntry.body, SPACES) == '')  # As campaigns.map_only().
    maps, articles = db.session.execute(
        select(
            func.count().filter(has_map), func.count().filter(not_(map_only), ContentEntry.category != 'map_note')
        ).where(ContentEntry.module_id == module.id)
    ).one()
    return {
        'maps': maps,
        'articles': articles,
        'backgrounds': len(module.backgrounds or {}),
        'items': len(module.items or {}),
        'monsters': len(module.monsters or {}),
        'jobs': len(module.jobs),
    }


def part_badges(counts: dict[str, int]) -> list[str]:
    """["3 maps", "12 articles"]: the parts a module holds, in MODULE_PARTS order, skipping empty ones."""
    return [
        f"{counts[part['key']]} {part['one'] if counts[part['key']] == 1 else part['many']}"
        for part in MODULE_PARTS
        if counts.get(part['key'])
    ]
