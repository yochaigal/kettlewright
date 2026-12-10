"""Column types that read old values safely, and typed views of the JSON kept in text columns."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Generic, TypedDict, TypeVar, overload

from sqlalchemy.types import Integer, TypeDecorator

_LEADING_NUMBER = re.compile(r'\s*(-?\d+)')


def lenient_int(value):
    """A count as an int: 50, '50', ' 50 ', '50 gp' -> 50; '', 'none' or anything else without a number -> 0.
    None stays None."""
    if value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    match = _LEADING_NUMBER.match(str(value))
    return int(match.group(1)) if match else 0


class LenientInteger(TypeDecorator):
    """An Integer column that always reads and writes an int (#600).

    SQLite keeps text it cannot convert in an INTEGER column, so older code that saved a form's text there left
    values like '' or '50gp' behind, and counting with them failed. They now read as numbers, and are written as
    numbers from here on.
    """

    impl = Integer
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return lenient_int(value)

    def process_result_value(self, value, dialect):
        return lenient_int(value)


# ----- JSON in text columns -----
# items, containers, system_choices and the like are JSON text. Their typed views read them as Python values (an
# empty list or dict when the text is missing or broken) and write them back as JSON. Code moves to them a module
# at a time; json.loads(character.items) still works.

JSONObject = dict[str, Any]


class Item(TypedDict, total=False):
    """An inventory item: Character.items, Companion.items, Party.items."""

    id: int
    name: str
    tags: list[str]
    location: int  # The container's id; 0 is the main inventory.
    uses: int
    max_uses: int
    charges: int
    max_charges: int
    description: str
    armor_active: bool


class Container(TypedDict, total=False):
    """A container items go in: Character.containers, Companion.containers, Party.containers."""

    id: int
    name: str
    slots: int
    location: int
    mount: Any
    carried_by: str
    load: int
    on_the_ground: bool


def json_list(text: str | None) -> list[JSONObject]:
    """A stored JSON list of objects (items, containers): [] when it isn't one, and without entries that aren't
    objects (#600)."""
    try:
        data = json.loads(text or '[]')
    except (TypeError, ValueError):
        return []
    return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []


def json_dict(text: str | None) -> JSONObject:
    """A stored JSON object: {} when it isn't one."""
    try:
        data = json.loads(text or '{}')
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


T = TypeVar('T')


class JSONText(Generic[T]):
    """A typed view of a JSON text column: `item_list = JSONText[list[Item]]('items', json_list)`.

    Reading parses the column with `read`; assigning writes it back as JSON. The value read is a fresh copy, so
    change it and assign it back to save the change.
    """

    def __init__(self, column: str, read: Callable[[str | None], Any], sort_keys: bool = False) -> None:
        self.column = column
        self.read = read
        self.sort_keys = sort_keys

    @overload
    def __get__(self, obj: None, owner: type) -> JSONText[T]: ...
    @overload
    def __get__(self, obj: object, owner: type) -> T: ...
    def __get__(self, obj: object | None, owner: type) -> JSONText[T] | T:
        if obj is None:
            return self
        return self.read(getattr(obj, self.column))

    def __set__(self, obj: object, value: T) -> None:
        setattr(obj, self.column, json.dumps(value, sort_keys=self.sort_keys))
