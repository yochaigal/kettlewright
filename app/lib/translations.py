from __future__ import annotations

import copy
from pathlib import Path

from flask_babel import _, get_locale, pgettext

from app.lib.translation_contexts import (
    _EVENTS_TRANSLATION_CONTEXTS,
    _EVENTS_UNTRANSLATED_KEYS,
    _EVENTS_UNTRANSLATED_PATHS,
)
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Iterable

# Translated table sets by (key, language). Translating the Tools tables takes about 90 ms, so it is done
# once per language and set of source files, not on every request.
_TRANSLATED: dict[tuple[Hashable, str], Any] = {}
_TRANSLATED_MAX = 64


def files_key(paths: Iterable[Path | None]) -> tuple[tuple[str, int | None], ...]:
    """A cache key that changes when any of these files changes (or appears, or goes)."""
    return tuple(
        (str(path), path.stat().st_mtime_ns if path is not None and path.is_file() else None) for path in paths
    )


def translated_tables(key: Hashable, load: Callable[[], Any]) -> Any:
    """`translate_events_data(load())` in the request's language. The translation is kept per language and
    `key`, which must change when the data does (see files_key), and each caller gets its own copy to change."""
    cache_key = (key, str(get_locale()))
    translated = _TRANSLATED.get(cache_key)
    if translated is None:
        if len(_TRANSLATED) >= _TRANSLATED_MAX:
            _TRANSLATED.clear()
        translated = _TRANSLATED[cache_key] = translate_events_data(load())
    return copy.deepcopy(translated)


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
