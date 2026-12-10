// A pin's summary beside a map (#611): the first paragraph of its article, cut short.
import test from 'node:test';
import assert from 'node:assert/strict';
import { pinSummary } from '../../app/static/src/js/maps/pin_summary.js';

test('the first paragraph, after headings and pictures, and whether there is more', () => {
  const body = '# Deadmill\n\n![The mill](mill.webp)\n\nA mill town on the\nnorth shore.\n\n## People\n- Old Mara';
  assert.deepEqual(pinSummary(body), { text: 'A mill town on the north shore.', more: true });
  assert.deepEqual(pinSummary('Just a note.'), { text: 'Just a note.', more: false });
  assert.deepEqual(pinSummary(''), { text: '', more: false });
  assert.deepEqual(pinSummary(null), { text: '', more: false });
});

test('a long paragraph is cut at a word, with an ellipsis', () => {
  const { text, more } = pinSummary('word '.repeat(100), 50);
  assert.ok(more && text.endsWith('…') && text.length <= 51);
  assert.ok(!text.includes('wor…'));
});
