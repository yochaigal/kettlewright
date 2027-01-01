"""A game system's tables (backgrounds, traits, the bestiary, the Warden's generators...): JSON files in its package.

    rules.content.read('scars')         # the parsed table, the same for everyone who reads it
    rules.content.load('traits')        # a copy of its own, for whoever changes it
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
def _table(path: str, changed: int) -> Any:
    """The table in this file, parsed once: shared by everyone who reads it."""
    with open(path, encoding='utf-8') as file:
        return json.load(file)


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

    def read(self, name: str, default: Any = _REQUIRED) -> Any:
        """The table, parsed once and shared by everyone who reads it: never change it, nor anything in it (load()
        gives a copy). An edited file is read again.

        A table a system may not have (omens, scars, the Marketplace...) is read with a default: a system that
        doesn't ship it gets that ({} or []) instead of an error, so a new system can start with no tables."""
        if default is not _REQUIRED and not self.has(name):
            return default
        path = self.path(name)
        return _table(str(path), path.stat().st_mtime_ns)

    def load(self, name: str, default: Any = _REQUIRED) -> Any:
        """The table as read() has it, parsed again for each caller, who may change it."""
        if default is not _REQUIRED and not self.has(name):
            return default
        with open(self.path(name), encoding='utf-8') as file:
            return json.load(file)
