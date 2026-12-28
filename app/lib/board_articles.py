"""The Warden's articles on the whiteboard: every article and map of the party's campaign, revealed to the party or not,
to search and to read beside the board. Only the party's Warden gets any of this (app/blueprints/party/articles.py)."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any, TYPE_CHECKING

from flask import url_for
from flask_babel import _

from app.lib.campaigns import article_entries, map_only, material_hierarchy
from app.lib.content_types import CATEGORIES
from app.lib.rich_content import plain_text, render_content
from app.models import ContentEntry, PartyPresentation, db

if TYPE_CHECKING:
    from app.models.party import Party

MAX_RESULTS = 60
NOTE = 700  # Characters of an article's text on a note.
SNIPPET = 140  # Characters of an article's text around what was searched.


class _NoteText(HTMLParser):
    """The words of rendered rich content, a line for each paragraph, item and table row."""

    BLOCKS = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre', 'ul', 'ol', 'table', 'hr'}

    def __init__(self) -> None:
        super().__init__()
        self.text = ''
        self.items = 0  # The list items it is in: their paragraphs stay on the item's line.

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == 'li':
            self.items += 1
            self.text += '\n• '
        elif tag in ('br', 'tr'):
            self.text += '\n'
        elif tag in ('td', 'th'):
            self.text += '  '
        elif tag in self.BLOCKS and not self.items:
            self.text += '\n\n'

    def handle_endtag(self, tag: str) -> None:
        if tag == 'li':
            self.items -= 1
        elif tag in self.BLOCKS and not self.items:
            self.text += '\n\n'

    def handle_data(self, data: str) -> None:
        self.text += re.sub(r'\s+', ' ', data)


def note_text(html: str) -> str:
    """An article's text for a note on the board (#664), which has no formatting. A long one is cut at a word."""
    parser = _NoteText()
    parser.feed(html)
    parser.close()
    lines = '\n'.join(re.sub(r' {2,}', '  ', line.strip()) for line in parser.text.split('\n'))
    text = re.sub(r'\n{3,}', '\n\n', lines).strip()
    if len(text) <= NOTE:
        return text
    cut = text[:NOTE]
    return (cut[: max(cut.rfind(' '), cut.rfind('\n'))] if re.search(r'\s', cut) else cut).rstrip() + '…'


def revealed_ids(party: Party) -> set[int]:
    """The articles this party has been shown."""
    rows = db.session.query(PartyPresentation.entry_id).filter_by(party_id=party.id, published=True)
    return {entry_id for (entry_id,) in rows}


def row(entry: ContentEntry, shown: set[int], **more: Any) -> dict[str, Any]:
    return {
        'id': entry.id,
        'title': plain_text(entry.title) or _('Untitled private original'),
        'type': _(CATEGORIES.get(entry.category, entry.category)),
        'map': entry.pointcrawl is not None,
        'revealed': entry.id in shown,
        **more,
    }


def contents(party: Party) -> list[dict[str, Any]]:
    """The campaign's articles as its wiki orders them, [{title, items}] by module: what the panel lists before a
    search. Each item has its depth in the tree; the campaign's maps come last."""
    from app.lib.campaign_wiki import campaign_entries

    campaign = party.campaign
    if campaign is None:
        return []
    shown, entries = revealed_ids(party), campaign_entries(campaign)
    sections = []

    def flatten(items: list[dict[str, Any]], depth: int, into: list[dict[str, Any]], seen: set[int]) -> None:
        for item in items:
            if item['entry'].id not in seen:  # A place on two maps is listed once.
                seen.add(item['entry'].id)
                into.append(row(item['entry'], shown, depth=depth))
            flatten(item['children'], depth + 1, into, seen)

    by_module: dict[int | None, list[ContentEntry]] = {}
    for entry in article_entries(entries):
        by_module.setdefault(entry.module_id, []).append(entry)
    order = {module.id: index for index, module in enumerate(campaign.modules)}
    titles = {module.id: module.title for module in campaign.modules}
    for module_id in sorted(by_module, key=lambda key: order.get(key, len(order)) if key is not None else len(order)):
        items: list[dict[str, Any]] = []
        flatten(material_hierarchy(by_module[module_id]), 0, items, set())
        title = titles.get(module_id, campaign.name) if module_id is not None else campaign.name
        sections.append({'title': plain_text(title), 'items': items})
    maps = sorted((entry for entry in entries if map_only(entry)), key=lambda entry: (entry.title or '').casefold())
    if maps:
        sections.append({'title': _('Maps'), 'items': [row(entry, shown, depth=0) for entry in maps]})
    return sections


def snippet(text: str, query: str) -> str:
    """The text around the first place it says the query, or '' if it doesn't (only its markup did)."""
    at = text.casefold().find(query.casefold())
    if at < 0:
        return ''
    start = max(0, at - SNIPPET // 3)
    if start:  # From the start of a word.
        start = min(at, text.find(' ', start) + 1 or at)
    end = min(len(text), start + SNIPPET)
    if end < len(text):  # And to the end of one.
        end = max(at + len(query), text.rfind(' ', start, end))
    return ('…' if start else '') + text[start:end].strip() + ('…' if end < len(text) else '')


def search(party: Party, query: str) -> list[dict[str, Any]]:
    """The campaign's articles, maps and map notes that say the query: in their title first, then by type, then in
    their text (with the words around it)."""
    from app.lib.campaign_wiki import campaign_entries

    query = ' '.join(query.split())
    if party.campaign is None or not query:
        return []
    shown, words = revealed_ids(party), query.casefold()
    titled, typed, inside = [], [], []
    for entry in campaign_entries(party.campaign):
        if words in plain_text(entry.title).casefold():
            titled.append(row(entry, shown))
        elif words in _(CATEGORIES.get(entry.category, entry.category)).casefold():
            typed.append(row(entry, shown))
        elif len(inside) < MAX_RESULTS and words in (entry.body or '').casefold():  # Before the slower plain text.
            found = snippet(plain_text(entry.body), query)
            if found:
                inside.append(row(entry, shown, snippet=found))
    titled.sort(key=lambda item: (not item['title'].casefold().startswith(words), item['title'].casefold()))
    return (titled + typed + inside)[:MAX_RESULTS]


def article(party: Party, entry: ContentEntry) -> dict[str, Any]:
    """One article to read in the panel: its text (its links go to the campaign's wiki, which the panel opens as
    tabs), the articles in it, and where to read, edit or see it in full."""
    from app.lib.campaign_wiki import page_context

    if party.campaign is None:  # The route has checked it already.
        raise ValueError('This party is in no campaign.')
    context = page_context(party.campaign, entry)
    shown = revealed_ids(party)
    html = str(render_content(entry.body, context['references']))
    return row(
        entry,
        shown,
        html=html,
        note=note_text(html),
        inside=[row(child, shown) for child in context['children']],
        url=url_for('campaigns.wiki', campaign_id=entry.campaign_id, entry_id=entry.id),
        edit_url=url_for('campaigns.map_edit', map_id=entry.pointcrawl.id)
        if entry.pointcrawl is not None and map_only(entry)
        else url_for('campaigns.edit_entry', entry_id=entry.id),
    )
