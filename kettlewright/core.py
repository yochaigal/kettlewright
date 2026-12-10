"""The building blocks of a game system: what a character sheet holds, and the rules that read it.

A system is declared as data (its stats, conditions and their effects, inventory, armor, saves, item tags and
Warden rolls), and the engine applies the same generic rules to that data on the server (here) and in the
browser (static/kettlewright.js, from GameSystem.manifest()). A system with a rule the data can't say
overrides the method here and, for pages, registers the same rule in JavaScript (see docs/game-systems.md).

Plain Python, with no Flask, database or translation import, so a system can be read, tested and reused
on its own. Labels are English msgids: the app translates them where it shows them.
"""

import random
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from kettlewright.content import Content

# What an active condition does (Condition.effects). Generic, so the server and the browser can apply them.
ZERO_HP = 'zero_hp'  # HP counts as 0 while it lasts (Cairn: Panicked).
NO_RECOVERY = 'no_recovery'  # Rest restores nothing (Cairn: Deprived).
WEAK_ATTACKS = 'weak_attacks'  # Attacks roll the system's weak die instead of the weapon's (Cairn: Panicked, d4).
OUT_OF_PLAY = 'out_of_play'  # The character no longer acts: no rest, no camp (Cairn: Dead).
EFFECTS = (ZERO_HP, NO_RECOVERY, WEAK_ATTACKS, OUT_OF_PLAY)

# An inventory entry (an item or a container) as the records keep it: JSON, {'name': ..., 'tags': [...], ...}.
Item = Mapping[str, Any]
# A record's stats by key, {'strength': 12, 'hp': 3, 'hp_max': 6}; a value may be missing or None.
Values = Mapping[str, Any]


class Rng(Protocol):
    """Where dice come from: the random module, or a seeded random.Random in tests."""

    def randint(self, a: int, b: int) -> int: ...


def N_(text: str) -> str:
    """Marks an English msgid for extraction; the app translates it where it shows it."""
    return text


def _number(value: Any) -> int | None:
    """A stored count as an int ('10' -> 10), or None when it isn't one ('', None)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# How the app words a rule's outcome, unless a system words it its own way (GameSystem.wording). Message IDs.
WORDING = {
    'rest_blocked': N_('No HP recovered: %(names)s.'),  # Rest, for characters a condition keeps from recovering.
    'camp_blocked': N_('Fatigue kept: %(names)s.'),  # Make Camp, for the same characters.
    'save': N_('%(stat)s save'),  # A save's name on the sheet and in the roll history.
    'roll_save': N_('Roll a %(stat)s save'),  # Its button's title.
}

# The app's features a system may have (GameSystem.features). Without one, its pages and buttons are hidden.
MARKETPLACE = 'marketplace'  # Buying gear from the system's price list (its 'marketplace' table).
MAKE_CAMP = 'make_camp'  # A party's Make Camp procedure: rest, rations, Fatigue.
DUNGEON_TURNS = 'dungeon_turns'  # A party's dungeon procedure: turns, torches, encounter checks.
WILDERNESS = 'wilderness'  # A party's wilderness procedure: watches, travel, encounter checks.
BAREBONES = 'barebones'  # A second way to create a character, from gear packages (Cairn's Barebones).
FEATURES = (MARKETPLACE, MAKE_CAMP, DUNGEON_TURNS, WILDERNESS, BAREBONES)


@dataclass(frozen=True)
class Stat:
    """A number with a current and a maximum value on the sheet, like HP or an attribute.

    key is the sheet's field (and key + '_max' its maximum); abbr is its short label (e.g. 'STR'); save is
    whether it can be rolled against as a save; roll is the dice for a new character, (count, faces).
    minimum and maximum bound its value (a modifier may run from -3 to +3); has_max is whether it has a
    maximum of its own on the sheet (HP and Cairn's attributes do; a modifier doesn't).
    """

    key: str
    abbr: str
    name: str
    save: bool = False
    roll: tuple[int, int] | None = None
    minimum: int = 0
    maximum: int = 99
    has_max: bool = True

    @property
    def dice(self) -> str:
        """The creation dice as written on a sheet: '3d6', or 'd6' for one die."""
        if not self.roll:
            return ''
        count, faces = self.roll
        return f"{count if count > 1 else ''}d{faces}"


@dataclass(frozen=True)
class Condition:
    """An on/off state of a character, like Deprived, and what it does while active (EFFECTS)."""

    key: str
    label: str
    effects: frozenset = frozenset()


@dataclass(frozen=True)
class Threshold:
    """A condition that comes on when a stat reaches a value: Down at 0 HP and Dead below it.

    at_most / at_least: the value at or past which it comes on (one of them). It only switches the condition on:
    the player switches it off, as the rules say when.
    """

    stat: str
    condition: str
    at_most: int | None = None
    at_least: int | None = None

    def reached(self, value: int | None) -> bool:
        if value is None:
            return False
        return (self.at_most is not None and value <= self.at_most) or (
            self.at_least is not None and value >= self.at_least
        )


@dataclass(frozen=True)
class Choice:
    """A choice made when a character is created, kept on it: a class or an ancestry. options: ((key, label),
    ...). new_character reads the choices made; the sheet shows them."""

    key: str
    label: str
    options: tuple = ()

    def option(self, key: str | None) -> str | None:
        """A valid option's key, or None."""
        return key if any(option == key for option, _label in self.options) else None

    def option_label(self, key: str | None) -> str | None:
        return next((label for option, label in self.options if option == key), None)


@dataclass(frozen=True)
class Attack:
    """An attack roll before the weapon's damage: the die plus a stat's modifier, against the target's armor.

    stat: the stat it adds; by_tag: a weapon's tag that changes it (('ranged', 'dexterity'),); best_by_tag: a tag that
    lets the better of some stats count (('finesse', ('strength', 'dexterity')),).
    """

    die: int = 20
    stat: str = 'strength'
    by_tag: tuple = ()
    best_by_tag: tuple = ()


@dataclass(frozen=True)
class Advancement:
    """Levels: when the xp stat reaches its maximum, the character can level up: level + 1, XP back to 0 and its new
    maximum per_level × the new level; max HP gains a die (hp_die faces, or the one hp_dice names for the option of the
    creation choice hp_choice) plus hp_stat's modifier, at least 1."""

    level: str = 'level'
    xp: str = 'xp'
    per_level: int = 10
    max_level: int | None = None
    hp_die: int | None = None
    hp_choice: str | None = None
    hp_dice: tuple = ()
    hp_stat: str | None = None


@dataclass(frozen=True)
class SheetList:
    """A list on the sheet that the rules use: spells, talents, class features. Each entry has a name and a note;
    with uses, uses left of a maximum; with check_stats, a check against one of them (the entry says which) to use it,
    at check_target or the sheet's difficulty; with lose_on_failure, a failed check loses the entry until a rest."""

    key: str
    label: str
    uses: bool = False
    check_stats: tuple = ()
    check_target: int | None = None
    lose_on_failure: bool = False


@dataclass(frozen=True)
class Rest:
    """What resting does. heal: the dice it restores HP with, (count, faces), plus heal_stat's modifier (None: all HP,
    Cairn); clears: conditions it switches off; restores: whether spent entries of the sheet's lists (spells cast,
    uses) come back."""

    heal: tuple | None = None
    heal_stat: str | None = None
    clears: tuple = ()
    restores: bool = True


@dataclass(frozen=True)
class Procedure:
    """A procedure of the system's, on the party page for the Warden: rolls made together at a moment of play, like
    a dawn's or a journey's. rolls: keys of the system's warden_rolls; each goes to the party's roll history."""

    key: str
    label: str
    summary: str = ''
    rolls: tuple = ()
    icon: str = 'fa-dice'  # A Font Awesome icon for its tile.


@dataclass(frozen=True)
class Inventory:
    """How a character carries things: one main inventory of slots, and how much room an item takes."""

    main_slots: int = 10
    # Item tags that change an item's size, in order of precedence: a tag of size 0 takes no slot.
    sizes: tuple = ()
    # Coins worth at least this much take a slot of the main inventory (None: coins never do).
    gold_slot_from: int | None = None
    # Whether a full main inventory makes HP count as 0.
    full_means_zero_hp: bool = False
    # A capacity that depends on a stat, (stat, plus): ('strength', 8) is Strength + 8 slots (None: main_slots).
    capacity_from: tuple | None = None
    # Over capacity, tests of these stats are harder: ((stat, more), ...), e.g. (('strength', 2), ('speed', 2)).
    overload_penalty: tuple = ()
    # The smallest capacity from a stat: the STR score or 10, whichever is higher (0: none).
    capacity_minimum: int = 0
    # Coins by the bag: after coins_free, each coins_per_slot coins (or part of them) take a slot (say, the
    # first 100 free, then 1 per 100). None: gold_slot_from's one slot (Cairn).
    coins_per_slot: int | None = None
    coins_free: int = 0

    @property
    def free_tags(self) -> tuple[str, ...]:
        """The tags of items that take no slot ('petty' in Cairn)."""
        return tuple(tag for tag, size in self.sizes if size == 0)

    def item_size(self, item: Item) -> int:
        if item.get('coin_slots') is not None:  # The app's stand-in for coins: the slots they take (coin_slots).
            return item['coin_slots']
        raw = item.get('tags')
        tags: list[str] = raw if isinstance(raw, list) else []
        for tag, size in self.sizes:
            if tag in tags:
                return size
        return 1

    def coin_slots(self, gold: object) -> int:
        """The slots coins take: one from gold_slot_from (Cairn), or one per coins_per_slot after coins_free."""
        coins = _number(gold) or 0  # A count saved as text by older code still counts (#600).
        if self.coins_per_slot:
            return -(-max(0, coins - self.coins_free) // self.coins_per_slot)
        return 1 if self.gold_slot_from is not None and coins >= self.gold_slot_from else 0

    def coins_take_a_slot(self, gold: object) -> bool:
        return self.coin_slots(gold) > 0

    def occupied_main_slots(self, items: Iterable[Any], gold: object = 0) -> int:
        """Slots used in the main inventory (location 0), coins included."""
        return self.coin_slots(gold) + sum(
            self.item_size(item) for item in items if isinstance(item, dict) and _number(item.get('location')) == 0
        )

    def main_capacity(self, containers: Iterable[Any], stats: Values | None = None) -> int:
        """The main inventory's size: from a stat (capacity_from, with the record's stats as {key: value}), else its
        container's slots, else the system's default."""
        if self.capacity_from and stats is not None:
            stat, plus = self.capacity_from
            return max(0, self.capacity_minimum, (stats.get(stat) or 0) + plus)
        for container in containers:
            if isinstance(container, dict) and _number(container.get('id')) == 0:
                slots = _number(container.get('slots'))  # Blank slots in an old record: the default (#600).
                return self.main_slots if slots is None else slots
        return self.main_slots

    def default_containers(self) -> list[dict[str, Any]]:
        return [{'name': 'Main', 'slots': self.main_slots, 'id': 0}]


@dataclass(frozen=True)
class Armor:
    """Armor from items carried in the main inventory: the values of their armor tags, up to a maximum.

    Items named in needs_activating give armor only once activated (their armor_active flag); any other armor
    item counts unless switched off the same way.
    """

    tags: tuple = ()  # (('1 Armor', 1), ...)
    maximum: int | None = None
    needs_activating: tuple = ()  # Item names: ('Sloth-Tarp',) in Cairn.
    bonus_tag: str | None = None  # A tag that marks an item's armor as a bonus, shown '+1 Armor' ('bonus defense').
    shown: tuple = ()  # How a total is shown, when not as a number: ((1, '-d2'), (2, '-d4'), ...).
    # Armor as a class (AC): base, plus the modifier of base_stat; armor worn replaces the base
    # ((tag, value, adds the stat's modifier), the best one counts), and the tags above add to it (a shield's +2).
    # None: the tags' sum, up to maximum (Cairn).
    base: int | None = None
    base_stat: str | None = None
    sets: tuple = ()

    @property
    def tag_names(self) -> tuple[str, ...]:
        return tuple(tag for tag, _ in self.tags)

    def is_active(self, item: Item) -> bool:
        """Whether an item's armor counts: switched on, or not one that needs activating."""
        return item.get('armor_active', item.get('name') not in self.needs_activating)

    def label(self, value: int) -> str:
        """An armor total as the sheet shows it: '-d4' for a system that says so (shown), else the number."""
        return next((text for total, text in self.shown if total == value), str(value))

    def item_armor(self, item: Item) -> int:
        if not self.is_active(item) or item.get('location') != 0:
            return 0
        tags = item.get('tags') or []
        return sum(value for tag, value in self.tags if tag in tags)

    def worn(self, items: Iterable[Item]) -> tuple[int, bool] | None:
        """The best armor worn that sets the base (sets), as (value, adds the stat's modifier), or None."""
        found = [
            (value, adds)
            for item in items
            if self.is_active(item) and item.get('location') == 0
            for tag, value, adds in self.sets
            if tag in (item.get('tags') or [])
        ]
        return max(found, default=None)


@dataclass(frozen=True)
class WardenRoll:
    """A roll the Warden makes from the system's rules, like Cairn's Reaction Roll.

    dice: the faces of each die, e.g. (6, 6); notation: how the rules write it ('2d6'); outcomes: the total's
    meaning, as (highest total, label) in ascending order (empty: the total alone).
    """

    key: str
    label: str
    dice: tuple
    notation: str = ''
    outcomes: tuple = ()

    def outcome(self, total: int) -> str | None:
        return next((label for highest, label in self.outcomes if total <= highest), None)


@dataclass(frozen=True)
class GameSystem:
    """A game system: what a character sheet holds and the rules that read it.

    A system subclasses this and fills in its data. The rules below read that data; a system overrides one
    only when its rule can't be said as data. The defaults are the plainest reading of each rule.
    """

    key: str
    name: str
    hit_points: Stat
    attributes: tuple = ()
    conditions: tuple = ()
    inventory: Inventory = field(default_factory=Inventory)
    armor: Armor = field(default_factory=Armor)
    save_die: int = 20
    save_under: bool = True  # A save succeeds rolling at most the stat (False: at least the stat).
    # A test against a difficulty: the die plus the stat must reach it (say, d20 + ability >= DR 12).
    # None: the stat is the target (save_under). save_targets: the difficulties the sheet offers to choose from.
    save_target: int | None = None
    save_targets: tuple = ()
    difficulty_name: str = N_('DR')  # What the rules call it: 'DR', 'DC'...
    # A test adds a stat's modifier, read from its score: ((highest score, modifier), ...) in ascending order
    # (say, 3 is -4 ... 18 is +4). Empty: the stat itself (when stats are modifiers).
    score_modifiers: tuple = ()
    # Choices that shape a new character and stay on it (Choice: an ancestry and a class), offered by the
    # plain creation page and given to new_character as {choice key: option key}. Empty: none.
    creation_choices: tuple = ()
    # Money: its name on the sheet (an English msgid); kept in the record's gold.
    currency: str = N_('Gold')
    # Armor's name on the sheet: 'Armor' (Cairn), 'AC'...
    armor_name: str = N_('Armor')
    # The app's features this system has (FEATURES): Cairn's procedures, the Marketplace...
    features: frozenset = frozenset()
    weak_die: int | None = None  # The die attacks roll under WEAK_ATTACKS (4 in Cairn).
    # The item vocabulary: groups of tags of which an item has at most one ('bulky' or 'petty'...), then the rest.
    item_tag_groups: tuple = ()
    item_tags: tuple = ()
    # The sheet's text sections, in order, as (field, label): ('bonds', 'Bonds')...
    sheet_sections: tuple = ()
    # The name of the item that marks Fatigue in an inventory (it takes a slot), or None without Fatigue.
    fatigue: str | None = None
    warden_rolls: tuple = ()
    # Attacks (Attack: a roll to hit before damage), levels (Advancement) and the sheet's lists (SheetList). None or
    # empty: a weapon rolls its damage, no levels, no lists.
    attack: Attack | None = None
    advancement: Advancement | None = None
    sheet_lists: tuple = ()
    # What resting does (Rest): all HP back by default.
    rest: Rest = field(default_factory=Rest)
    # Conditions that come on when a stat reaches a value (Threshold), and the system's own procedures (Procedure).
    thresholds: tuple = ()
    procedures: tuple = ()
    # The system's own words for rule outcomes (WORDING's keys), as English message IDs.
    wording: dict = field(default_factory=dict)
    # Where the system's own files are: its tables (content/), templates (templates/) and scripts (static/).
    home: str | None = None
    # The system's tables, by name: file names under its content/ folder.
    tables: dict = field(default_factory=dict)
    # The module of the system's web parts (its creation pages...): its init_app(app) is called by kettlewright.web.
    web: str | None = None

    # Stats, in the order the sheet shows them.

    @property
    def attribute_keys(self) -> tuple[str, ...]:
        return tuple(attribute.key for attribute in self.attributes)

    @property
    def stats(self) -> tuple[Stat, ...]:
        """HP, then the attributes."""
        return (self.hit_points, *self.attributes)

    @property
    def sheet_stats(self) -> tuple[Stat, ...]:
        """The attributes, then HP: the order of the printed character sheet and its exports."""
        return (*self.attributes, self.hit_points)

    @property
    def stat_keys(self) -> tuple[str, ...]:
        return tuple(stat.key for stat in self.stats)

    @property
    def save_keys(self) -> tuple[str, ...]:
        return tuple(attribute.key for attribute in self.attributes if attribute.save)

    @property
    def condition_keys(self) -> tuple[str, ...]:
        return tuple(condition.key for condition in self.conditions)

    def stat(self, key: str | None) -> Stat | None:
        return next((stat for stat in self.stats if stat.key == key), None)

    def known_stat(self, key: str) -> Stat:
        """The stat of this key; KeyError for one the system doesn't have."""
        stat = self.stat(key)
        if stat is None:
            raise KeyError(key)
        return stat

    def abbr(self, key: str) -> str:
        """'strength' -> 'STR'."""
        return self.known_stat(key).abbr

    def condition(self, key: str) -> Condition | None:
        return next((condition for condition in self.conditions if condition.key == key), None)

    def conditions_with(self, effect: str) -> tuple[str, ...]:
        """The keys of the conditions that have this effect: ('panicked',) for ZERO_HP in Cairn."""
        return tuple(condition.key for condition in self.conditions if effect in condition.effects)

    def active_conditions(self, record: object) -> tuple[str, ...]:
        """The keys of a record's conditions that are on (record.deprived...): none for a record without them."""
        return tuple(key for key in self.condition_keys if getattr(record, key, False))

    def has_effect(self, conditions: Collection[str], effect: str) -> bool:
        """Whether any of these active conditions (keys) has this effect."""
        return any(key in conditions for key in self.conditions_with(effect))

    # Character creation.

    def creation_dice(self, key: str) -> tuple[int, int] | None:
        """(count, faces) to roll this stat for a new character."""
        return self.known_stat(key).roll

    def roll_stat(self, key: str, rng: Rng = random) -> int:
        dice = self.creation_dice(key)
        if dice is None:
            raise ValueError(f'{key} has no creation dice')
        count, faces = dice
        return sum(rng.randint(1, faces) for _ in range(count))

    @property
    def content(self) -> Content:
        """The system's tables: content.load('traits'), content.path('traits')."""
        return Content(Path(self.home) / 'content' if self.home else None, self.tables)

    def content_path(self, name: str) -> Path:
        """The file of the system's table of this name."""
        return self.content.path(name)

    # Rules.

    @property
    def armor_max(self) -> int | None:
        return self.armor.maximum

    def save_succeeds(self, roll: int, score: int) -> bool:
        """Roll under (or over, with save_under False) the stat's current value."""
        return roll <= score if self.save_under else roll >= score

    def item_armor(self, item: Item) -> int:
        return self.armor.item_armor(item)

    def armor_value(self, items: Collection[Item], base: int | None = 0, stats: Values | None = None) -> int:
        """Armor from the items (plus a creature's own, base), up to the system's maximum. A system with an armor
        class (Armor.base): the armor worn or the base, plus the modifier of its stat (stats: {key: value}), plus the
        other armor tags."""
        bonus = (base or 0) + sum(self.item_armor(item) for item in items)
        if self.armor.base is None:
            return bonus if self.armor.maximum is None else min(self.armor.maximum, bonus)
        value, adds = self.armor.worn(items) or (self.armor.base, True)
        stat = self.armor.base_stat
        modifier = self.stat_modifier(stat, (stats or {}).get(stat)) if adds and stat and stats else 0
        return value + modifier + bonus

    def attack_stat(self, item: Item | None, values: Values | None = None) -> str | None:
        """The stat an attack with this item adds (Attack): by its tags, or the better of some, else the attack's."""
        if self.attack is None:
            return None
        tags = (item or {}).get('tags') or []
        for tag, stats in self.attack.best_by_tag:
            if tag in tags:
                return max(stats, key=lambda key: self.stat_modifier(key, (values or {}).get(key)))
        return next((stat for tag, stat in self.attack.by_tag if tag in tags), self.attack.stat)

    def attack_bonus(self, item: Item | None, values: Values | None) -> int:
        stat = self.attack_stat(item, values)
        return self.stat_modifier(stat, (values or {}).get(stat)) if stat else 0

    def can_level_up(self, values: Values) -> bool:
        """Whether these stats ({key: value}) are ready for a new level (Advancement)."""
        rules = self.advancement
        if rules is None:
            return False
        level, xp, needed = values.get(rules.level) or 0, values.get(rules.xp) or 0, values.get(rules.xp + '_max')
        return needed is not None and xp >= needed and (rules.max_level is None or level < rules.max_level)

    def level_up(
        self, values: Values, choices: Mapping[str, str] | None = None, rng: Rng = random
    ) -> tuple[dict[str, int], dict[str, int] | None]:
        """A new level's changes, {stat: value}, and what was rolled: ({...}, {'die', 'rolled', 'gain'})."""
        rules = self.advancement
        if rules is None:
            raise ValueError(f'{self.key} has no advancement rules')
        level = (values.get(rules.level) or 0) + 1
        changes = {rules.level: level, rules.xp: 0, rules.xp + '_max': rules.per_level * level}
        die = (
            dict(rules.hp_dice).get((choices or {}).get(rules.hp_choice), rules.hp_die)
            if rules.hp_choice
            else rules.hp_die
        )
        roll = None
        if die:
            rolled = rng.randint(1, die)
            modifier = self.stat_modifier(rules.hp_stat, values.get(rules.hp_stat)) if rules.hp_stat else 0
            gain = max(1, rolled + modifier)
            changes['hp_max'] = (values.get('hp_max') or 0) + gain
            changes['hp'] = (values.get('hp') or 0) + gain
            roll = {'die': die, 'rolled': rolled, 'gain': gain}
        return changes, roll

    def sheet_list(self, key: str) -> SheetList | None:
        return next((entry for entry in self.sheet_lists if entry.key == key), None)

    def rested(self, values: Values, conditions: Collection[str], rng: Rng = random) -> dict[str, Any]:
        """What a rest changes, for a record with these stats and active conditions: {'hp': new HP, 'healed': the
        dice rolled or None, 'clears': conditions switched off}. Nothing while a condition keeps it from recovering."""
        if not self.can_recover(conditions):
            return {'hp': values.get('hp'), 'healed': None, 'clears': ()}
        hp, top = values.get('hp') or 0, values.get('hp_max') or 0
        rolled = None
        if self.rest.heal:
            count, faces = self.rest.heal
            rolled = [rng.randint(1, faces) for _ in range(count)]
            gain = sum(rolled) + (
                self.stat_modifier(self.rest.heal_stat, values.get(self.rest.heal_stat)) if self.rest.heal_stat else 0
            )
            hp = min(top, hp + max(1, gain))
        else:
            hp = max(hp, top)
        return {'hp': hp, 'healed': rolled, 'clears': tuple(key for key in self.rest.clears if key in conditions)}

    def can_recover(self, conditions: Collection[str]) -> bool:
        """Whether rest restores HP for a character with these active conditions."""
        return not self.has_effect(conditions, NO_RECOVERY)

    def effective_hp(
        self, hp: int | None, occupied_main_slots: int, conditions: Collection[str], capacity: int | None = None
    ) -> int | None:
        """The HP that counts right now: 0 with a full inventory (if the system says so) or a ZERO_HP condition.
        capacity: the record's main inventory size, when it isn't the system's default."""
        full = occupied_main_slots >= (self.inventory.main_slots if capacity is None else capacity)
        if self.inventory.full_means_zero_hp and full:
            return 0
        return 0 if self.has_effect(conditions, ZERO_HP) else hp

    def attack_die(self, conditions: Collection[str]) -> int | None:
        """The die an attack rolls instead of the weapon's under these conditions, or None for the weapon's."""
        return self.weak_die if self.weak_die and self.has_effect(conditions, WEAK_ATTACKS) else None

    def has_section(self, field: str) -> bool:
        """Whether the sheet has this text section (sheet_sections): 'omens', 'bonds', 'scars'..."""
        return any(key == field for key, _label in self.sheet_sections)

    def conditions_reached(self, values: Values) -> tuple[str, ...]:
        """The conditions these stat values switch on ({key: value} -> ('down',)), in the system's order. A
        system whose rule isn't a threshold (a condition from two stats...) overrides this."""
        reached = {t.condition for t in self.thresholds if t.reached(values.get(t.stat))}
        return tuple(key for key in self.condition_keys if key in reached)

    def procedure_rolls(self, procedure: Procedure) -> tuple[WardenRoll, ...]:
        """A procedure's Warden rolls, in its order (WardenRoll)."""
        return tuple(roll for key in procedure.rolls if (roll := self.warden_roll(key)) is not None)

    def has(self, feature: str) -> bool:
        """Whether the system has this feature of the app (FEATURES)."""
        return feature in self.features

    def stat_bounds(self, key: str, maximum: int | None = None) -> tuple[int, int]:
        """The values a stat may take: (lowest, highest). The current value of a stat with a maximum of its own
        stays within it (maximum: the record's)."""
        stat = self.known_stat(key)
        highest = stat.maximum if not stat.has_max or maximum is None else min(stat.maximum, maximum)
        return stat.minimum, highest

    def capacity(self, containers: Iterable[Any], stats: Values | None = None) -> int:
        """The main inventory's size for a record with these containers and stats ({key: value})."""
        return self.inventory.main_capacity(containers, stats)

    def test_target(self, key: str, overloaded: bool = False, target: int | None = None) -> int | None:
        """What a save or test of this stat must reach: the chosen difficulty (or the system's), made harder for
        an overloaded character (Inventory.overload_penalty). None for a system whose target is the stat."""
        if self.save_target is None:
            return None
        target = self.save_target if target is None else target
        return target + (dict(self.inventory.overload_penalty).get(key, 0) if overloaded else 0)

    def stat_modifier(self, key: str | None, score: int | None) -> int:
        """What a stat adds to a roll: its modifier from score_modifiers, or the stat itself."""
        if score is None:
            return 0
        if not self.score_modifiers:
            return score
        return next(
            (modifier for highest, modifier in self.score_modifiers if score <= highest), self.score_modifiers[-1][1]
        )

    def test_succeeds(self, roll: int, score: int, target: int | None = None) -> bool:
        """A save or test: against a difficulty (save_target: die + stat >= target), else save_succeeds."""
        if self.save_target is not None:
            return roll + score >= (self.save_target if target is None else target)
        return self.save_succeeds(roll, score)

    def armor_label(self, value: int) -> str:
        return self.armor.label(value)

    def choices_made(self, values: Mapping[str, Any] | None) -> dict[str, str]:
        """The valid creation choices in values ({'class': 'fighter', 'nonsense': 'x'} -> {'class': 'fighter'})."""
        made = {}
        for choice in self.creation_choices:
            option = choice.option((values or {}).get(choice.key))
            if option is not None:
                made[choice.key] = option
        return made

    def choice_labels(self, made: Mapping[str, str] | None) -> list[str]:
        """The labels of the options chosen, in the system's order: ['Dwarf', 'Fighter']."""
        return [
            label
            for choice in self.creation_choices
            if (label := choice.option_label((made or {}).get(choice.key))) is not None
        ]

    def new_character(self, rng: Rng = random, choices: Mapping[str, str] | None = None) -> dict[str, int]:
        """A new character's stats, {key: value} with key + '_max' for a stat with a maximum: each stat's creation
        dice (a stat without them starts at its minimum, or 1 for HP). A system whose creation reads one stat from
        another (HP = Grit + d8), or the choices made ({'class': 'fighter'}: a hit die), overrides this."""
        values = {}
        for stat in self.stats:
            value = (
                self.roll_stat(stat.key, rng) if stat.roll else max(stat.minimum, 1 if stat is self.hit_points else 0)
            )
            values[stat.key] = value
            if stat.has_max:
                values[stat.key + '_max'] = value
        return values

    def words(self, key: str) -> str:
        """The message ID for a rule's outcome: the system's own, or the app's (WORDING)."""
        return self.wording.get(key, WORDING[key])

    def warden_roll(self, key: str) -> WardenRoll | None:
        return next((roll for roll in self.warden_rolls if roll.key == key), None)

    # The browser's copy.

    def manifest(self) -> dict[str, Any]:
        """The system as data for the browser engine (static/kettlewright.js): everything its rules read.

        Labels are the English msgids; the web layer translates them (kettlewright.web)."""

        def stat(s: Stat, **extra: Any) -> dict[str, Any]:
            return dict(key=s.key, abbr=s.abbr, **extra)

        return dict(
            key=self.key,
            name=self.name,
            hp=stat(
                self.hit_points,
                minimum=self.hit_points.minimum,
                maximum=self.hit_points.maximum,
                has_max=self.hit_points.has_max,
            ),
            attributes=[
                stat(s, save=s.save, minimum=s.minimum, maximum=s.maximum, has_max=s.has_max) for s in self.attributes
            ],
            conditions=[dict(key=c.key, label=c.label, effects=sorted(c.effects)) for c in self.conditions],
            inventory=dict(
                main_slots=self.inventory.main_slots,
                sizes=[list(s) for s in self.inventory.sizes],
                gold_slot_from=self.inventory.gold_slot_from,
                full_means_zero_hp=self.inventory.full_means_zero_hp,
                capacity_from=list(self.inventory.capacity_from) if self.inventory.capacity_from else None,
                overload_penalty=[list(p) for p in self.inventory.overload_penalty],
                capacity_minimum=self.inventory.capacity_minimum,
                coins_per_slot=self.inventory.coins_per_slot,
                coins_free=self.inventory.coins_free,
            ),
            armor=dict(
                tags=[list(t) for t in self.armor.tags],
                maximum=self.armor.maximum,
                needs_activating=list(self.armor.needs_activating),
                shown=[list(s) for s in self.armor.shown],
                base=self.armor.base,
                base_stat=self.armor.base_stat,
                sets=[list(s) for s in self.armor.sets],
            ),
            score_modifiers=[list(m) for m in self.score_modifiers],
            save=dict(
                die=self.save_die, under=self.save_under, target=self.save_target, targets=list(self.save_targets)
            ),
            features=sorted(self.features),
            creation_choices=[
                dict(key=c.key, label=c.label, options=[list(o) for o in c.options]) for c in self.creation_choices
            ],
            attack=None
            if self.attack is None
            else dict(
                die=self.attack.die,
                stat=self.attack.stat,
                by_tag=[list(t) for t in self.attack.by_tag],
                best_by_tag=[[tag, list(stats)] for tag, stats in self.attack.best_by_tag],
            ),
            weak_die=self.weak_die,
            item_tag_groups=[list(group) for group in self.item_tag_groups],
            item_tags=list(self.item_tags),
            fatigue=self.fatigue,
            warden_rolls=[dict(key=r.key, label=r.label, notation=r.notation) for r in self.warden_rolls],
            thresholds=[
                dict(stat=t.stat, condition=t.condition, at_most=t.at_most, at_least=t.at_least)
                for t in self.thresholds
            ],
        )
