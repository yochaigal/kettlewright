import test from 'node:test';
import assert from 'node:assert/strict';
import {
  MAX_TABS,
  closeTab,
  filterSections,
  linkedArticle,
  openTab,
  readTabs,
} from '../../app/static/src/js/maps/board_docs.js';

const tabs = (...ids) => ids.map((id) => ({ id, title: `Article ${id}` }));

test('an article opens once: opening it again goes to its tab', () => {
  let state = openTab({ open: [], active: 'search' }, tabs(1)[0]);
  state = openTab(state, tabs(2)[0]);
  assert.deepEqual(state, { open: tabs(1, 2), active: 2 });
  assert.deepEqual(openTab(state, { id: 1, title: 'Other words' }), { open: tabs(1, 2), active: 1 });
});

test('past the limit the oldest tab makes room', () => {
  let state = { open: [], active: 'search' };
  for (let id = 1; id <= MAX_TABS + 1; id++) state = openTab(state, { id, title: `${id}` });
  assert.equal(state.open.length, MAX_TABS);
  assert.equal(state.open[0].id, 2);
  assert.equal(state.active, MAX_TABS + 1);
});

test('closing the tab on show goes to its neighbour, and to the search after the last', () => {
  const state = { open: tabs(1, 2, 3), active: 2 };
  assert.equal(closeTab(state, 2).active, 3);
  assert.equal(closeTab({ ...state, active: 3 }, 3).active, 2);
  assert.equal(closeTab(state, 1).active, 2);
  assert.deepEqual(closeTab({ open: tabs(1), active: 1 }, 1), { open: [], active: 'search' });
  assert.equal(closeTab(state, 9), state);
});

test('saved tabs come back; anything else starts at the search', () => {
  const state = { open: tabs(1, 2), active: 2 };
  assert.deepEqual(readTabs(JSON.stringify(state)), state);
  assert.deepEqual(readTabs(JSON.stringify({ open: [{ id: 'x' }, null, ...tabs(4)], active: 7 })), {
    open: tabs(4),
    active: 'search',
  });
  for (const broken of [null, '', '{', '[]', '"a"']) assert.deepEqual(readTabs(broken), { open: [], active: 'search' });
});

test('only links to this site’s campaign articles open as tabs', () => {
  const site = 'https://kettlewright.test';
  assert.equal(linkedArticle('/campaigns/3/wiki/12/', site), 12);
  assert.equal(linkedArticle(`${site}/campaigns/3/wiki/12/#traps`, site), 12);
  assert.equal(linkedArticle('https://elsewhere.test/campaigns/3/wiki/12/', site), null);
  assert.equal(linkedArticle('/campaigns/3/wiki/', site), null);
  assert.equal(linkedArticle('https://', site), null);
});

test('the filter keeps what the party has not seen, and drops emptied sections', () => {
  const sections = [
    { title: 'One', items: [{ id: 1, revealed: true }] },
    { title: 'Two', items: [{ id: 2, revealed: true }, { id: 3, revealed: false }] }, // prettier-ignore
  ];
  assert.deepEqual(filterSections(sections, true), [{ title: 'Two', items: [{ id: 3, revealed: false }] }]);
  assert.equal(filterSections(sections, false).length, 2);
});
