"""A game system's tables (backgrounds, traits, the bestiary, the Warden's generators...): JSON files in its package.

    rules.content.load('traits')        # the parsed table, read once per process
    rules.content.path('monsters')      # its file
    rules.content.folder / 'generators' # the folder itself, for tables kept as a set of files

A table is named in the system's `tables` ({'traits': 'traits.json'}); an unnamed one is looked up as
'<name>.json'. Plain Python, like the rest of the engine.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


@lru_cache(maxsize=64)
def _text(path: str, mtime: int) -> str:
    with open(path, encoding='utf-8') as file:
        return file.read()


_REQUIRED = object()


class Content:
    def __init__(self, folder: str | Path | None, tables: dict[str, str] | None) -> None:
        self.folder = Path(folder) if folder else None
        self.tables = tables or {}

    def path(self, name: str) -> Path:
        """The file of the table with this name. KeyError for a system without content."""
        if self.folder is None:
            raise KeyError(name)
        return self.folder / self.tables.get(name, f'{name}.json')

    def subfolder(self, name: str) -> Path:
        """A folder of tables kept as a set of files ('generators'). KeyError for a system without content."""
        if self.folder is None:
            raise KeyError(name)
        return self.folder / name

    def has(self, name: str) -> bool:
        return self.folder is not None and self.path(name).is_file()

    def load(self, name: str, default: Any = _REQUIRED) -> Any:
        """The table, parsed: a fresh copy each call, so a caller may change it. The file's text is cached per
        modification time, so an edited file is read again.

        A table a system may not have (omens, scars, the Marketplace...) is read with a default: a system that
        doesn't ship it gets that ({} or []) instead of an error, so a new system can start with no tables."""
        if default is not _REQUIRED and not self.has(name):
            return json.loads(json.dumps(default))
        path = self.path(name)
        return json.loads(_text(str(path), path.stat().st_mtime_ns))
