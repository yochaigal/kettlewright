import test from 'node:test';
import assert from 'node:assert/strict';
import { holdStill, showsModal } from '../../app/static/src/js/motion.js';

// A tiny stand-in for an element: its own classes, whether it is laid out, and its descendants.
function fakeElement(classes, { shown = true, children = [] } = {}) {
  const own = new Set(classes);
  const element = {
    classList: { add: (name) => own.add(name), contains: (name) => own.has(name) },
    matches: (selector) =>
      selector
        .split(',')
        .map((part) => part.trim().slice(1))
        .some((name) => own.has(name)),
    getClientRects: () => (shown ? [{}] : []),
    querySelectorAll: (selector) =>
      children.flatMap((child) => [child, ...child.querySelectorAll('*')]).filter((child) => child.matches(selector)),
  };
  return element;
}

test('a container showing a modal card shows a modal', () => {
  const card = fakeElement(['modal-card']);
  assert.equal(showsModal(fakeElement(['inventory'], { children: [card] })), true);
});

test('a card inside a closed .modal (display: none) is not shown', () => {
  const card = fakeElement(['modal-card'], { shown: false });
  assert.equal(showsModal(fakeElement(['inventory'], { children: [card] })), false);
});

test('the target may be the card itself (outerHTML swaps)', () => {
  assert.equal(showsModal(fakeElement(['modal-card'])), true);
});

test('nothing to check without a target', () => {
  assert.equal(showsModal(null), false);
  assert.equal(showsModal({}), false);
});

test('holdStill marks the new card and backdrop, not the rest', () => {
  const card = fakeElement(['modal-card']);
  const backdrop = fakeElement(['modal-background']);
  const other = fakeElement(['button']);
  const root = fakeElement(['inventory'], { children: [backdrop, card, other] });
  holdStill(root);
  assert.equal(card.classList.contains('kw-no-enter'), true);
  assert.equal(backdrop.classList.contains('kw-no-enter'), true);
  assert.equal(other.classList.contains('kw-no-enter'), false);
  assert.equal(root.classList.contains('kw-no-enter'), false);
});
