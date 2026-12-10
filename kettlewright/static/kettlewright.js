// Kettlewright's game-system engine in the browser (#487): the same rules as kettlewright/core.py, over the same
// data. Pages carry their system in <script id="game-system" type="application/json"> (kettlewright.web,
// GameSystem.manifest()); scripts import this module as '#kettlewright' and ask it instead of writing a system's
// numbers and tags themselves. It has no system of its own: without a page (tests), useSystem() gives it one, and
// with neither it plays the plainest rules (GameSystem's defaults).
//
// A system whose rule can't be said as data overrides it in Python and, for pages, here: its static/rules.js
// calls registerRules('<key>', {itemSize(item, base) {...}}), and this module loads that script before any
// module that imports it runs (top-level await).

const PLAIN = {
  key: '',
  name: '',
  hp: { key: 'hp', abbr: 'HP', label: 'HP', minimum: 0, maximum: 99, has_max: true },
  attributes: [],
  conditions: [],
  inventory: {
    main_slots: 10,
    sizes: [],
    gold_slot_from: null,
    full_means_zero_hp: false,
    capacity_from: null,
    overload_penalty: [],
    capacity_minimum: 0,
    coins_per_slot: null,
    coins_free: 0,
  },
  armor: { tags: [], maximum: null, needs_activating: [], shown: [], base: null, base_stat: null, sets: [] },
  score_modifiers: [],
  creation_choices: [],
  attack: null,
  save: { die: 20, under: true, target: null, targets: [] },
  features: [],
  weak_die: null,
  item_tag_groups: [],
  item_tags: [],
  fatigue: null,
  warden_rolls: [],
  thresholds: [],
};

// What an active condition does (kettlewright/core.py EFFECTS).
export const ZERO_HP = 'zero_hp';
export const NO_RECOVERY = 'no_recovery';
export const WEAK_ATTACKS = 'weak_attacks';
export const OUT_OF_PLAY = 'out_of_play';

let explicit = null;
let cached = null,
  cachedText = null;
const overrides = {};

// The page's system (or the one useSystem() gave): the manifest, as data.
export function gameSystem() {
  if (explicit) return explicit;
  const text = globalThis.document?.getElementById?.('game-system')?.textContent;
  if (!text) return PLAIN;
  if (text !== cachedText) {
    try {
      cached = { ...PLAIN, ...JSON.parse(text) };
      cachedText = text;
    } catch (_) {
      return PLAIN;
    }
  }
  return cached;
}

// Play this system instead of the page's (tests; null goes back to the page's).
export function useSystem(manifest) {
  explicit = manifest ? { ...PLAIN, ...manifest } : null;
}

// A system's rules that its data can't say: {ruleName(...args, base) {...}}, base being the generic rule.
export function registerRules(key, rules) {
  overrides[key] = { ...overrides[key], ...rules };
}

// A rule a system may override: its own gets the rule's arguments, every one of them (those left out are undefined,
// so the generic rule always comes last at the same place: arity), then the generic rule.
function rule(name, generic, arity = generic.length) {
  return (...args) => {
    const own = overrides[gameSystem().key]?.[name];
    if (!own) return generic(...args);
    const all = [...args, ...Array(Math.max(0, arity - args.length)).fill(undefined)].slice(
      0,
      Math.max(arity, args.length),
    );
    return own(...all, generic);
  };
}

// Stats: HP, then the attributes.

export function stats() {
  const system = gameSystem();
  return [system.hp, ...system.attributes];
}

export function statKeys() {
  return stats().map((stat) => stat.key);
}

export function attributeKeys() {
  return gameSystem().attributes.map((attribute) => attribute.key);
}

export function saveKeys() {
  return gameSystem()
    .attributes.filter((attribute) => attribute.save)
    .map((attribute) => attribute.key);
}

// The English abbreviation of a stat ('strength' -> 'STR'), or the key itself if the system has no such stat.
export function statAbbr(key) {
  return stats().find((stat) => stat.key === key)?.abbr ?? key;
}

// Conditions.

export function conditionKeys() {
  return gameSystem().conditions.map((condition) => condition.key);
}

export function conditionsWith(effect) {
  return gameSystem()
    .conditions.filter((condition) => condition.effects?.includes(effect))
    .map((condition) => condition.key);
}

// Whether any of these active conditions (keys, or an object of key: true) has this effect.
export function hasEffect(conditions, effect) {
  const active = Array.isArray(conditions)
    ? conditions
    : Object.keys(conditions || {}).filter((key) => conditions[key]);
  return conditionsWith(effect).some((key) => active.includes(key));
}

// The Warden's rolls from the rules (Cairn's Reaction Roll...): [{key, label, notation}].
export function wardenRolls() {
  return gameSystem().warden_rolls || [];
}

// The inventory.

export function mainSlots() {
  return gameSystem().inventory.main_slots;
}

// The main inventory's size: from a stat (capacity_from, e.g. Strength + 8) given the stats ({key: value}), else its
// container's slots, else the system's default (Inventory.main_capacity).
export const mainCapacity = rule(
  'mainCapacity',
  (containers, stats = null) => {
    const from = gameSystem().inventory.capacity_from;
    if (from && stats)
      return Math.max(0, gameSystem().inventory.capacity_minimum || 0, (Number(stats[from[0]]) || 0) + from[1]);
    const main = (containers || []).find((container) => container.id === 0);
    return main ? Number(main.slots) : mainSlots();
  },
  2,
);

export function defaultContainers() {
  return [{ name: 'Main', slots: mainSlots(), id: 0 }];
}

// The tags that change an item's size ('petty', 'bulky' in Cairn), in order of precedence.
export function sizeTags() {
  return gameSystem().inventory.sizes.map(([tag]) => tag);
}

export const itemSize = rule('itemSize', (item) => {
  const tags = item?.tags || [];
  const size = gameSystem().inventory.sizes.find(([tag]) => tags.includes(tag));
  return size ? size[1] : 1;
});

// The slots coins take (Inventory.coin_slots): one from gold_slot_from, or one per coins_per_slot after coins_free.
export function coinSlots(gold) {
  const { gold_slot_from: from, coins_per_slot: per, coins_free: free = 0 } = gameSystem().inventory;
  const coins = Number(gold) || 0;
  if (per) return Math.ceil(Math.max(0, coins - free) / per);
  return from != null && coins >= from ? 1 : 0;
}

export function coinsTakeASlot(gold) {
  return coinSlots(gold) > 0;
}

// Slots the items in a container (the main inventory, 0, by default) take; items without tags take none, as the
// sheet has always counted them.
export function slotsUsed(items, containerId = 0) {
  return (items || [])
    .filter((item) => item.location === containerId && item.tags)
    .reduce((total, item) => total + itemSize(item), 0);
}

// The main inventory's slots in use, coins included (Inventory.occupied_main_slots).
export function occupiedMainSlots(items, gold = 0) {
  return (
    coinSlots(gold) +
    (items || []).filter((item) => item.location === 0).reduce((total, item) => total + itemSize(item), 0)
  );
}

export function fatigueName() {
  return gameSystem().fatigue;
}

export function isFatigue(item) {
  return Boolean(fatigueName()) && item?.name === fatigueName();
}

export function fatigueItem(location = 0) {
  return fatigueName() ? { name: fatigueName(), location, tags: [] } : null;
}

// The item vocabulary: groups of tags of which an item has at most one, and every tag.

export function itemTagGroups() {
  return gameSystem().item_tag_groups;
}

export function itemTags() {
  return gameSystem().item_tags;
}

// Armor.

export function armorTags() {
  return gameSystem().armor.tags.map(([tag]) => tag);
}

export const itemArmor = rule('itemArmor', (item) => {
  const armor = gameSystem().armor;
  const active = item?.armor_active ?? !armor.needs_activating.includes(item?.name);
  if (!active || item?.location !== 0) return 0;
  const tags = item.tags || [];
  return armor.tags.filter(([tag]) => tags.includes(tag)).reduce((total, [, value]) => total + value, 0);
});

// Armor (GameSystem.armor_value): the tags' sum up to a maximum, or an armor class: the armor worn (or the base),
// plus its stat's modifier from the stats given ({key: value}), plus the other armor tags.
export const armorValue = rule(
  'armorValue',
  (items, base = 0, stats = null) => {
    const { armor } = gameSystem();
    const bonus = (Number(base) || 0) + (items || []).reduce((sum, item) => sum + itemArmor(item), 0);
    if (armor.base == null) return armor.maximum == null ? bonus : Math.min(armor.maximum, bonus);
    const worn = (items || [])
      .filter((item) => item.location === 0 && item.armor_active !== false)
      .flatMap((item) => (armor.sets || []).filter(([tag]) => (item.tags || []).includes(tag)))
      .reduce((best, [, value, adds]) => (!best || value > best[0] ? [value, adds] : best), null);
    const [value, adds] = worn || [armor.base, true];
    const modifier = adds && armor.base_stat && stats ? statModifier(armor.base_stat, stats[armor.base_stat]) : 0;
    return value + modifier + bonus;
  },
  3,
);

// What a stat adds to a roll (GameSystem.stat_modifier): its modifier from score_modifiers, or the stat itself.
export const statModifier = rule(
  'statModifier',
  (key, score) => {
    if (score == null) return 0;
    const table = gameSystem().score_modifiers || [];
    if (!table.length) return Number(score);
    return (table.find(([highest]) => score <= highest) || table[table.length - 1])[1];
  },
  2,
);

// An armor total as the sheet shows it: '-d4' for a system that says so, else the number (Armor.label).
export const armorLabel = rule('armorLabel', (value) => {
  const shown = (gameSystem().armor.shown || []).find(([total]) => total === value);
  return shown ? shown[1] : String(value);
});

// Rules.

// Whether the system has a feature of the app (GameSystem.features): 'marketplace', 'make_camp'...
export function hasFeature(feature) {
  return (gameSystem().features || []).includes(feature);
}

// A stat's bounds (GameSystem.stat_bounds): [lowest, highest], within its maximum when it has one.
export const statBounds = rule(
  'statBounds',
  (key, maximum = null) => {
    const stat = stats().find((item) => item.key === key) || {};
    const highest = stat.maximum ?? 99;
    return [stat.minimum ?? 0, stat.has_max === false || maximum == null ? highest : Math.min(highest, maximum)];
  },
  2,
);

// What a test of this stat must reach (GameSystem.test_target), or null when the stat is the target.
export const testTarget = rule(
  'testTarget',
  (key, overloaded = false, target = null) => {
    const { save, inventory } = gameSystem();
    if (save.target == null) return null;
    const penalty = overloaded
      ? ((inventory.overload_penalty || []).find(([stat]) => stat === key) || [null, 0])[1]
      : 0;
    return (target ?? save.target) + penalty;
  },
  3,
);

// A save or a test (GameSystem.test_succeeds): against a difficulty, else saveSucceeds.
export const testSucceeds = rule(
  'testSucceeds',
  (roll, score, target = null) => {
    const { save } = gameSystem();
    if (save.target != null) return roll + score >= (target ?? save.target);
    return saveSucceeds(roll, score);
  },
  3,
);

// The conditions these stat values switch on (GameSystem.conditions_reached): Down at 0 HP.
export const conditionsReached = rule('conditionsReached', (values) => {
  const reached = new Set(
    (gameSystem().thresholds || [])
      .filter(({ stat, at_most, at_least }) => {
        const value = values?.[stat];
        if (value == null) return false;
        return (at_most != null && value <= at_most) || (at_least != null && value >= at_least);
      })
      .map((threshold) => threshold.condition),
  );
  return conditionKeys().filter((key) => reached.has(key));
});

export function saveDie() {
  return gameSystem().save.die;
}

export const saveSucceeds = rule('saveSucceeds', (roll, score) =>
  gameSystem().save.under ? roll <= score : roll >= score,
);

export const effectiveHp = rule(
  'effectiveHp',
  (hp, occupied, conditions, capacity = null) => {
    const { inventory } = gameSystem();
    if (inventory.full_means_zero_hp && occupied >= (capacity ?? inventory.main_slots)) return 0;
    return hasEffect(conditions, ZERO_HP) ? 0 : hp;
  },
  4,
);

export const canRecover = rule('canRecover', (conditions) => !hasEffect(conditions, NO_RECOVERY));

// The die an attack rolls instead of the weapon's under these conditions, or null for the weapon's.
export const attackDie = rule('attackDie', (conditions) => {
  const die = gameSystem().weak_die;
  return die && hasEffect(conditions, WEAK_ATTACKS) ? die : null;
});

// A system's own rules, loaded before any module that imports this one runs.
const script = gameSystem().script;
if (script) {
  try {
    // eslint-disable-next-line no-unsanitized/method -- the script path comes from the server's game system definition
    await import(script);
  } catch (error) {
    console.error("Could not load the game system's rules", error);
  }
}
