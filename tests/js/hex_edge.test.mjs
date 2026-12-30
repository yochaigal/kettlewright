// The hexes' hand-drawn sides: the same each time, from corner to corner, and not all alike.
import test from 'node:test';
import assert from 'node:assert/strict';
import { EDGE_VARIANTS, edgeInk, edgeVariant } from '../../app/static/src/js/maps/hex_edge.js';

test("a hex's side runs from corner to corner, drawn the same each time", () => {
  const strokes = new Set();
  for (let variant = 0; variant < EDGE_VARIANTS; variant++) {
    const shapes = edgeInk(variant),
      points = shapes.flat(),
      xs = points.map(([x]) => x);
    assert.ok(Math.min(...xs) <= 0 && Math.max(...xs) >= 1);
    assert.ok(points.every(([, y]) => Math.abs(y) < 0.05));
    assert.deepEqual(edgeInk(variant), shapes);
    strokes.add(JSON.stringify(shapes));
  }
  assert.equal(strokes.size, EDGE_VARIANTS);
});

test('every stroke is used, and neighbouring hexes rarely share one', () => {
  const used = new Set();
  let same = 0;
  for (let col = 0; col < 12; col++)
    for (let row = 0; row < 12; row++) {
      const variant = edgeVariant(col, row, 0);
      used.add(variant);
      if (variant === edgeVariant(col + 1, row, 0)) same++;
      if (variant === edgeVariant(col, row + 1, 0)) same++;
    }
  assert.equal(used.size, EDGE_VARIANTS);
  assert.ok(same < 60, `${same} of 288`);
});
