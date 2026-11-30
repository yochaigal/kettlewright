# The Kettlewright engine

`kettlewright` is the game-system engine the app runs on ([#487](https://github.com/yochaigal/kettlewright/issues/487)).
It is system-agnostic: it defines what a game system is, applies a system's rules (in Python here, and in the browser
in `static/kettlewright.js`), and loads the one system an instance plays (`GAME_SYSTEM`), from its package in
[`system/`](../system).
See [docs/game-systems.md](../docs/game-systems.md) for the design and how the app uses it.

## Files

| File | What it holds |
|---|---|
| `core.py` | `Stat`, `Condition` (and its `EFFECTS`), `Inventory`, `Armor`, `WardenRoll`, `Threshold`, `Procedure`, `GameSystem` (and the app's `FEATURES`): a system's data and the generic rules that read it; `manifest()` for the browser |
| `content.py` | `Content`: a system's tables, read from its package |
| `registry.py` | `system()`, `load()`, `register`, `configured_key()`, `available()`, `use_system()`, `UnknownGameSystem` |
| `web.py` | `init_app(app)`, the only Flask-aware module: the engine's and the system's files and templates, the page's copy of the system, `plugin()` (the system's web parts, or the app's plain ones), `stat_text()` |
| `static/kettlewright.js` | The browser engine, imported as `'#kettlewright'`: the same rules over the page's system |
| `templates/kettlewright/` | Generic template pieces, for a system without its own |
| `__init__.py` | The public API |

## The API

```python
from kettlewright import system, ZERO_HP

rules = system()                       # the system the instance plays (GAME_SYSTEM)
rules.stat_keys                        # ('hp', 'strength', 'dexterity', 'willpower')
rules.abbr('dexterity')                # 'DEX'
rules.save_succeeds(roll=7, score=12)  # Cairn: roll under
rules.roll_stat('hp')                  # a new character's HP
rules.inventory.item_size(item)        # slots an item takes
rules.armor_value(items, base=0)
rules.active_conditions(character)     # ('panicked',)
rules.conditions_with(ZERO_HP)         # ('panicked',) in Cairn
rules.effective_hp(hp, occupied_slots, conditions)
rules.can_recover(conditions)
rules.attack_die(conditions)           # 4 while Panicked in Cairn, else None
rules.warden_roll('reaction').outcome(7)   # 'Curious'
rules.words('rest_blocked')            # the system's wording, or the engine's
rules.content.load('traits')           # a table, parsed
rules.content.load('scars', {'Scars': []})  # a table the system may not have: its default
rules.manifest()                       # all of it as data, for the browser

# For a fork's mechanics (all data on the system, with a plain default; see docs/game-systems.md):
rules.stat_bounds('speed')           # (-3, 3) for a modifier; (0, its maximum) for Cairn's stats
rules.test_target('strength', overloaded=True)   # a test's DR (None: the stat is the target)
rules.test_succeeds(roll, score, target)
rules.capacity(containers, stats)      # Strength + 8, or the container's slots
rules.armor_label(2)                   # '-d4', or '2'
rules.conditions_reached({'hp': 0})    # ('down',): conditions a stat switches on
rules.procedure_rolls(procedure)       # a procedure's Warden rolls
rules.has('marketplace')               # which of Cairn's features the system has
rules.has_section('omens')             # the sheet's text sections
rules.stat_modifier('strength', 15)    # +2 with score_modifiers, else the score itself
rules.inventory.coin_slots(250)        # slots coins take: 1 from 100 (Cairn), or 2 (100 free, 1 per 100)
rules.armor_value(items, stats=stats)  # an armor class reads its stat's modifier (AC 10 + DEX)
rules.attack_bonus(item, values)       # an attack roll's modifier, by the weapon's tags (Attack)
rules.can_level_up(values); rules.level_up(values, choices, rng)   # levels (Advancement)
rules.rested(values, conditions, rng)  # what a rest changes (Rest)
rules.choices_made({'class': 'fighter'})   # the valid creation choices (Choice)
rules.sheet_list('spells')             # a list on the sheet (SheetList)
rules.new_character(rng)               # a new character's stats
```

```js
import {itemSize, occupiedMainSlots, effectiveHp, armorValue, saveDie, useSystem} from '#kettlewright';
import {statBounds, testTarget, testSucceeds, mainCapacity, armorLabel, conditionsReached, hasFeature,
        wardenRolls, registerRules} from '#kettlewright';
```

A system's rule data can't say is a method override in Python and, for pages, `registerRules('<key>', {rule(...args,
base) {...}})` in its `static/rules.js`: each override gets every argument of the rule, then the generic one.

## The instance's system

An instance plays one system. `GAME_SYSTEM` (an environment variable, in `.env`) names its package in `system/`;
without it, the one `system/__init__.py` names as `DEFAULT` (`cairn`). On first use, `load()` imports
`system.<GAME_SYSTEM>`, whose `__init__.py` calls `register(...)`; an unknown name raises `UnknownGameSystem` with
the systems there are (`available()`). Another system means another `GAME_SYSTEM` and a restart.

`use_system(rules)` plays another system for a while, as a context manager: for tests and tools.

## Defaults

`GameSystem`'s defaults are the plainest reading of each rule, so a system only says what differs: saves roll under
a d20, every item takes one slot, no armor and no armor cap, conditions do nothing, HP is what the sheet says, rest
always recovers, there is no Fatigue and no Warden roll; stats run from 0 to 99 with a maximum, there is no
difficulty, capacity or threshold, armor is a number, money is Gold, the sheet has none of Cairn's features, and
every table is empty. The browser engine plays the same defaults without a system.
