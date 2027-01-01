import assert from 'node:assert/strict';
import test from 'node:test';

import { connection } from '../../app/static/src/js/live_connection.js';
import { openSection, panelWith } from '../../app/static/src/js/party_sections.js';

// A panel whose section hasn't come: answer() is what the server says when it is asked for.
function party(id, answer) {
  const place = {
    dataset: { section: `/party/1/section/${id}`, loading: 'Loading…', error: 'Open it again.' },
    textContent: '',
  };
  const panel = { id, querySelector: () => (panel.shown ? null : place) };
  const asked = [];
  globalThis.fetch = async (url) => {
    asked.push(url);
    return answer(asked.length);
  };
  globalThis.htmx = {
    swap(target, html, how) {
      assert.equal(target, place);
      assert.deepEqual(how, { swapStyle: 'outerHTML' });
      panel.shown = html;
    },
  };
  return { panel, place, asked };
}
const page = (html) => ({ ok: true, redirected: false, text: async () => html });

test('a section is asked for once, when it is first opened', async () => {
  const { panel, asked } = party('jobs', () => page('<p>Jobs</p>'));
  // The finger goes down on its tab, and the click comes while it is on its way.
  assert.deepEqual(await Promise.all([openSection(panel), openSection(panel)]), [true, true]);
  assert.equal(panel.shown, '<p>Jobs</p>');
  assert.equal(await openSection(panel), false);
  assert.deepEqual(asked, ['/party/1/section/jobs']);
});

test('one that could not be loaded says so, and comes the next time it is opened', async () => {
  for (const failure of [{ ok: false }, { ok: true, redirected: true }, null]) {
    const { panel, place, asked } = party('monsters', (time) => {
      if (time > 1) return page('<p>Monsters</p>');
      if (!failure) throw new TypeError('No connection');
      return failure;
    });
    assert.equal(await openSection(panel), false);
    assert.equal(place.textContent, 'Open it again.');
    assert.equal(await openSection(panel), true);
    assert.equal(panel.shown, '<p>Monsters</p>');
    assert.equal(asked.length, 2);
  }
});

test('what changed while it was on its way is asked for again', async () => {
  for (const [news, times] of [
    [false, 0],
    [true, 1],
  ]) {
    const { panel } = party('roll-history', () => {
      if (news) connection.revision.told();
      return page('<p>Rolls</p>');
    });
    let renewed = 0;
    await openSection(panel, () => (renewed += 1));
    assert.equal(renewed, times);
  }
});

test('a link to something in a section finds its panel before the section has come', () => {
  const panels = [
    { id: 'characters', dataset: {} },
    { id: 'procedures', dataset: { holds: 'travel' } },
    { id: 'journal', dataset: { holds: 'journal-entry-' } },
  ];
  assert.equal(panelWith('journal', panels).id, 'journal');
  assert.equal(panelWith('journal-entry-12', panels).id, 'journal');
  assert.equal(panelWith('travel', panels).id, 'procedures');
  assert.equal(panelWith('', panels), undefined);
  assert.equal(panelWith('party-gear-title', panels), undefined);
});
