from __future__ import annotations

from flask_babel import _, pgettext

from app.lib.translation_contexts import (
    _EVENTS_TRANSLATION_CONTEXTS,
    _EVENTS_UNTRANSLATED_KEYS,
    _EVENTS_UNTRANSLATED_PATHS,
)
from typing import Any


def N_(text: str) -> str:
    """Mark a message for extraction while retaining its English value."""
    return text


def translate_term(text: Any, context: str | None = None) -> Any:
    """Use a table-specific term when available, then the ordinary catalog."""
    if not text:
        return text
    if context:
        translation = pgettext(context, text)
        if translation != text:
            return translation
    return _(text)


def translate_events_data(node: Any, path: tuple[str, ...] = ()) -> Any:
    if path[-2:] in _EVENTS_UNTRANSLATED_PATHS:
        return node
    if isinstance(node, dict):
        translated = {
            key: node[key] if key in _EVENTS_UNTRANSLATED_KEYS else translate_events_data(node[key], path + (key,))
            for key in node
        }
        if path == ('Realm', 'Topography') and translated != node:
            # Forest generation and terrain synonyms must use source identities.
            translated['TerrainKeys'] = {
                shown: source
                for difficulty, table in node['Terrain'].items()
                for source, shown in zip(table['Terrain'], translated['Terrain'][difficulty]['Terrain'])
            }
        return translated
    if isinstance(node, list):
        return [translate_events_data(item, path) for item in node]
    if isinstance(node, str) and node:
        for suffix, context in _EVENTS_TRANSLATION_CONTEXTS.items():
            if path[-len(suffix) :] == suffix:
                return translate_term(node, context)
        return _(node)
    return node
