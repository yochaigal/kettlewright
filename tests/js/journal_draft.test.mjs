import test from 'node:test';
import assert from 'node:assert/strict';
import {
  draftKey,
  hasWords,
  latestId,
  newCount,
  readDraft,
  seenKey,
  writeDraft,
} from '../../app/static/src/js/journal-draft.js';

const field = (name, value, extra = {}) => ({ name, value, type: 'text', tagName: 'INPUT', ...extra });
const radio = (value, checked) => field('as', value, { type: 'radio', checked });
const select = (name, value, options) => field(name, value, { tagName: 'SELECT', type: 'select-one', options });

test('a draft is kept per party and person', () => {
  assert.equal(draftKey(3, 7), 'kw-journal-draft-3-7');
  assert.notEqual(draftKey(3, 7), draftKey(3, 8));
  assert.equal(seenKey(3, 7), 'kw-journal-seen-3-7');
});

test('only a draft with words is worth asking about', () => {
  assert.equal(hasWords(null), false);
  assert.equal(hasWords({ as: 'c1', day: '4', text: '  \n' }), false);
  assert.equal(hasWords({ title: 'The ford' }), true);
  assert.equal(hasWords({ text: 'We crossed.' }), true);
});

test('reading a draft skips the token, the paging and unchosen voices', () => {
  const fields = [
    field('csrf_token', 'secret'),
    field('limit', '40'),
    field('by', 'c2'),
    radio('c1', false),
    radio('me', true),
    select('day', '-3', [{ value: '0' }, { value: '-3' }]),
    field('title', 'Eel'),
    field('text', 'Again.', { tagName: 'TEXTAREA', type: 'textarea' }),
    field('', 'unnamed'),
  ];
  assert.deepEqual(readDraft(fields), { as: 'me', day: '-3', title: 'Eel', text: 'Again.' });
});

test('writing a draft back leaves choices the form no longer offers', () => {
  const ada = radio('c1', true);
  const me = radio('me', false);
  const day = select('day', '0', [{ value: '0' }, { value: '-1' }]);
  const title = field('title', '');
  writeDraft([ada, me, day, title], { as: 'me', day: '-9', title: 'Old roads' });
  assert.equal(me.checked, true);
  assert.equal(day.value, '0');
  assert.equal(title.value, 'Old roads');

  const gone = radio('c1', true);
  writeDraft([gone], { as: 'c5' });
  assert.equal(gone.checked, true);
  writeDraft([day], { day: '-1' });
  assert.equal(day.value, '-1');
});

test('new entries are the others’ since the last visit', () => {
  const entries = [
    { id: 9, mine: false },
    { id: 8, mine: true },
    { id: 6, mine: false },
    { id: 4, mine: false },
  ];
  assert.equal(newCount(entries, 5), 2);
  assert.equal(newCount(entries, 0), 3);
  assert.equal(newCount(entries, 9), 0);
  assert.equal(latestId(entries), 9);
  assert.equal(latestId([]), 0);
});
