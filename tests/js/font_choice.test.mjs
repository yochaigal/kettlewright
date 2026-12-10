import assert from 'node:assert/strict';
import test from 'node:test';

import { FONTS, applyFont, fontChoice } from '../../app/static/src/js/font-choice.js';

// A stand-in for <html>: only the attribute calls applyFont makes.
const root = () => {
  const attributes = new Map();
  return {
    attributes,
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: (name) => attributes.delete(name),
  };
};

test('the five fonts, Classic first; anything else is Classic', () => {
  assert.deepEqual(FONTS, ['classic', 'press', 'book', 'plain', 'readable']);
  assert.equal(fontChoice('readable'), 'readable');
  for (const value of [null, undefined, '', 'comic-sans', 'BOOK']) assert.equal(fontChoice(value), 'classic');
});

test('a font goes on the root as data-font, and Classic takes it off', () => {
  const html = root();
  assert.equal(applyFont(html, 'book'), 'book');
  assert.equal(html.attributes.get('data-font'), 'book');
  assert.equal(applyFont(html, 'nonsense'), 'classic');
  assert.equal(html.attributes.has('data-font'), false);
});
