"""Stats from the game system (kettlewright, #487) on a character or companion sheet.

A stat with a column of its own (all of Cairn's: hp, strength, ... and their *_max) is read and written there.
Any other stat a system adds is kept in the sheet's system_stats JSON, so a second system does not need new
columns. The model mixing this in has a system_stats Text column.
"""

import json
import random
from typing import TYPE_CHECKING, Any

from kettlewright import Rng, system


class SystemStats:
    KEEPS_CONDITIONS = True  # A sheet with the system's conditions (Deprived...); companions have none.

    if TYPE_CHECKING:  # The model mixing this in has them.
        system_stats: Any
        __table__: Any

        def restore_lists(self) -> None: ...

    def _extra_stat_name(self, name: str) -> bool:
        """Whether name is a stat (or its _max) or condition of the game system without a column of its own."""
        if name.startswith('_') or hasattr(type(self), name):
            return False
        try:
            rules = system()
        except Exception:
            return False
        return name.removesuffix('_max') in rules.stat_keys or name in rules.condition_keys

    def __setattr__(self, name: str, value: Any) -> None:
        """character.luck = 5 is kept in system_stats, like a column would keep it."""
        if self._extra_stat_name(name):
            self.set_stat(name, value)
        else:
            super().__setattr__(name, value)

    def __getattr__(self, name: str) -> Any:
        """character.luck, character['luck'] in a template: a stat (or its _max, or a condition) of the game system
        that has no column reads from system_stats. Only for names that aren't attributes already."""
        if name.startswith('_') or name == 'system_stats':
            raise AttributeError(name)
        try:
            rules = system()
        except Exception:
            raise AttributeError(name) from None
        base = name.removesuffix('_max')
        if base in rules.stat_keys or name in rules.condition_keys:
            return self._extra_stats().get(name)
        raise AttributeError(name)

    def _extra_stats(self) -> dict[str, Any]:
        try:
            data = json.loads(self.system_stats or '{}')
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def apply_thresholds(self) -> tuple[str, ...]:
        """Switch on the conditions the stats now reach (kettlewright: Down at 0 HP, Dead below it).
        A record without the system's conditions (a companion: KEEPS_CONDITIONS) has none. Returns the ones switched on."""
        if not self.KEEPS_CONDITIONS:
            return ()
        rules = system()
        values = {stat.key: self.get_stat(stat.key) for stat in rules.stats}
        switched = []
        for key in rules.conditions_reached(values):
            if not self.get_stat(key):
                self.set_stat(key, True)
                switched.append(key)
        return tuple(switched)

    def take_rest(self, rng: Rng | None = None) -> dict[str, Any]:
        """Rest by the system's rules (kettlewright: Rest): HP back (all, or a roll), conditions cleared, spent list
        entries restored. Returns what changed ({'hp', 'healed', 'clears'})."""
        rules = system()
        values = {stat.key: self.get_stat(stat.key) for stat in rules.stats}
        values['hp_max'] = self.get_stat('hp_max')
        change = rules.rested(values, rules.active_conditions(self), rng or random.SystemRandom())
        if change['hp'] is not None:
            self.set_stat('hp', change['hp'])
        for key in change['clears']:
            self.set_stat(key, False)
        if rules.rest.restores and rules.can_recover(rules.active_conditions(self)) and hasattr(self, 'restore_lists'):
            self.restore_lists()
        return change

    def has_column(self, field: str) -> bool:
        return field in self.__table__.columns

    def get_stat(self, field: str, default: Any = None) -> Any:
        """A stat's value by its field ('strength', 'strength_max', 'luck'...)."""
        if self.has_column(field):
            value = getattr(self, field)
            return default if value is None else value
        return self._extra_stats().get(field, default)

    def set_stat(self, field: str, value: Any) -> None:
        if self.has_column(field):
            setattr(self, field, value)
            return
        data = self._extra_stats()
        data[field] = value
        super().__setattr__('system_stats', json.dumps(data, sort_keys=True))

    def stat_values(self) -> dict[str, list[Any]]:
        """{field: [current, maximum]} for each of the system's stats, HP first."""
        return {stat.key: [self.get_stat(stat.key), self.get_stat(stat.key + '_max')] for stat in system().stats}
