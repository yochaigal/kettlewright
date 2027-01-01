import test from 'node:test';
import assert from 'node:assert/strict';
import { hpShare } from '../../app/static/src/js/live_card.js';
import { markBar, placeToShow, rollTime } from '../../app/static/src/js/party_page.js';

test('HP is a share of its maximum, never outside the bar', () => {
  assert.equal(hpShare('3', '4'), '75%');
  assert.equal(hpShare('', '4'), '0%'); // The field is empty while a number is typed.
  assert.equal(hpShare('9', '4'), '100%');
  assert.equal(hpShare('-2', '4'), '0%');
  assert.equal(hpShare('3', '0'), null);
  assert.equal(hpShare('3', ''), null);
});

test('a linked action wins over where the party was last', () => {
  const places = ['wilderness', 'dungeon'];
  assert.equal(placeToShow(null, null, places), 'wilderness');
  assert.equal(placeToShow(null, 'dungeon', places), 'dungeon');
  assert.equal(placeToShow('wilderness', 'dungeon', places), 'wilderness');
  assert.equal(placeToShow(null, 'moon', places), 'wilderness'); // Stored by something else.
});

function bar(...tabs) {
  const button = (partyTab) => ({
    dataset: { partyTab },
    current: false,
    setAttribute(name) {
      if (name === 'aria-current') this.current = true;
    },
    removeAttribute(name) {
      if (name === 'aria-current') this.current = false;
    },
  });
  const buttons = tabs.map(button);
  const more = button('more');
  return {
    querySelector: () => more,
    querySelectorAll: () => buttons,
    current: () => [...buttons, more].filter((item) => item.current).map((item) => item.dataset.partyTab),
  };
}

test('the bar marks the section on show, or More for one only in its list', () => {
  const root = bar('characters-tab', 'journal-tab');
  markBar('journal-tab', root);
  assert.deepEqual(root.current(), ['journal-tab']);
  markBar('monsters-tab', root);
  assert.deepEqual(root.current(), ['more']);
  markBar('characters-tab', root);
  assert.deepEqual(root.current(), ['characters-tab']);
});

test('a page without a bar has nothing to mark', () => {
  assert.doesNotThrow(() => markBar('characters-tab', { querySelector: () => null }));
});

test("today's rolls show the time, older ones the date", () => {
  const now = new Date(2026, 4, 3, 20, 0);
  assert.match(rollTime(new Date(2026, 4, 3, 9, 5), now, 'en-US'), /^9:05\sAM$/);
  assert.equal(rollTime(new Date(2026, 4, 2, 21, 5), now, 'en-US'), '5/2/2026');
});
