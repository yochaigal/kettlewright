"""The game system this Kettlewright instance plays: one per instance, chosen before it starts.

The engine's core has no system of its own. The systems live in packages outside it, under system/ at the root of
the repository (system/cairn for Cairn). GAME_SYSTEM, an environment variable (in .env), names the one this
instance plays; without it, the one system/__init__.py names as DEFAULT. On first use the engine imports system.<GAME_SYSTEM>, which registers its
GameSystem. Another system means another GAME_SYSTEM and a restart: everything the instance stores (campaigns,
parties, characters) plays the system it runs.
"""

import importlib
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from kettlewright.core import GameSystem

PACKAGE = 'system'  # The packages of the systems: system/<key>; system/__init__.py names the DEFAULT one.
_state: dict[str, GameSystem | None] = {'system': None}

SystemT = TypeVar('SystemT', bound=GameSystem)


class UnknownGameSystem(LookupError):
    """GAME_SYSTEM names no system in system/ (or its package registered none)."""


def configured_key() -> str:
    """The key GAME_SYSTEM names; the systems package's DEFAULT when it is not set."""
    key = os.environ.get('GAME_SYSTEM') or str(getattr(importlib.import_module(PACKAGE), 'DEFAULT', ''))
    return key.strip().lower()


def available() -> list[str]:
    """The systems an instance can play: the packages in system/."""
    module = importlib.import_module(PACKAGE)
    return sorted(path.parent.name for base in module.__path__ for path in Path(base).glob('*/__init__.py'))


def register(game_system: SystemT) -> SystemT:
    """Called by a system's package when it is imported. The instance plays it if it is the one GAME_SYSTEM names;
    a package imported for something else (its tables, a test) doesn't change the instance's system. Returns it."""
    if game_system.key == configured_key() and _state['system'] is None:
        _state['system'] = game_system
    return game_system


def load() -> GameSystem:
    """Import the package of the system GAME_SYSTEM names, once. UnknownGameSystem if there is no such system."""
    if (loaded := _state['system']) is not None:
        return loaded
    key = configured_key()
    try:
        importlib.import_module(f'{PACKAGE}.{key}')
    except ModuleNotFoundError as error:
        if error.name not in (f'{PACKAGE}.{key}', PACKAGE):
            raise
        raise UnknownGameSystem(
            f"GAME_SYSTEM={key}: no such game system. Available: {', '.join(available())}."
        ) from None
    registered = _state['system']
    if registered is None:
        raise UnknownGameSystem(f"system.{key} registered no game system with the key '{key}'.")
    return registered


def system() -> GameSystem:
    """The game system this instance plays."""
    return _state['system'] or load()


@contextmanager
def use_system(game_system: SystemT) -> Generator[SystemT, None, None]:
    """Play another system for a while (tests, tools); the instance's system again after."""
    before = system()
    _state['system'] = game_system
    try:
        yield game_system
    finally:
        _state['system'] = before
