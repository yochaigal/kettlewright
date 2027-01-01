// A character's numbers, written from the news or the answer that brings them (app/lib/live_card.py).
import test from 'node:test';
import assert from 'node:assert/strict';
import { cardIn, hpShare, outdated, withCards, writeMember, writeSheet } from '../../app/static/src/js/live_card.js';

let clock = 0;
const card = (changes = {}) => ({
  id: 7,
  at: ['server', ++clock],
  state: 'deprived',
  stats: { hp: [3, 8, '3/8'], strength: [12, 14, '12/14'] },
  hp: 3,
  armor: '1',
  gold: 40,
  free: 2,
  board: { stats: { stats: { hp: [3, 8] }, armor: 1 }, rollActors: { hp: [3, 8], weapons: [] } },
  ...changes,
});
const input = (value, form = { dataset: {} }) => ({ value, defaultValue: value, max: '9', form });
const FREE = ['0 slots free', '1 slot free', '2 slots free'];

/** One of a member's numbers on the party page: to edit when it has a form, else only to read. */
function memberStat(key, form) {
  const text = { textContent: '' };
  const most = { textContent: '' };
  const style = new Map();
  if (form) {
    form.elements = { value: input('5', form) };
    form.querySelector = () => most;
  }
  return {
    dataset: { stat: key },
    style: { setProperty: (name, value) => style.set(name, value) },
    lastElementChild: text,
    querySelector: (selector) => (selector === 'form' ? form : text),
    shown: () => (form ? `${form.elements.value.value}${most.textContent}` : text.textContent),
    share: () => style.get('--hp'),
  };
}

function member(stats, state = 'deprived') {
  const slots = { textContent: '' };
  return {
    dataset: { state },
    querySelectorAll: () => stats,
    querySelector: () => slots,
    shown: () => [...stats.map((stat) => stat.shown()), slots.textContent],
  };
}

test('a character on the party page shows the numbers of its card', () => {
  const read = [memberStat('hp'), memberStat('strength'), memberStat('armor'), memberStat('gold')];
  const reader = member(read);
  assert.equal(writeMember(reader, card(), FREE), true);
  assert.deepEqual(reader.shown(), ['3/8', '12/14', '1', 40, '2 slots free']);
  assert.equal(read[0].share(), '38%');
  const edits = [memberStat('hp', { dataset: {} }), memberStat('strength', { dataset: {} })];
  const player = member(edits);
  assert.equal(writeMember(player, card(), FREE), true);
  assert.deepEqual(player.shown(), ['3/8', '12/14', '2 slots free']);
  assert.equal(edits[0].querySelector('form').elements.value.max, 8);
});

test('a number somebody is writing stays as they left it, with its new limit', () => {
  for (const busy of [{ edited: 'true' }, { saving: 'true' }]) {
    const form = { dataset: busy };
    const hp = memberStat('hp', form);
    assert.equal(writeMember(member([hp]), card(), FREE), true);
    assert.equal(hp.shown(), '5/8');
    assert.equal(hp.share(), undefined);
    assert.equal(form.elements.value.max, 8);
  }
});

test('a page that says something else in words has to ask', () => {
  const stat = memberStat('hp');
  assert.equal(writeMember(member([stat], ''), card(), FREE), false);
  assert.equal(writeMember(member([stat]), card({ free: 30 }), FREE), false); // More than it has words for.
  assert.equal(stat.shown(), '');
  assert.equal(writeSheet({ dataset: { state: 'deprived panicked' } }, card()), false);
  assert.equal(writeSheet({ dataset: {} }, card({ state: '' })), false); // Its game system writes more than numbers.
});

test('a sheet shows the numbers of its card, to edit or only to read', () => {
  const armor = { lastChild: { data: '' } };
  const gold = { textContent: '' };
  const text = { firstChild: { data: '' }, span: { textContent: '' }, querySelector: () => text.span };
  const inputs = { strength: input('1'), strength_max: input('1', { dataset: { edited: 'true' } }) };
  const panel = {
    dataset: { state: 'deprived' },
    querySelector(selector) {
      if (selector === '#armor-counter') return armor;
      if (selector === '#gold-view-text') return gold;
      if (selector === '#hp-view-text') return text;
      return inputs[selector.replace('#character-quick-', '')] ?? null;
    },
  };
  // A full inventory: it has 3 HP, and they count as 0.
  assert.equal(writeSheet(panel, card({ hp: 0 })), true);
  assert.deepEqual([text.firstChild.data, text.span.textContent], ['0 ', '/ 8']);
  assert.deepEqual([inputs.strength.value, inputs.strength.defaultValue, inputs.strength.max], [12, 12, 14]);
  assert.equal(inputs.strength_max.value, '1'); // Still being written.
  assert.deepEqual([armor.lastChild.data, gold.textContent], [' 1', 40]);
});

test('HP is a share of its maximum, and no share without one', () => {
  assert.equal(hpShare(3, 8), '38%');
  assert.equal(hpShare('', 8), '0%');
  assert.equal(hpShare(12, 8), '100%');
  assert.equal(hpShare(3, 0), null);
});

test('of two cards the later save’s stays, whichever comes first', () => {
  const at = (server, time, id = 1) => outdated({ id, at: [server, time] });
  assert.equal(at('a', 10), false);
  assert.equal(at('a', 12), false);
  assert.equal(at('a', 11), true);
  assert.equal(at('a', 12), false); // The same one, for another part of the page.
  assert.equal(at('a', 11, 2), false); // Another character.
  assert.equal(at('b', 3), false); // The server started again, and so did its clock.
  assert.equal(at('b', 2), true);
});

test('an answer brings the card of the character it changed', () => {
  const answer = (header) => ({ headers: new Headers(header === null ? {} : { 'HX-Trigger': header }) });
  const cards = JSON.stringify({ 'character-cards': [{ id: 7, gold: 1 }], dice3d: {} });
  assert.deepEqual(cardIn(answer(cards), '7'), { id: 7, gold: 1 });
  assert.equal(cardIn(answer(cards), '8'), null);
  for (const header of [null, 'refresh-stats', '{"refresh-stats": true}'])
    assert.equal(cardIn(answer(header), '7'), null);
  assert.equal(cardIn(null, '7'), null); // The save failed.
});

test('the whiteboard puts the cards in what it knows', () => {
  const pet = { id: 'companion:7', stats: { hp: [2, 2] } };
  const known = {
    stats: [{ id: '7', name: 'Ada', state: 'deprived', stats: { hp: [5, 8] }, armor: 0 }, pet],
    rollActors: [{ id: '7', name: 'Ada', editable: true, hp: [5, 8], weapons: [{ name: 'Bow' }] }, pet],
    portraits: [{ id: '7', image: 'ada.webp' }],
  };
  const next = withCards(known, [card()]);
  assert.deepEqual(next, {
    stats: [{ id: '7', name: 'Ada', state: 'deprived', stats: { hp: [3, 8] }, armor: 1 }, pet],
    rollActors: [{ id: '7', name: 'Ada', editable: true, hp: [3, 8], weapons: [] }, pet],
    portraits: known.portraits,
  });
  assert.deepEqual(withCards(next, [card({ at: ['server', 1], board: null })]), next); // An earlier one, come late.
  assert.equal(withCards(known, [card({ state: '' })]), null);
  assert.equal(withCards(known, [card(), card({ id: 8 })]), null); // Someone it doesn't know.
  assert.equal(withCards(known, undefined), null);
  assert.equal(withCards(undefined, [card()]), null);
  assert.equal(withCards(null, [card()]), null);
});
