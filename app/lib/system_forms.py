"""Character forms for a game system (kettlewright, #487).

app/forms.py declares Cairn's stat fields one by one, with their own labels and validators. The instance's system's
other stats (and conditions) get generated fields: with_system_stats(form_class) is the form class with an
IntegerField for each stat and its maximum, and a BooleanField for each condition, that the class doesn't declare.
The stats and conditions a form saves come from the same system (stat_fields, condition_fields).
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from wtforms import BooleanField, IntegerField
from wtforms.validators import InputRequired, NumberRange

from kettlewright import system

if TYPE_CHECKING:
    from kettlewright.core import GameSystem


def stat_fields() -> list[str]:
    """Every stat field and its maximum, in the sheet's order: strength_max, strength, ... hp_max, hp. A stat without a
    maximum of its own (Stat.has_max) has no _max field."""
    return [
        field
        for stat in system().sheet_stats
        for field in ((stat.key + '_max', stat.key) if stat.has_max else (stat.key,))
    ]


def condition_fields() -> list[str]:
    return list(system().condition_keys)


_FORMS: dict[Any, Any] = {}


def with_system_stats(form_class: Any) -> Any:
    """form_class, plus fields for the system's stats and conditions that it doesn't declare (made once)."""
    rules = system()
    key = (form_class, rules.key)
    if key not in _FORMS:
        _FORMS[key] = _build(form_class, rules)
    return _FORMS[key]


def _build(form_class: Any, rules: GameSystem) -> Any:
    extra = {}
    for stat in rules.stats:
        fields = (
            ((stat.key, stat.name), (stat.key + '_max', f'{stat.name} Max'))
            if stat.has_max
            else ((stat.key, stat.name),)
        )
        for field, label in fields:
            if not hasattr(form_class, field):
                extra[field] = IntegerField(
                    label, validators=[InputRequired(), NumberRange(stat.minimum, stat.maximum)]
                )
    for condition in rules.conditions:
        if not hasattr(form_class, condition.key):
            extra[condition.key] = BooleanField(condition.label)
    if not extra:
        return form_class
    return type(f'{form_class.__name__}{rules.key.title()}', (form_class,), extra)
