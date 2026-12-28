"""[[Links]] to a module's items and monsters (#670), as to an article: [[Mud Sieve]] opens the item's card in its
module's wiki, where the Warden can send it to a party.

An article of that title comes first, so [[item:Mud Sieve]] and [[monster:Blood Olm]] name the item or monster itself
(the editor's list writes them when it has to). They go by name: renaming one leaves its links as plain text. Items and
monsters are the Warden's alone, so only the Warden's pages resolve these links; players read the name.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from flask import url_for
from flask_babel import gettext as _

from app.lib.module_items import item_anchor, sorted_items
from app.lib.module_monsters import monster_anchor, sorted_monsters

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from app.models.campaign import Campaign, Module

PREFIX = re.compile(r'^(item|monster):(?=\S)')


def split_kind(target: str) -> tuple[str | None, str]:
    """A link's target as (the kind it asks for, the name): 'item:Mud Sieve' is ('item', 'Mud Sieve')."""
    match = PREFIX.match(target)
    return (match[1], target[match.end() :]) if match else (None, target)


def _parts(module: Module) -> Iterator[tuple[str, str]]:
    """(kind, name) for everything a link can open in a module, items first."""
    for name, _item in sorted_items(module):
        yield 'item', name
    for name, _monster in sorted_monsters(module):
        yield 'monster', name


def part_urls(campaign: Campaign | None, names: Iterable[str], module_id: int | None = None) -> dict[str, str]:
    """Link target -> its item's or monster's card, for the targets that name one (any case): in the article's own
    module (module_id) first, then in the campaign's others."""
    wanted = list(names)
    if campaign is None or not wanted:
        return {}
    found: dict[tuple[str | None, str], str] = {}
    for module in sorted(campaign.modules, key=lambda module: (module.id != module_id, module.id)):
        if not module.items and not module.monsters:
            continue
        wiki = url_for('campaigns.module_wiki', campaign_id=campaign.id, module_id=module.id)
        for kind, name in _parts(module):
            url = f'{wiki}#{item_anchor(name) if kind == "item" else monster_anchor(name)}'
            found.setdefault((kind, name.casefold()), url)
            found.setdefault((None, name.casefold()), url)
    keys = {target: split_kind(target) for target in wanted}
    return {
        target: found[kind, name.casefold()]
        for target, (kind, name) in keys.items()
        if (kind, name.casefold()) in found
    }


def part_suggestions(campaign: Campaign | None, titles: Iterable[str]) -> list[dict[str, str]]:
    """The campaign's items and monsters for the editor's [[ list: {kind, title, detail, target}. titles: what the
    articles answer to; a name that is one of them, or both an item's and a monster's, needs its kind in the link."""
    if campaign is None:
        return []
    labels = {'item': _('Item'), 'monster': _('Monster')}
    modules: dict[tuple[str, str], list[str]] = {}
    names: dict[tuple[str, str], str] = {}
    for module in sorted(campaign.modules, key=lambda module: module.id):
        for kind, name in _parts(module):
            if not re.search(r'[\[\]|\n]', name):  # A link can't hold these.
                names.setdefault((kind, name.casefold()), name)
                modules.setdefault((kind, name.casefold()), []).append(module.title)
    taken = {title.casefold() for title in titles if title}
    other = {'item': 'monster', 'monster': 'item'}
    return [
        {
            'kind': kind,
            'title': name,
            # In several modules, the link opens the article's own: none is named.
            'detail': labels[kind] + (f' · {modules[kind, key][0]}' if len(modules[kind, key]) == 1 else ''),
            'target': f'{kind}:{name}|{name}' if key in taken or (other[kind], key) in names else name,
        }
        for (kind, key), name in sorted(names.items(), key=lambda pair: (pair[0][1], pair[0][0]))
    ]
