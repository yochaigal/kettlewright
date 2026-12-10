// The browser engine (kettlewright/static/kettlewright.js, #487): the same rules as kettlewright/core.py, over the
// page's system. test_kettlewright.py runs the same cases in Python, so both halves agree.
import test from 'node:test';
import assert from 'node:assert/strict';
import { CAIRN } from './support/cairn.mjs';
import {
  armorTags,
  armorValue,
  attackDie,
  canRecover,
  coinsTakeASlot,
  conditionKeys,
  conditionsWith,
  defaultContainers,
  effectiveHp,
  fatigueItem,
  gameSystem,
  hasEffect,
  isFatigue,
  itemArmor,
  itemSize,
  itemTagGroups,
  mainSlots,
  occupiedMainSlots,
  registerRules,
  saveDie,
  saveKeys,
  saveSucceeds,
  sizeTags,
  slotsUsed,
  statAbbr,
  statKeys,
  stats,
  useSystem,
  ZERO_HP,
  armorLabel,
  conditionsReached,
  hasFeature,
  mainCapacity,
  statBounds,
  testSucceeds,
  testTarget,
  wardenRolls,
  coinSlots,
  statModifier,
} from '#kettlewright';

const item = (tags = [], extra = {}) => ({ tags, location: 0, ...extra });

function withSystem(manifest, fn) {
  useSystem(manifest);
  try {
    fn();
  } finally {
    useSystem(CAIRN);
  }
}

test('Cairn, as the server sends it: stats, saves and conditions', () => {
  assert.equal(gameSystem().key, 'cairn');
  assert.deepEqual(statKeys(), ['hp', 'strength', 'dexterity', 'willpower']);
  assert.deepEqual(saveKeys(), ['strength', 'dexterity', 'willpower']);
  assert.equal(statAbbr('dexterity'), 'DEX');
  assert.equal(statAbbr('armor'), 'armor');
  assert.deepEqual(conditionKeys(), ['deprived', 'panicked', 'dead']);
  assert.deepEqual(conditionsWith(ZERO_HP), ['panicked']);
  assert.equal(saveDie(), 20);
  assert.ok(saveSucceeds(12, 12) && !saveSucceeds(13, 12));
});

test("Cairn's slots: petty takes none, bulky two, coins from 100gp one", () => {
  assert.deepEqual(
    [[], ['bulky'], ['petty'], ['petty', 'bulky']].map((tags) => itemSize(item(tags))),
    [1, 2, 0, 0],
  );
  assert.deepEqual(sizeTags(), ['petty', 'bulky']);
  const carried = [item(), item(['bulky']), item(['petty']), item([], { location: 1 })];
  assert.equal(occupiedMainSlots(carried), 3);
  assert.deepEqual(
    [null, 99, 100, 5000].map((gold) => occupiedMainSlots(carried, gold)),
    [3, 3, 4, 4],
  );
  assert.ok(coinsTakeASlot(100) && !coinsTakeASlot(99));
  assert.equal(slotsUsed(carried, 1), 1);
  assert.equal(slotsUsed([{ location: 0 }], 0), 0); // No tags: the sheet never counted it.
  assert.equal(mainSlots(), 10);
  assert.deepEqual(defaultContainers(), [{ name: 'Main', slots: 10, id: 0 }]);
  assert.ok(isFatigue({ name: 'Fatigue' }) && !isFatigue({ name: 'Rope' }));
  assert.deepEqual(fatigueItem(), { name: 'Fatigue', location: 0, tags: [] });
  assert.deepEqual(itemTagGroups()[0], ['bulky', 'petty']);
});

test("Cairn's armor and HP: at most 3 armor, 0 HP when full or Panicked, no rest while Deprived, d4 attacks", () => {
  assert.deepEqual(armorTags(), ['1 Armor', '2 Armor', '3 Armor']);
  assert.equal(armorValue([item(['1 Armor']), item(['2 Armor'])]), 3);
  assert.equal(armorValue([item(['2 Armor'], { location: 1 })]), 0);
  assert.equal(itemArmor(item(['1 Armor'], { name: 'Sloth-Tarp' })), 0);
  assert.equal(itemArmor(item(['1 Armor'], { name: 'Sloth-Tarp', armor_active: true })), 1);
  assert.equal(armorValue([item(['1 Armor'])], 1), 2);
  assert.deepEqual(
    [9, 10, 12].map((slots) => effectiveHp(4, slots, [])),
    [4, 0, 0],
  );
  assert.equal(effectiveHp(4, 0, ['panicked']), 0);
  assert.equal(effectiveHp(4, 0, { deprived: true, panicked: false }), 4);
  assert.ok(!canRecover(['deprived']) && canRecover(['panicked']));
  assert.equal(attackDie(['panicked']), 4);
  assert.equal(attackDie([]), null);
  assert.ok(hasEffect({ panicked: true }, ZERO_HP));
});

test('without a system the engine plays the plainest rules, and has no system of its own', () => {
  withSystem(null, () => {
    useSystem(null);
    assert.equal(gameSystem().key, '');
    assert.deepEqual(statKeys(), ['hp']);
    assert.equal(itemSize(item(['bulky'])), 1);
    assert.equal(armorValue([item(['1 Armor'])]), 0);
    assert.equal(effectiveHp(5, 99, ['anything']), 5);
    assert.equal(attackDie(['anything']), null);
    assert.equal(fatigueItem(), null);
  });
});

test('the page says which system it plays, with its own stats and labels', () => {
  const original = globalThis.document;
  const lucky = {
    key: 'lucky',
    hp: { key: 'hp', abbr: 'HP', label: 'PG' },
    attributes: [
      { key: 'strength', abbr: 'STR', label: 'FUE', save: true },
      { key: 'luck', abbr: 'LCK', label: 'SUE', save: true },
    ],
    conditions: [],
    save: { die: 20, under: false },
  };
  let text = JSON.stringify(lucky);
  globalThis.document = { getElementById: (id) => (id === 'game-system' ? { textContent: text } : null) };
  useSystem(null);
  try {
    assert.equal(gameSystem().key, 'lucky');
    assert.deepEqual(statKeys(), ['hp', 'strength', 'luck']);
    assert.deepEqual(
      stats().map((stat) => stat.label),
      ['PG', 'FUE', 'SUE'],
    );
    assert.ok(saveSucceeds(15, 12) && !saveSucceeds(3, 12)); // Lucky's saves roll over.
    assert.equal(mainSlots(), 10); // What the page doesn't say is the plainest rule.
    text = '{not json'; // A down block: the plainest rules, not another system's.
    assert.equal(gameSystem().key, '');
  } finally {
    globalThis.document = original;
    useSystem(CAIRN);
  }
});

test("a system's own rule in JavaScript, for what its data can't say", () => {
  withSystem({ ...CAIRN, key: 'heavy' }, () => {
    registerRules('heavy', { itemSize: (item, base) => (item.tags.includes('heavy') ? 3 : base(item)) });
    assert.equal(itemSize(item(['heavy'])), 3);
    assert.equal(itemSize(item(['bulky'])), 2); // The rest is the generic rule over its data.
    assert.equal(occupiedMainSlots([item(['heavy']), item()]), 4);
  });
  assert.equal(itemSize(item(['heavy'])), 1); // Only that system's.
});

// A fork's system that is only data (test_kettlewright_forks.py's Grim): modifiers, a DR,
// a capacity from Strength, armor as a die.
const GRIM = {
  ...CAIRN,
  key: 'grim',
  attributes: [
    { key: 'strength', abbr: 'STR', label: 'STR', save: true, minimum: -3, maximum: 3, has_max: false },
    { key: 'speed', abbr: 'SPD', label: 'SPD', save: true, minimum: -3, maximum: 3, has_max: false },
  ],
  inventory: {
    ...CAIRN.inventory,
    capacity_from: ['strength', 8],
    overload_penalty: [
      ['strength', 2],
      ['speed', 2],
    ],
  },
  armor: {
    tags: [['heavy armor', 3]],
    maximum: 3,
    needs_activating: [],
    shown: [
      [1, '-d2'],
      [3, '-d6'],
    ],
  },
  save: { die: 20, under: true, target: 12, targets: [8, 10, 12, 14] },
  features: [],
  warden_rolls: [{ key: 'reaction', label: 'Reaction', notation: '2d6' }],
  conditions: [
    { key: 'down', label: 'Down', effects: ['zero_hp'] },
    { key: 'dead', label: 'Dead', effects: ['out_of_play'] },
  ],
  thresholds: [
    { stat: 'hp', condition: 'down', at_most: 0, at_least: null },
    { stat: 'hp', condition: 'dead', at_most: -1, at_least: null },
  ],
};

test("a fork's system: modifiers, tests against a DR, capacity from a stat, armor as a die", () => {
  withSystem(GRIM, () => {
    assert.deepEqual(statBounds('speed', 1), [-3, 3]);
    assert.deepEqual(statBounds('hp', 5), [0, 5]);
    assert.equal(testTarget('strength'), 12);
    assert.equal(testTarget('strength', true), 14);
    assert.equal(testTarget('strength', false, 8), 8);
    assert.ok(testSucceeds(10, 2) && !testSucceeds(9, 2) && testSucceeds(9, 2, 10));
    assert.equal(mainCapacity([{ id: 0, slots: 10 }], { strength: -1 }), 7);
    assert.equal(armorLabel(armorValue([item(['heavy armor'])])), '-d6');
    assert.equal(hasFeature('marketplace'), false);
    assert.deepEqual(
      wardenRolls().map((roll) => roll.key),
      ['reaction'],
    );
  });
  // Cairn: saves roll under the stat, the container's slots, armor as a number, every feature.
  assert.equal(testTarget('strength'), null);
  assert.ok(testSucceeds(7, 12) && !testSucceeds(13, 12));
  assert.equal(mainCapacity([{ id: 0, slots: 10 }], { strength: 3 }), 10);
  assert.equal(armorLabel(2), '2');
  assert.ok(hasFeature('marketplace') && hasFeature('make_camp'));
  assert.deepEqual(
    wardenRolls().map((roll) => roll.key),
    ['reaction', 'fate'],
  );
});

test("stats switch conditions on at a threshold, and every rule can be a system's own", () => {
  withSystem(GRIM, () => {
    assert.deepEqual(conditionsReached({ hp: 3 }), []);
    assert.deepEqual(conditionsReached({ hp: 0 }), ['down']);
    assert.deepEqual(conditionsReached({ hp: -2 }), ['down', 'dead']);
    // A rule data can't say, in the system's rules.js: here, tests are harder in the dark.
    registerRules('grim', { testTarget: (key, overloaded, target, base) => base(key, overloaded, target) + 1 });
    assert.equal(testTarget('speed'), 13);
    assert.equal(testTarget('speed', true), 15);
  });
  assert.deepEqual(conditionsReached({ hp: 0 }), []); // Cairn has no thresholds.
  assert.equal(testTarget('strength'), null);
});

test("a system's scores, coins by the hundred and an armor class", () => {
  withSystem(
    {
      ...CAIRN,
      key: 'scored',
      score_modifiers: [
        [3, -4],
        [5, -3],
        [7, -2],
        [9, -1],
        [11, 0],
        [13, 1],
        [15, 2],
        [17, 3],
        [99, 4],
      ],
      inventory: {
        ...CAIRN.inventory,
        gold_slot_from: null,
        capacity_from: ['strength', 0],
        capacity_minimum: 10,
        coins_per_slot: 100,
        coins_free: 100,
      },
      armor: {
        tags: [['shield', 2]],
        maximum: null,
        needs_activating: [],
        shown: [],
        base: 10,
        base_stat: 'dexterity',
        sets: [
          ['leather', 11, true],
          ['plate', 15, false],
        ],
      },
    },
    () => {
      assert.deepEqual(
        [3, 10, 15, 18].map((score) => statModifier('strength', score)),
        [-4, 0, 2, 4],
      );
      assert.deepEqual([100, 101, 250].map(coinSlots), [0, 1, 2]);
      assert.equal(occupiedMainSlots([item()], 250), 3);
      assert.equal(mainCapacity([], { strength: 8 }), 10);
      assert.equal(armorValue([], 0, { dexterity: 14 }), 12);
      assert.equal(armorValue([item(['leather']), item(['shield'])], 0, { dexterity: 14 }), 15);
      assert.equal(armorValue([item(['plate'])], 0, { dexterity: 14 }), 15);
    },
  );
  assert.equal(statModifier('strength', 12), 12); // Without a table: the stat itself.
  assert.deepEqual([99, 100, 900].map(coinSlots), [0, 1, 1]); // Cairn: one, from 100gp.
  assert.equal(armorValue([item(['2 Armor']), item(['3 Armor'])]), 3);
});
