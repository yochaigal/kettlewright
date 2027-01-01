"""Kettlewright's engine in a Flask app: init_app(app), the only part of the engine that knows Flask.

It serves the browser engine (static/kettlewright.js) and the instance's system's own files, and gives each page
the system as data. The instance plays one system (GAME_SYSTEM, see registry.py):

    /kettlewright/static/kettlewright.js   the browser engine, imported as '#kettlewright'
    /system/<key>/static/...               the system's scripts and files (system/<key>/static)
    templates                              the system's pieces (system/<key>/templates/<key>/...), and the
                                           engine's generic ones (kettlewright/templates/kettlewright/...)

In templates:

    {{ kettlewright_importmap() }}         the import map: before any module script
    {{ kettlewright_manifest() }}          the system, for kettlewright.js
    game_system                            the system: its stats, conditions and rules
    {% include system_template('help/monster_format.html') %}
                                           the system's piece if it has one, else the engine's generic one

A system can plug in web parts of its own (like its ways of creating a character): its GameSystem names a
module (web = 'system.<key>.web') whose init_app(app) is called here.
"""

import hashlib
import importlib
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

from flask import Blueprint, Flask, url_for
from markupsafe import Markup

from kettlewright.core import GameSystem
from kettlewright.registry import load, system

Translate = Callable[[str], str]


class HasStats(Protocol):
    """A record with stats: a character, a companion."""

    def get_stat(self, key: str, /, default: Any = None) -> Any: ...


def _same(text: str) -> str:
    return text


SPECIFIER = '#kettlewright'
SCRIPT = 'kettlewright.js'


_versions: dict[Path, tuple[int, str]] = {}


def file_version(path: Path) -> str:
    """A short hash of a file's content, for its URL: browsers keep a versioned file for a year."""
    changed = path.stat().st_mtime_ns
    known = _versions.get(path)
    if known is None or known[0] != changed:
        known = _versions[path] = (changed, hashlib.blake2b(path.read_bytes(), digest_size=5).hexdigest())
    return known[1]


def script_url() -> str:
    try:
        return url_for(
            'kettlewright.static', filename=SCRIPT, v=file_version(Path(__file__).parent / 'static' / SCRIPT)
        )
    except RuntimeError:  # Outside a request (a test rewriting imports): the blueprint's fixed path.
        return f'/kettlewright/static/{SCRIPT}'


def imports() -> dict[str, str]:
    """The engine's entry for a page's import map (or for rewriting imports where no import map is allowed)."""
    return {SPECIFIER: script_url()}


def system_template(name: str) -> list[str]:
    """Where a template piece is: the system's own (system/<key>/templates/<key>/<name>), else the engine's generic
    one (kettlewright/templates/kettlewright/<name>). A list, for {% include %}."""
    return [f'{system().key}/{name}', f'kettlewright/{name}']


_fallback: dict[str, str | None] = {'module': None}


def _plugin() -> ModuleType | None:
    name = system().web or _fallback['module']
    return importlib.import_module(name) if name else None


def plugin() -> ModuleType:
    """The system's web parts: the module its GameSystem names in web, or the app's plain ones (init_app's
    fallback) for a system without its own, so every page works from a system's data alone."""
    web = _plugin()
    if web is None:
        raise RuntimeError('No web parts: the system names none and init_app was given no fallback.')
    return web


def plugin_has(name: str) -> bool:
    """Whether the web parts offer this: a PDF sheet ('character_sheet'), Barebones packages... A plain system's
    parts answer None or nothing for what they don't have."""
    web = _plugin()
    return web is not None and bool(getattr(web, 'HAS', {}).get(name, True))


def browser_manifest(rules: GameSystem, translate: Translate = _same) -> dict[str, Any]:
    """The system for the browser engine, with its labels in the page's language."""
    data = rules.manifest()
    data['hp'] = dict(data['hp'], label=translate(rules.hit_points.abbr))
    data['attributes'] = [dict(attribute, label=translate(attribute['abbr'])) for attribute in data['attributes']]
    data['conditions'] = [dict(condition, label=translate(condition['label'])) for condition in data['conditions']]
    data['warden_rolls'] = [dict(roll, label=translate(roll['label'])) for roll in data['warden_rolls']]
    if rules.home and (Path(rules.home) / 'static' / 'rules.js').is_file():
        version = file_version(Path(rules.home) / 'static' / 'rules.js')
        data['script'] = url_for(f'system_{rules.key}.static', filename='rules.js', v=version)
    return data


def stat_text(record: HasStats, key: str, value: int | None = None) -> str:
    """A record's stat as the sheet writes it: '5/7' for a stat with a maximum, '+2' for a modifier (a stat that can go
    below 0 and has no maximum, like an ability from -3 to +3), else the number. value: the one to show, if not the
    record's (the HP that counts)."""
    stat = system().stat(key)
    value = record.get_stat(key) if value is None else value
    value = 0 if value is None else value
    if stat is not None and stat.has_max:
        return f"{value}/{record.get_stat(key + '_max') or 0}"
    if stat is not None and stat.minimum < 0:
        return f'{value:+d}' if value else '0'
    return str(value)


def add_translations(app: Flask, rules: GameSystem) -> None:
    """A system's own translations (system/<key>/translations/<lang>/LC_MESSAGES/messages.mo), merged after the app's,
    so a fork keeps its system's labels in its package and its words win. Before Babel starts (BABEL_TRANSLATION_
    DIRECTORIES, ';'-separated)."""
    folder = Path(rules.home) / 'translations' if rules.home else None
    if folder is None or not folder.is_dir():
        return
    directories = app.config.get('BABEL_TRANSLATION_DIRECTORIES', 'translations').split(';')
    if str(folder) not in directories:
        app.config['BABEL_TRANSLATION_DIRECTORIES'] = ';'.join([*directories, str(folder)])


def init_app(app: Flask, translate: Translate = _same, fallback: str | None = None) -> None:
    """Plug the engine and the instance's system into the app. translate: the app's gettext, for labels; fallback:
    the module of the app's plain web parts, for a system that names none of its own."""
    rules = load()
    _fallback['module'] = fallback
    add_translations(app, rules)
    app.register_blueprint(
        Blueprint(
            'kettlewright',
            __name__,
            static_folder='static',
            template_folder='templates',
            static_url_path='/kettlewright/static',
        )
    )
    if rules.home:
        home = Path(rules.home)
        app.register_blueprint(
            Blueprint(
                f'system_{rules.key}',
                __name__,
                root_path=str(home),
                static_folder='static' if (home / 'static').is_dir() else None,
                static_url_path=f'/system/{rules.key}/static',
                template_folder='templates' if (home / 'templates').is_dir() else None,
            )
        )
    if (web := _plugin()) is not None:
        web.init_app(app)

    def kettlewright_manifest() -> Markup:
        data = json.dumps(browser_manifest(system(), translate)).replace('<', '\\u003c')
        return Markup(f'<script id="game-system" type="application/json">{data}</script>')

    def kettlewright_importmap(extra: dict[str, str] | None = None) -> Markup:
        mapping = json.dumps({'imports': {**(extra or {}), **imports()}})
        return Markup(f'<script type="importmap">{mapping}</script>')

    app.jinja_env.filters['translate_label'] = lambda label: translate(label)
    app.add_template_global(system_template)
    app.add_template_global(kettlewright_manifest)
    app.add_template_global(plugin_has, 'system_web_has')
    app.add_template_global(stat_text)
    app.add_template_global(kettlewright_importmap)
    app.add_template_global(imports, 'kettlewright_imports')

    @app.context_processor
    def the_game_system() -> dict[str, GameSystem]:
        return dict(game_system=system())
