"""The building blocks of a game system: what a character sheet holds, and the rules that read it.

A system is declared as data (its stats, conditions and their effects, inventory, armor, saves, item tags and
Warden rolls), and the engine applies the same generic rules to that data on the server (here) and in the
browser (static/kettlewright.js, from GameSystem.manifest()). A system with a rule the data can't say
overrides the method here and, for pages, registers the same rule in JavaScript (see docs/game-systems.md).

Plain Python, with no Flask, database or translation import, so a system can be read, tested and reused
on its own. Labels are English msgids: the app translates them where it shows them.
"""
import random
from dataclasses import dataclass, field
from pathlib import Path

from kettlewright.content import Content

# What an active condition does (Condition.effects). Generic, so the server and the browser can apply them.
ZERO_HP = 'zero_hp'            # HP counts as 0 while it lasts (Cairn: Panicked).
NO_RECOVERY = 'no_recovery'    # Rest restores nothing (Cairn: Deprived).
WEAK_ATTACKS = 'weak_attacks'  # Attacks roll the system's weak die instead of the weapon's (Cairn: Panicked, d4).
OUT_OF_PLAY = 'out_of_play'    # The character no longer acts: no rest, no camp (Cairn: Dead).
EFFECTS = (ZERO_HP, NO_RECOVERY, WEAK_ATTACKS, OUT_OF_PLAY)


def N_(text):
    """Marks an English msgid for extraction; the app translates it where it shows it."""
    return text


# How the app words a rule's outcome, unless a system words it its own way (GameSystem.wording). Message IDs.
WORDING = {
    'rest_blocked': N_('No HP recovered: %(names)s.'),       # Rest, for characters a condition keeps from recovering.
    'camp_blocked': N_('Fatigue kept: %(names)s.'),          # Make Camp, for the same characters.
    'save': N_('%(stat)s save'),                             # A save's name on the sheet and in the roll history.
    'roll_save': N_('Roll a %(stat)s save'),                 # Its button's title.
}

# The app's features a system may have (GameSystem.features). Without one, its pages and buttons are hidden.
MARKETPLACE = 'marketplace'      # Buying gear from the system's price list (its 'marketplace' table).
MAKE_CAMP = 'make_camp'          # A party's Make Camp procedure: rest, rations, Fatigue.
DUNGEON_TURNS = 'dungeon_turns'  # A party's dungeon procedure: turns, torches, encounter checks.
WILDERNESS = 'wilderness'        # A party's wilderness procedure: watches, travel, encounter checks.
BAREBONES = 'barebones'          # A second way to create a character, from gear packages (Cairn's Barebones).
FEATURES = (MARKETPLACE, MAKE_CAMP, DUNGEON_TURNS, WILDERNESS, BAREBONES)


@dataclass(frozen=True)
class Stat:
    """A number with a current and a maximum value on the sheet, like HP or an attribute.

    key is the sheet's field (and key + '_max' its maximum); abbr is its short label (e.g. 'STR'); save is
    whether it can be rolled against as a save; roll is the dice for a new character, (count, faces).
    minimum and maximum bound its value (Mörk Borg's abilities run from -3 to +3); has_max is whether it has a
    maximum of its own on the sheet (HP and Cairn's attributes do; a modifier doesn't).
    """
    key: str
    abbr: str
    name: str
    save: bool = False
    roll: tuple | None = None
    minimum: int = 0
    maximum: int = 99
    has_max: bool = True

    @property
    def dice(self):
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
    """A condition that comes on when a stat reaches a value: Mörk Borg's Broken at 0 HP and Dead below it.

    at_most / at_least: the value at or past which it comes on (one of them). It only switches the condition on:
    the player switches it off, as the rules say when.
    """
    stat: str
    condition: str
    at_most: int | None = None
    at_least: int | None = None

    def reached(self, value):
        if value is None:
            return False
        return ((self.at_most is not None and value <= self.at_most)
                or (self.at_least is not None and value >= self.at_least))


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
    # Over capacity, tests of these stats are harder: ((stat, more), ...), e.g. (('strength', 2), ('agility', 2)).
    overload_penalty: tuple = ()

    @property
    def free_tags(self):
        """The tags of items that take no slot ('petty' in Cairn)."""
        return tuple(tag for tag, size in self.sizes if size == 0)

    def item_size(self, item):
        tags = item.get('tags') or []
        for tag, size in self.sizes:
            if tag in tags:
                return size
        return 1

    def coins_take_a_slot(self, gold):
        return self.gold_slot_from is not None and (gold or 0) >= self.gold_slot_from

    def occupied_main_slots(self, items, gold=0):
        """Slots used in the main inventory (location 0), coins included."""
        return (1 if self.coins_take_a_slot(gold) else 0) + sum(
            self.item_size(item) for item in items if item.get('location') == 0)

    def main_capacity(self, containers, stats=None):
        """The main inventory's size: from a stat (capacity_from, with the record's stats as {key: value}), else its
        container's slots, else the system's default."""
        if self.capacity_from and stats is not None:
            stat, plus = self.capacity_from
            return max(0, (stats.get(stat) or 0) + plus)
        for container in containers:
            if container['id'] == 0:
                return int(container['slots'])
        return self.main_slots

    def default_containers(self):
        return [{'name': 'Main', 'slots': self.main_slots, 'id': 0}]


@dataclass(frozen=True)
class Armor:
    """Armor from items carried in the main inventory: the values of their armor tags, up to a maximum.

    Items named in needs_activating give armor only once activated (their armor_active flag); any other armor
    item counts unless switched off the same way.
    """
    tags: tuple = ()               # (('1 Armor', 1), ...)
    maximum: int | None = None
    needs_activating: tuple = ()   # Item names: ('Sloth-Tarp',) in Cairn.
    bonus_tag: str | None = None   # A tag that marks an item's armor as a bonus, shown '+1 Armor' ('bonus defense').
    shown: tuple = ()              # How a total is shown, when not as a number: ((1, '-d2'), (2, '-d4'), ...).

    @property
    def tag_names(self):
        return tuple(tag for tag, _ in self.tags)

    def is_active(self, item):
        """Whether an item's armor counts: switched on, or not one that needs activating."""
        return item.get('armor_active', item.get('name') not in self.needs_activating)

    def label(self, value):
        """An armor total as the sheet shows it: '-d4' for a system that says so (shown), else the number."""
        return next((text for total, text in self.shown if total == value), str(value))

    def item_armor(self, item):
        if not self.is_active(item) or item.get('location') != 0:
            return 0
        tags = item.get('tags') or []
        return sum(value for tag, value in self.tags if tag in tags)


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

    def outcome(self, total):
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
    save_under: bool = True    # A save succeeds rolling at most the stat (False: at least the stat).
    # A test against a difficulty: the die plus the stat must reach it (Mörk Borg: d20 + ability >= DR 12).
    # None: the stat is the target (save_under). save_targets: the difficulties the sheet offers to choose from.
    save_target: int | None = None
    save_targets: tuple = ()
    # Money: its name on the sheet (an English msgid); kept in the record's gold.
    currency: str = N_('Gold')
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
    def attribute_keys(self):
        return tuple(attribute.key for attribute in self.attributes)

    @property
    def stats(self):
        """HP, then the attributes."""
        return (self.hit_points, *self.attributes)

    @property
    def sheet_stats(self):
        """The attributes, then HP: the order of the printed character sheet and its exports."""
        return (*self.attributes, self.hit_points)

    @property
    def stat_keys(self):
        return tuple(stat.key for stat in self.stats)

    @property
    def save_keys(self):
        return tuple(attribute.key for attribute in self.attributes if attribute.save)

    @property
    def condition_keys(self):
        return tuple(condition.key for condition in self.conditions)

    def stat(self, key):
        return next((stat for stat in self.stats if stat.key == key), None)

    def abbr(self, key):
        """'strength' -> 'STR'."""
        return self.stat(key).abbr

    def condition(self, key):
        return next((condition for condition in self.conditions if condition.key == key), None)

    def conditions_with(self, effect):
        """The keys of the conditions that have this effect: ('panicked',) for ZERO_HP in Cairn."""
        return tuple(condition.key for condition in self.conditions if effect in condition.effects)

    def active_conditions(self, record):
        """The keys of a record's conditions that are on (record.deprived...): none for a record without them."""
        return tuple(key for key in self.condition_keys if getattr(record, key, False))

    def has_effect(self, conditions, effect):
        """Whether any of these active conditions (keys) has this effect."""
        return any(key in conditions for key in self.conditions_with(effect))

    # Character creation.

    def creation_dice(self, key):
        """(count, faces) to roll this stat for a new character."""
        return self.stat(key).roll

    def roll_stat(self, key, rng=random):
        count, faces = self.creation_dice(key)
        return sum(rng.randint(1, faces) for _ in range(count))

    @property
    def content(self):
        """The system's tables: content.load('traits'), content.path('traits')."""
        return Content(Path(self.home) / 'content' if self.home else None, self.tables)

    def content_path(self, name):
        """The file of the system's table of this name."""
        return self.content.path(name)

    # Rules.

    @property
    def armor_max(self):
        return self.armor.maximum

    def save_succeeds(self, roll, score):
        """Roll under (or over, with save_under False) the stat's current value."""
        return roll <= score if self.save_under else roll >= score

    def item_armor(self, item):
        return self.armor.item_armor(item)

    def armor_value(self, items, base=0):
        """Armor from the items (plus a creature's own, base), up to the system's maximum."""
        total = (base or 0) + sum(self.item_armor(item) for item in items)
        return total if self.armor.maximum is None else min(self.armor.maximum, total)

    def can_recover(self, conditions):
        """Whether rest restores HP for a character with these active conditions."""
        return not self.has_effect(conditions, NO_RECOVERY)

    def effective_hp(self, hp, occupied_main_slots, conditions, capacity=None):
        """The HP that counts right now: 0 with a full inventory (if the system says so) or a ZERO_HP condition.
        capacity: the record's main inventory size, when it isn't the system's default."""
        full = occupied_main_slots >= (self.inventory.main_slots if capacity is None else capacity)
        if self.inventory.full_means_zero_hp and full:
            return 0
        return 0 if self.has_effect(conditions, ZERO_HP) else hp

    def attack_die(self, conditions):
        """The die an attack rolls instead of the weapon's under these conditions, or None for the weapon's."""
        return self.weak_die if self.weak_die and self.has_effect(conditions, WEAK_ATTACKS) else None

    def has_section(self, field):
        """Whether the sheet has this text section (sheet_sections): 'omens', 'bonds', 'scars'..."""
        return any(key == field for key, _label in self.sheet_sections)

    def conditions_reached(self, values):
        """The conditions these stat values switch on ({key: value} -> ('broken',)), in the system's order. A
        system whose rule isn't a threshold (a condition from two stats...) overrides this."""
        reached = {t.condition for t in self.thresholds if t.reached(values.get(t.stat))}
        return tuple(key for key in self.condition_keys if key in reached)

    def procedure_rolls(self, procedure):
        """A procedure's Warden rolls, in its order (WardenRoll)."""
        return tuple(roll for key in procedure.rolls if (roll := self.warden_roll(key)) is not None)

    def has(self, feature):
        """Whether the system has this feature of the app (FEATURES)."""
        return feature in self.features

    def stat_bounds(self, key, maximum=None):
        """The values a stat may take: (lowest, highest). The current value of a stat with a maximum of its own
        stays within it (maximum: the record's)."""
        stat = self.stat(key)
        highest = stat.maximum if not stat.has_max or maximum is None else min(stat.maximum, maximum)
        return stat.minimum, highest

    def capacity(self, containers, stats=None):
        """The main inventory's size for a record with these containers and stats ({key: value})."""
        return self.inventory.main_capacity(containers, stats)

    def test_target(self, key, overloaded=False, target=None):
        """What a save or test of this stat must reach: the chosen difficulty (or the system's), made harder for
        an overloaded character (Inventory.overload_penalty). None for a system whose target is the stat."""
        if self.save_target is None:
            return None
        target = self.save_target if target is None else target
        return target + (dict(self.inventory.overload_penalty).get(key, 0) if overloaded else 0)

    def test_succeeds(self, roll, score, target=None):
        """A save or test: against a difficulty (save_target: die + stat >= target), else save_succeeds."""
        if self.save_target is not None:
            return roll + score >= (self.save_target if target is None else target)
        return self.save_succeeds(roll, score)

    def armor_label(self, value):
        return self.armor.label(value)

    def new_character(self, rng=random):
        """A new character's stats, {key: value} with key + '_max' for a stat with a maximum: each stat's creation
        dice (a stat without them starts at its minimum, or 1 for HP). A system whose creation reads one stat from
        another (Mörk Borg: HP = Toughness + d8) overrides this."""
        values = {}
        for stat in self.stats:
            value = self.roll_stat(stat.key, rng) if stat.roll else max(stat.minimum, 1 if stat is self.hit_points else 0)
            values[stat.key] = value
            if stat.has_max:
                values[stat.key + '_max'] = value
        return values

    def words(self, key):
        """The message ID for a rule's outcome: the system's own, or the app's (WORDING)."""
        return self.wording.get(key, WORDING[key])

    def warden_roll(self, key):
        return next((roll for roll in self.warden_rolls if roll.key == key), None)

    # The browser's copy.

    def manifest(self):
        """The system as data for the browser engine (static/kettlewright.js): everything its rules read.

        Labels are the English msgids; the web layer translates them (kettlewright.web)."""
        stat = lambda s, **extra: dict(key=s.key, abbr=s.abbr, **extra)
        return dict(
            key=self.key, name=self.name,
            hp=stat(self.hit_points, minimum=self.hit_points.minimum, maximum=self.hit_points.maximum,
                    has_max=self.hit_points.has_max),
            attributes=[stat(s, save=s.save, minimum=s.minimum, maximum=s.maximum, has_max=s.has_max)
                        for s in self.attributes],
            conditions=[dict(key=c.key, label=c.label, effects=sorted(c.effects)) for c in self.conditions],
            inventory=dict(main_slots=self.inventory.main_slots, sizes=[list(s) for s in self.inventory.sizes],
                           gold_slot_from=self.inventory.gold_slot_from,
                           full_means_zero_hp=self.inventory.full_means_zero_hp,
                           capacity_from=list(self.inventory.capacity_from) if self.inventory.capacity_from else None,
                           overload_penalty=[list(p) for p in self.inventory.overload_penalty]),
            armor=dict(tags=[list(t) for t in self.armor.tags], maximum=self.armor.maximum,
                       needs_activating=list(self.armor.needs_activating), shown=[list(s) for s in self.armor.shown]),
            save=dict(die=self.save_die, under=self.save_under, target=self.save_target,
                      targets=list(self.save_targets)),
            features=sorted(self.features),
            weak_die=self.weak_die,
            item_tag_groups=[list(group) for group in self.item_tag_groups],
            item_tags=list(self.item_tags),
            fatigue=self.fatigue,
            warden_rolls=[dict(key=r.key, label=r.label, notation=r.notation) for r in self.warden_rolls],
            thresholds=[dict(stat=t.stat, condition=t.condition, at_most=t.at_most, at_least=t.at_least)
                        for t in self.thresholds],
        )
