"""Column types that read old values safely."""

import re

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
