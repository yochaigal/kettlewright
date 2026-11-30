# Game systems

Kettlewright was built for Cairn 2e, and Cairn is the only system it plays today. Issue
[#487](https://github.com/yochaigal/kettlewright/issues/487) asks for other systems one day. This document
describes how the code is laid out for that: a system-agnostic engine (the **`kettlewright`** package, with a
half in the browser), the systems themselves in their own packages (**`system/`**), and how the app asks the
engine for rules instead of writing Cairn's into each page and script.

**One system per instance.** Whoever runs Kettlewright picks the system before starting it, with an environment
variable, and everything the instance stores plays it:

```
GAME_SYSTEM=cairn      # in .env: a folder in system/; Cairn when it is not set
```

Another system means a fork (or another deployment) with another `GAME_SYSTEM`. Nothing in the app offers a
choice, and no campaign, party or character records a system of its own.

## The design in one paragraph

A system is **data**: its stats, conditions and what they do, inventory, armor, saves, item tags, Warden rolls
and tables. The engine applies the same generic rules to that data twice, on the server
(`kettlewright/core.py`) and in the browser (`kettlewright/static/kettlewright.js`, from the page's copy of the
data), so a rule is written once and the two halves can't drift apart. What can't be data, a system writes
once in Python and, if pages need it, once in JavaScript (`registerRules`). What is a system's own presentation
(its wording, its sheet, its creation pages) lives in the system's package, and the app reaches it through the
engine, never by importing the system. The engine loads only the system `GAME_SYSTEM` names.

## Layout

```
kettlewright/                 the engine: no system of its own
├── __init__.py               the public API
├── core.py                   Stat, Condition (and its effects), Inventory, Armor, WardenRoll, GameSystem:
│                             a system's data and the generic rules that read it; manifest() for the browser
├── content.py                Content: a system's tables, read from its package
├── registry.py               the instance's system: GAME_SYSTEM, loading its package
├── web.py                    the engine in a Flask app (its only Flask-aware module): files, templates, the
│                             page's copy of the system, its plug-in
├── static/kettlewright.js    the browser engine, imported as '#kettlewright'
├── templates/kettlewright/   generic template pieces, for a system without its own
└── README.md

system/                       the game systems, outside the engine; an instance plays one
├── __init__.py               names the DEFAULT one (cairn), for an instance without GAME_SYSTEM
└── cairn/                    Cairn, second edition
    ├── __init__.py           registers Cairn with the engine
    ├── system.py             Cairn's GameSystem: all data
    ├── items.py              its item vocabulary: sizes, armor tags, tag groups, Fatigue
    ├── content.py            its table names
    ├── content/              its tables (backgrounds, traits, bonds, omens, scars, Barebones, Marketplace,
    │                         bestiary, hirelings, pets, the Warden's generators)
    ├── templates/            its template pieces (cairn/...) and its creation and generator pages
    ├── web/                  its web plug-in: creation (2e, Barebones, the quick generator), the PDF sheets
    └── README.md

app/                          Kettlewright: asks the engine
├── models/game_stats.py      stats without a column of their own (system_stats)
└── lib/system_forms.py       character forms with the system's stats
```

### Who may import whom

```
app  ──────────►  kettlewright (core, web)  ◄──────────  system/<key>   (pure: rules, data, templates)
 ▲                        │
 │                        └── loads, by module name ──►  system/<key>/web   (may use the app)
 └──────────────────────────────────────────────────────────────┘
```

- The engine's core imports nothing of the app, Flask or the database (`test_the_engine_stands_alone…`), and never
  names a system (`test_the_core_has_no_system…`, `test_the_browser_engine_has_no_system_of_its_own`).
- A system's package is plain Python too, except its `web/` plug-in, which may use the app.
- The app never imports `system` (`test_the_app_reaches_cairn_only_through_the_engine`): it asks the engine for the
  instance's system (`kettlewright.system()`), and reaches its web parts through `kettlewright.web.plugin()`.

## What a system says

A system is a frozen dataclass that subclasses `kettlewright.GameSystem`. Cairn's whole definition is data:

| Part | Cairn | Used for |
|---|---|---|
| `hit_points`, `attributes` (`Stat`) | HP; STR, DEX, WIL | Sheets, rolls, the whiteboard, exports, forms |
| `Stat.minimum`, `maximum`, `has_max` | 0–99, each with a maximum | The sheet's controls and checks (a modifier: −3..+3, no maximum) |
| `Stat.save`, `save_die`, `save_under` | d20 under the attribute | Saves on the sheet, the whiteboard, the Warden's dice |
| `save_target`, `save_targets`, `difficulty_name` | none: the attribute is the target | A test of d20 + stat against a difficulty; the ones the sheet offers; its name (DR, DC) |
| `score_modifiers` | none: a test adds the stat itself | A score's modifier, which a test adds (say, 3 is −4 … 18 is +4); shown under the score |
| `Stat.roll`, `new_character()` | 3d6 attributes, 1d6 HP | Creation, the generators, hirelings |
| `creation_choices` (`Choice`) | none | Choices made at creation and kept on the character (ancestry, class): the plain creation page offers them, `new_character(rng, choices)` reads them, the sheet shows them, exports carry them |
| `conditions` (`Condition`, with `effects`) | Deprived (`no_recovery`), Panicked (`zero_hp`, `weak_attacks`), Dead (`out_of_play`) | HP, rest, Make Camp, attacks, who can act, badges |
| `weak_die` | 4 | An attack's die under `weak_attacks` |
| `inventory` (`Inventory`) | 10 slots, full means 0 HP; petty 0, bulky 2; coins from 100gp | Slots everywhere, the Marketplace, the board |
| `Inventory.capacity_from`, `capacity_minimum`, `overload_penalty` | none | Slots from a stat (Strength + 8, or STR with at least 10); harder tests when carrying more |
| `Inventory.coins_per_slot`, `coins_free` | none: one slot from `gold_slot_from` | Coins by the bag: after the free ones, a slot per so many |
| `armor` (`Armor`) | 1–3 Armor tags, at most 3; Sloth-Tarp needs activating; bonus defense | Armor on sheets and companions, item tags |
| `Armor.shown` | none: the number | Armor as the rules write it (−d2, −d4, −d6) |
| `Armor.base`, `base_stat`, `sets`; `armor_name` | none: the tags' sum | An armor class: a base plus a stat's modifier, armor worn replacing the base, other tags adding (AC 10 + DEX; chainmail 13 + DEX; a shield +2) |
| `currency` | Gold | Money's name on sheets, cards and the print page |
| `features` | all of `FEATURES` | Which of the app's Cairn-shaped features show: `marketplace`, `make_camp`, `dungeon_turns`, `wilderness`, `barebones` |
| `item_tag_groups`, `item_tags` | bulky/petty, uses/charges, d4–d12, armor; blast, bonus defense | The item editors, Markdown, Discord |
| `fatigue` | an item named Fatigue | Adding and clearing Fatigue, Make Camp |
| `warden_rolls` (`WardenRoll`) | Reaction Roll (2d6: Hostile…Helpful), Die of Fate (d6) | The Warden's dice, the whiteboard, Discord |
| `thresholds` (`Threshold`) | none | Conditions a stat switches on at a value (Down at 0 HP, Dead below it) |
| `procedures` (`Procedure`) | none (Cairn's are `features`) | The system's own procedures on the party page (and on Tools, for a system without Cairn's tables): tiles of Warden rolls |
| `attack` (`Attack`) | none: a weapon rolls its damage | An attack roll first: the die plus a stat's modifier, picked by the weapon's tags (`ranged`: DEX; `finesse`: the better) |
| `advancement` (`Advancement`) | none | Levels: when XP reaches its maximum, Level up (level + 1, XP back to 0, max HP + a die a creation choice picks + a stat's modifier) |
| `sheet_lists` (`SheetList`) | none | Lists on the sheet (spells, talents): entries in the player's words, with uses, a check against a stat, lost on a failure until a rest |
| `rest` (`Rest`) | all HP back | What a rest does: HP back by dice plus a stat's modifier, conditions it clears, list entries it restores |
| `sheet_sections` | Description, Traits, Bonds, Omens, Scars, Notes | The sheet's text sections, Markdown exports |
| `wording` | "Deprived, no HP recovered: …" | Rest and Make Camp reports, a save's name ("STR save" or "STR test") |
| `home`, `tables` | `system/cairn`, its table names | `rules.content.load('traits')` |
| `web` | `'system.cairn.web'` | Its web plug-in (below) |

The rules (`effective_hp`, `can_recover`, `attack_die`, `armor_value`, `save_succeeds`, `item_size`…) read this data.
A system whose rule can't be said as data overrides the method, and registers the same rule for pages in
JavaScript (see [Extending the engine](#extending-the-engine-data-first-then-code)). Labels are English msgids marked with `N_()`; `babel.cfg` extracts `kettlewright/**.py`,
`system/**.py`, their templates and `system/**/content/**.json`.

The app reads the system's tables (backgrounds, traits, bonds, omens, scars, the Marketplace, the bestiary,
hirelings, pets, the Warden's generators) from its `content/`: a system ships its own. **Every table is optional**:
the app reads each with a default (`rules.content.load('scars', {'Scars': []})`), so a system without one gets an
empty table: no scar picker, no bestiary, no background answers, an empty Tools page. A new system can start with no
`content/` at all.

**The sheet.** Cairn's four stats sit in named grid areas; any other set of stats flows in an even grid, a stat
without a maximum shows one number with − and +, and a system with `save_targets` gets a DR selector above the stats.
A stat card's id comes from its abbreviation (`character-str-container`), so give each stat an abbreviation that
isn't a section's name (`omens`, `scars`…).

## Extending the engine: data first, then code

Another system will have mechanics Cairn doesn't. The engine meets them in layers; use the first
that can say the rule, and only its own part of the next:

1. **Data** on the `GameSystem` (the table above). Most mechanics are a number, a list or a flag: a stat's bounds, a
   test's difficulty, a capacity, a threshold, a procedure's rolls. Generic rules read them, on the server and in the
   browser alike.
2. **A Python method**, overridden on the system's class, when the rule is a calculation the data can't say. Every
   rule is a method with a plain default:

   | Method | Default | Override when |
   |---|---|---|
   | `new_character(rng)` | each stat's `roll` | one stat comes from another (HP = Grit + d8) |
   | `save_succeeds(roll, score)` | under the stat (`save_under`) | a save is read another way |
   | `test_target(key, overloaded, target)` | `save_target` + `overload_penalty` | the difficulty depends on more |
   | `test_succeeds(roll, score, target)` | die + stat ≥ target, else `save_succeeds` | a test reads its dice another way |
   | `conditions_reached(values)` | `thresholds` | a condition comes from two stats, or something else |
   | `effective_hp(hp, occupied, conditions, capacity)` | 0 when full (`full_means_zero_hp`) or `zero_hp` | HP counts otherwise |
   | `capacity(containers, stats)` | `capacity_from`, else the container's slots | room depends on more than one stat |
   | `armor_value(items, base)`, `item_armor(item)`, `armor_label(value)` | the armor tags, `shown` | armor is computed otherwise |
   | `can_recover(conditions)`, `attack_die(conditions)` | condition effects | rest or attacks work otherwise |
   | `stat_bounds(key, maximum)` | `Stat.minimum`/`maximum`/`has_max` | a stat's bounds move |
   | `stat_modifier(key, score)` | `score_modifiers`, else the score | a modifier comes another way |
   | `attack_stat(item, values)`, `attack_bonus(item, values)` | `attack` | a weapon's stat is picked another way |
   | `can_level_up(values)`, `level_up(values, choices, rng)` | `advancement` | levels work another way |
   | `rested(values, conditions, rng)` | `rest` | a rest does more |
   | `choices_made(values)` | `creation_choices` | a choice depends on another |

3. **The same rule in JavaScript**, when pages need it: `system/<key>/static/rules.js` registers it, and the browser
   engine loads it before any script runs. Each override gets the rule's arguments (all of them, those not given
   as `undefined`) and, last, the generic rule (`base`). The rules it can override: `itemSize`, `itemArmor`,
   `saveSucceeds`, `effectiveHp`, `canRecover`, `attackDie`, `mainCapacity`, `armorValue`, `armorLabel`,
   `statBounds`, `statModifier`, `testTarget`, `testSucceeds`, `conditionsReached`.
4. **Template pieces**, where a page needs the system's own words or layout (`system_template(...)`, below).
5. **A web plug-in**, for pages of its own: creation, a PDF sheet (below). Until then, the app's plain parts do.

## A small system, complete

A whole system for a fork: abilities that are modifiers, a test against a difficulty, a capacity from Strength,
conditions that come on with HP, and a procedure. Three files; everything else (creation, the sheet, parties, the
whiteboard, rolls, exports) comes from the engine and the app's plain parts.

`system/grim/__init__.py`:

```python
from kettlewright import register

from system.grim.system import GRIM

register(GRIM)
```

`system/grim/system.py`:

```python
import random
from dataclasses import dataclass, field
from pathlib import Path

from kettlewright import (OUT_OF_PLAY, ZERO_HP, Condition, GameSystem, Inventory, Procedure, Stat, Threshold,
                          WardenRoll)


def N_(text):  # Marks a label for translation; the app translates it where it shows it.
    return text


def ability(key, abbr, name):  # A modifier from -3 to +3, with no maximum of its own.
    return Stat(key, abbr, name, save=True, minimum=-3, maximum=3, has_max=False)


@dataclass(frozen=True)
class Grim(GameSystem):
    key: str = 'grim'
    name: str = 'Grim'
    hit_points: Stat = Stat('hp', N_('HP'), N_('Hit Points'), minimum=-10)
    attributes: tuple = (ability('strength', N_('STR'), N_('Strength')),
                         ability('speed', N_('SPD'), N_('Speed')),
                         ability('grit', N_('GRT'), N_('Grit')))
    conditions: tuple = (Condition('down', N_('Down'), frozenset({ZERO_HP})),
                         Condition('dead', N_('Dead'), frozenset({OUT_OF_PLAY})))
    # Down at 0 HP, Dead below it: switched on when HP gets there.
    thresholds: tuple = (Threshold('hp', 'down', at_most=0), Threshold('hp', 'dead', at_most=-1))
    # Strength + 8 items; carrying more makes Strength and Speed tests two harder.
    inventory: Inventory = field(default_factory=lambda: Inventory(
        main_slots=8, capacity_from=('strength', 8), overload_penalty=(('strength', 2), ('speed', 2))))
    # A test: d20 + ability against a DR, 12 unless the sheet's DR says otherwise.
    save_target: int = 12
    save_targets: tuple = (8, 10, 12, 14, 16)
    wording: dict = field(default_factory=lambda: {'save': N_('%(stat)s test'), 'roll_save': N_('Roll a %(stat)s test')})
    currency: str = N_('Coins')
    warden_rolls: tuple = (WardenRoll('dawn', N_('Dawn'), (6,), 'd6', ((1, N_('Something goes wrong')), (6, N_('Quiet')))),)
    procedures: tuple = (Procedure('dawn', N_('Dawn'), N_('Roll as the day breaks.'), ('dawn',), 'fa-sun'),)
    sheet_sections: tuple = (('description', N_('Description')), ('notes', N_('Notes')))
    home: str = str(Path(__file__).parent)

    def new_character(self, rng=random):
        """Abilities from -3 to +3; HP is Grit + d8, at least 1."""
        values = {key: rng.randint(-3, 3) for key in ('strength', 'speed', 'grit')}
        values['hp'] = values['hp_max'] = max(1, values['grit'] + rng.randint(1, 8))
        return values


GRIM = Grim()
```

And, only if a page needs a rule data can't say, `system/grim/static/rules.js`, the same rule as a Python override:

```js
import {registerRules} from '#kettlewright';

registerRules('grim', {
  // Tests in the dark are one harder: the generic rule, plus one.
  testTarget: (key, overloaded, target, base) => base(key, overloaded, target) + 1,
});
```

Then `GAME_SYSTEM=grim` in `.env`, `flask db upgrade` and `flask run`. `tests/unit/test_kettlewright_forks.py` plays this
system through the app.

## The browser engine

Every page carries the system as data: `{{ kettlewright_manifest() }}` writes
`<script id="game-system" type="application/json">` from `GameSystem.manifest()`, labels translated.

Scripts import the engine as `'#kettlewright'`:

```js
import {itemSize, slotsUsed, effectiveHp, armorValue, saveDie, conditionsWith, ZERO_HP} from '#kettlewright';
```

- On pages, `{{ kettlewright_importmap() }}` maps it (before any module script); the whiteboard adds it to its own
  import map.
- In the Discord Activity, where no import map is allowed, `app/lib/activity.py` rewrites the import.
- In Node, `package.json`'s `imports` maps it to the file.

It has no system of its own: without a page it plays the plainest rules, and tests give it one with `useSystem()`.
`tests/js/support/cairn.mjs` loads Cairn from `tests/js/support/cairn-system.json`, which
`test_the_js_tests_play_cairn_as_the_server_sends_it` keeps in step with `system/cairn` (its docstring has the
command that regenerates it).

A system's rule that data can't say: its `static/rules.js` calls
`registerRules('<key>', {itemSize(item, base) {...}})`; the engine loads it before any module that imports it runs.

## Templates

App templates read the system (`game_system`) instead of naming Cairn's stats and conditions. Where a page has the
system's own wording or layout, it includes a **piece**:

```jinja
{% include system_template('help/monster_format.html') %}
```

which is `system/<key>/templates/<key>/help/monster_format.html` if the system has it, else the engine's generic
`kettlewright/templates/kettlewright/help/monster_format.html`. Cairn's pieces:

| Piece | What it is |
|---|---|
| `charview/zero_hp_reason.html` | Why HP counts as 0: a full inventory, or Panic |
| `help/monster_format.html` | The monster import's stat line (HP, Armor, STR, DEX, WIL) |
| `help/discord_sheet_commands.html` | Discord's `/kw stat`, `condition` and `fatigue` |
| `partyview/rest_hint.html` | Resting in a dungeon |
| `item/tag_buttons.html` | The item editors' tag buttons, in Cairn's rows |

A system's own pages (Cairn's creation and generator pages) are in its `templates/` too, under their usual names.

## A system's web plug-in

A system that names a module in `web` gets its `init_app(app)` called when the app starts, to register its pages.
**A system that doesn't gets the app's plain parts** (`app/lib/plain_web.py`): a creation page with a name, a
background and the stats rolled by `GameSystem.new_character()` (it can join a party by its code), a random character
for the API, no Barebones and no PDF sheet (the export dialog offers the printable page). The app asks either one,
through `kettlewright.web.plugin()`, for:

| Function | Cairn |
|---|---|
| `creation_page(method)` | 2e (`/new_character/`) or Barebones creation |
| `random_character(background)` | The quick generator, for `/api/v1/characters/random` |
| `gear_packages()`, `barebones_data()` | Barebones packages and tables (Tools, the API, Markdown import) |
| `random_name(background)` | A hireling's name (without a plug-in, hirelings are named by their role) |
| `character_sheet(character, party, orientation)` | The PDF, drawn on Cairn's own sheets |

## How the app plays a system

### One system, chosen before the instance starts

`kettlewright.system()` is the system the instance plays: the package `GAME_SYSTEM` names in `system/`, or
`system/__init__.py`'s `DEFAULT` (`cairn`) without it. The engine imports that package on first use and nothing
else; an unknown name stops the app with `UnknownGameSystem` and the systems there are.

- Campaigns, parties and characters don't record a system (migration `487a03` dropped the `game_system` columns
  `487a02` had added): they all play the instance's. Any party joins any campaign, any character any party.
- A character's JSON export says its system (`"game_system": "cairn"`); importing a character of another system is
  refused. A file that doesn't say is taken as the instance's.
- Changing `GAME_SYSTEM` on an instance that has data is not supported: its characters keep the stats they have.
- Tests play another system with `kettlewright.use_system(rules)`.

### Stats without a column

Cairn's stats are columns on characters and companions. A stat another system adds is kept in their
`system_stats` JSON column (migration `487a01`), and JSON exports and imports carry it:

```python
character.get_stat('luck')        # a column, or system_stats
character.set_stat('luck', 8)
character.stat_values()           # {'hp': [4, 4], 'strength': [10, 10], 'luck': [7, 9]}
character.luck                    # also works, so templates read it like a column
```

### Discord

`/kw stat`, `/kw condition` and `/kw warden-roll` offer the system's stats, conditions and Warden rolls.

## Adding a system: a fork, step by step

Only steps 1–3 are needed for a playable instance; the rest makes it the system's own. A published game's rules
and text belong to their authors: check its license before a fork ships them.

1. **The package.** `system/<key>/system.py`, a frozen dataclass subclassing `GameSystem`, and
   `system/<key>/__init__.py` calling `kettlewright.register(...)`: see [A small system, complete](#a-small-system-complete).
   Leave `features` empty (the default) unless the system has Cairn's Marketplace, procedures or Barebones.
2. **Run it.** `GAME_SYSTEM=<key>` in `.env`, `flask db upgrade`, `flask run`. Creation, the sheet, tests against a DR,
   parties, the whiteboard, rolls and JSON export and import work from the data alone.
3. **Translate** its labels (marked with `N_()`) in its own package: `system/<key>/translations/<lang>/LC_MESSAGES/
   messages.po` (compiled to `.mo`). The engine merges them after the app's, so the system's words win; the app's
   translations need no change.
4. **Tables**, when you have them, in `system/<key>/content/` (`traits.json`, `scars.json`, `monsters.json`…; a
   differently named file is mapped in `tables`).
5. **Its own look**, where the generic one doesn't fit: template pieces (`system/<key>/templates/<key>/…`), a
   `web/` plug-in for its creation pages and PDF sheet, and `static/rules.js` for a rule data can't say.

`tests/unit/test_kettlewright_forks.py` plays Grim, a made-up system with no tables and no web
parts: abilities from −3 to +3, tests against a DR (harder when overloaded), capacity from Strength, armor as a die,
coins, none of Cairn's features. It checks the sheet, the stat checks, tests, the plain creation page, the hidden
features and a JSON round trip. `tests/unit/test_kettlewright.py` defines a made-up system (Lucky: STR and Luck, Luck stored in `system_stats`,
saves rolled over, no Fatigue, no web plug-in), plays it with `use_system`, and runs a campaign, its party and a
character through it: the sheet, the edit form, the stat controls, the whiteboard, a save, Markdown, JSON import,
hirelings, rest and the monster parser. It also starts Python with `GAME_SYSTEM` set to check which system loads.
`tests/js/kettlewright_engine.test.mjs` runs the browser engine's rules for Cairn, the plainest rules, a page's own
system and a system's JavaScript rule.

## Still Cairn's, on purpose

- **Cairn's stats are columns** (`strength`, `deprived`…). Every read and write goes through `get_stat`/`set_stat`,
  so they are an implementation detail; moving them into `system_stats` would cost a data migration and typed
  columns for nothing a second system needs.
- **The character forms** (`app/forms.py`) declare Cairn's stat fields one by one, for their labels and validators;
  `with_system_stats` adds another system's.
- **Editions**: `Character.edition` (2e or Barebones) and `Party.official_barebones` are in the data model, so the app
  knows Cairn has two ways of creating characters, and asks Cairn's plug-in for them.
- **The JSON import form** (`CharacterJSONForm`) has fields for Cairn's stat columns. The import reads the system's
  stats and conditions from it where it has them, the rest from `system_stats`, and the creation choices and lists
  from their own fields (checked against the system's).
- **Content the whole app shows**: the portrait art (`app/static/images`) is Cairn's. A system's translations can be
  in its package (`system/<key>/translations`) or in `app/translations`.
- **Companions keep no conditions** (`KEEPS_CONDITIONS`), and their stat columns are Cairn's like characters'; another
  system's stats live in their `system_stats` the same way. The monster stat line reads the system's labels and its
  armor's name, signed numbers, and leaves out attributes at their default (10, or 0 for a modifier).
