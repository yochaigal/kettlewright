"""Static files linked from templates carry their content's version (?v=), and browsers keep those for a year.

Without it every page view revalidates every image, stylesheet and icon it shows (one request each, if only for a
304). A changed file gets a new version, so a new URL; an old URL still answers, with the current file, uncached.

JavaScript modules (src/js and what they import) are versioned too. They import each other by relative path, and a
browser runs a module once per URL, so a page's import map sends the plain URL of each module its scripts can load
(directly or not, static or dynamic imports) to its versioned one: `./x.js` from an import and `x.js?v=1` from a
template reach the same URL, and the module runs once. The modules they load right away are also listed as
<link rel="modulepreload">, so the browser asks for the whole tree at once instead of level by level. Pages without
an import map (fragments) are left as they are: a fragment's module that the page imports is in the page's map.

The stylesheet bundles carry Flask-Assets' own version, and revalidate."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import TYPE_CHECKING, Any

from flask import request
from werkzeug.security import safe_join

if TYPE_CHECKING:
    from flask import Flask, Response

CACHE_CONTROL = 'public, max-age=31536000, immutable'
# Whole pages: the usual ones, and the error pages (app/errors.py).
PAGE_STATUSES = (200, 403, 404, 500)
_VERSIONS: dict[str, tuple[int, int, str]] = {}


def static_version(folder: str, filename: str) -> str | None:
    """A short hash of the file's content, kept until the file changes (mtime or size); None if it isn't a file."""
    path = safe_join(folder, filename)
    if path is None:
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    known = _VERSIONS.get(path)
    if known and known[:2] == (stat.st_mtime_ns, stat.st_size):
        return known[2]
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as file:
        version = hashlib.blake2b(file.read(), digest_size=5).hexdigest()
    _VERSIONS[path] = (stat.st_mtime_ns, stat.st_size, version)
    return version


# Relative imports in a module's source: `import x from './x.js'`, `export * from '../y.js'`, `import('./z.js')`.
STATIC_IMPORT = re.compile(
    r"""(?:^|[;\s}])(?:import\s*(?:[\w$*{}\s,]+?\s*from\s*)?|export\s*(?:\*(?:\s+as\s+\w+)?|\{[^}]*\})\s*from\s*)"""
    r"""['"](\.{1,2}/[^'"]+)['"]"""
)
DYNAMIC_IMPORT = re.compile(r"""\bimport\(\s*['"](\.{1,2}/[^'"]+)['"]\s*\)""")
# What a page loads: its module scripts, and modules imported by URL from an inline script.
MODULE_SCRIPT = re.compile(r'<script\b[^>]*\btype="module"[^>]*>')
SRC = re.compile(r'\bsrc="([^"]+)"')
INLINE_IMPORT = re.compile(r'import\(\s*"([^"]+)"\s*\)')  # no \b: a literal start is ten times faster
IMPORT_MAP = re.compile(r'<script type="importmap">(.*?)</script>', re.S)
MODULES = 'src/js'


class ModuleGraph:
    """The modules under src/js, the files they import (vendored libraries), and what each imports."""

    def __init__(self, folder: str) -> None:
        self.folder = folder
        self.signature: tuple[tuple[str, int], ...] = ()
        self.static: dict[str, tuple[str, ...]] = {}
        self.dynamic: dict[str, tuple[str, ...]] = {}
        self._reach: dict[frozenset[str], tuple[tuple[str, ...], tuple[str, ...]]] = {}

    def refresh(self) -> None:
        """Read the modules again if any changed (always, the first time)."""
        files = []
        for directory, _, names in os.walk(os.path.join(self.folder, MODULES)):
            for name in names:
                if name.endswith('.js'):
                    path = os.path.join(directory, name)
                    files.append((os.path.relpath(path, self.folder).replace(os.sep, '/'), os.stat(path).st_mtime_ns))
        signature = tuple(sorted(files))
        if signature == self.signature:
            return
        self.static, self.dynamic, self._reach = {}, {}, {}
        todo = [name for name, _ in signature]
        while todo:
            name = todo.pop()
            if name in self.static:
                continue
            try:
                with open(os.path.join(self.folder, name), encoding='utf-8') as file:
                    source = file.read()
            except (OSError, UnicodeDecodeError):
                continue
            self.static[name] = self._imports(name, STATIC_IMPORT.findall(source))
            self.dynamic[name] = self._imports(name, DYNAMIC_IMPORT.findall(source))
            todo.extend(self.static[name] + self.dynamic[name])
        self.signature = signature

    def _imports(self, name: str, specifiers: list[str]) -> tuple[str, ...]:
        """The static folder's files these relative specifiers, in this module, name."""
        here = os.path.dirname(name)
        found = {os.path.normpath(os.path.join(here, spec)).replace(os.sep, '/') for spec in specifiers}
        return tuple(
            sorted(n for n in found if not n.startswith('../') and os.path.isfile(os.path.join(self.folder, n)))
        )

    def reach(self, entries: frozenset[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The modules these entries can load (static and dynamic imports, entries included), and those they load
        right away (static imports only)."""
        if (known := self._reach.get(entries)) is not None:
            return known
        found: list[set[str]] = []
        for dynamic in (True, False):
            seen: set[str] = set()
            todo = [entry for entry in entries if entry in self.static]
            while todo:
                name = todo.pop()
                if name not in seen:
                    seen.add(name)
                    todo.extend(self.static[name] + (self.dynamic[name] if dynamic else ()))
            found.append(seen)
        if len(self._reach) >= 256:
            self._reach.clear()
        self._reach[entries] = result = (tuple(sorted(found[0])), tuple(sorted(found[1])))
        return result


def init_static_cache(app: Flask) -> None:
    folder = str(app.static_folder)
    graph = ModuleGraph(folder)
    graph.refresh()
    # Outside debug the static files don't change while the app runs (uploads live in instance/), so each plain
    # url_for('static', filename=...) is built once: a page like the bestiary has hundreds.
    remember = not app.debug
    built: dict[tuple[str, str], str] = {}

    def is_versioned(filename: str) -> bool:
        """Modules in the graph, the libraries every page runs as plain scripts (vendor/….min.js), and what isn't
        a script."""
        return (
            not filename.endswith(('.js', '.mjs'))
            or filename in graph.static
            or (filename.startswith('vendor/') and filename.endswith('.min.js'))
        )

    def url_for(endpoint: str, **values: Any) -> str:
        if endpoint != 'static' or 'v' in values:
            return app.url_for(endpoint, **values)
        filename = values.get('filename') or ''
        key = (request.script_root, filename) if remember and len(values) == 1 and request else None
        if key and (url := built.get(key)):
            return url
        if is_versioned(filename) and (version := static_version(folder, filename)):
            values['v'] = version
        url = app.url_for(endpoint, **values)
        if key:
            built[key] = url
        return url

    # Templates only: Flask-Assets calls flask.url_for and appends its own version.
    app.add_template_global(url_for)

    @app.after_request
    def cache_versioned_static(response: Response) -> Response:
        if (
            request.endpoint == 'static'
            and response.status_code in (200, 206, 304)
            and (asked := request.args.get('v'))
        ):
            filename = (request.view_args or {}).get('filename', '')
            if is_versioned(filename) and asked == static_version(folder, filename):
                response.headers['Cache-Control'] = CACHE_CONTROL
        return response

    module_urls: dict[str, dict[str, str]] = {}

    def versioned_modules(prefix: str) -> dict[str, str]:
        """Every module's plain URL and its versioned one. Kept outside debug, like the url_for cache."""
        if app.debug:
            graph.refresh()  # modules change while the app runs
        elif prefix in module_urls:
            return module_urls[prefix]
        urls = {
            prefix + name: f'{prefix}{name}?v={version}'
            for name in graph.static
            if (version := static_version(folder, name))
        }
        if not app.debug:
            module_urls[prefix] = urls
        return urls

    @app.after_request
    def link_modules(response: Response) -> Response:
        if (
            response.status_code not in PAGE_STATUSES
            or response.mimetype != 'text/html'
            or response.direct_passthrough
            or response.is_streamed
            or b'<script type="importmap">' not in response.get_data()
        ):
            return response
        html = response.get_data(as_text=True)
        found = IMPORT_MAP.search(html)
        try:
            page_map = json.loads(found.group(1)) if found else None
        except ValueError:
            page_map = None
        if found is None or not isinstance(page_map, dict):
            return response
        prefix = request.script_root + (app.static_url_path or '/static') + '/'
        urls = versioned_modules(prefix)
        loaded = [url for tag in MODULE_SCRIPT.findall(html) for url in SRC.findall(tag)] + INLINE_IMPORT.findall(html)
        mapped, preloaded = graph.reach(
            frozenset(url.split('?', 1)[0][len(prefix) :] for url in loaded if url.startswith(prefix))
        )
        page_map['imports'] = {
            **{prefix + name: url for name in mapped if (url := urls.get(prefix + name))},
            **page_map.get('imports', {}),
        }
        links = ''.join(
            f'<link rel="modulepreload" href="{url}">' for name in preloaded if (url := urls.get(prefix + name))
        )
        block = '<script type="importmap">' + json.dumps(page_map).replace('<', '\\u003c') + '</script>'
        response.set_data(html[: found.start()] + block + links + html[found.end() :])
        return response
