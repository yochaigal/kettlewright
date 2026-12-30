// The hand-drawn hexes: every terrain has drawings, the same each time, that stay in their hex.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { edgeInk, terrainInk, variantOf } from '../../app/static/src/js/maps/hex_ink.js';
import { TERRAINS } from '../../app/static/src/js/maps/hexes.js';

const pointsOf = (layers) => layers.flatMap((layer) => layer.shapes.flat());

test('every terrain has drawings of its own, the same each time', () => {
  for (const terrain of TERRAINS) {
    assert.ok(readFileSync(new URL(`../../app/static/icons/terrain/${terrain}.svg`, import.meta.url), 'utf8')); // Its button's.
    const drawings = Array.from({ length: 8 }, (_, variant) => JSON.stringify(terrainInk(terrain, variant)));
    assert.equal(new Set(drawings).size, 8);
    assert.equal(JSON.stringify(terrainInk(terrain, 3)), drawings[3]);
  }
  assert.deepEqual(terrainInk('nowhere'), []);
});

test('a drawing stays in its hex, clear of the number at the top', () => {
  for (const terrain of TERRAINS)
    for (let variant = 0; variant < 8; variant++)
      for (const [x, y] of pointsOf(terrainInk(terrain, variant))) {
        assert.ok(Math.hypot(x, y) < 1, `${terrain} ${variant}: ${x}, ${y}`);
        assert.ok(y > -0.62, `${terrain} ${variant} reaches the number: ${y}`);
      }
});

test("a hex's side runs from corner to corner", () => {
  for (let variant = 0; variant < 12; variant++) {
    const points = pointsOf(edgeInk(variant)),
      xs = points.map(([x]) => x);
    assert.ok(Math.min(...xs) <= 0 && Math.max(...xs) >= 1);
    assert.ok(points.every(([, y]) => Math.abs(y) < 0.05));
  }
});

test('neighbouring hexes rarely share a drawing, and every drawing is used', () => {
  const used = new Set();
  let same = 0;
  for (let col = 0; col < 12; col++)
    for (let row = 0; row < 12; row++) {
      const variant = variantOf(col, row);
      used.add(variant);
      if (variant === variantOf(col + 1, row)) same++;
      if (variant === variantOf(col, row + 1)) same++;
    }
  assert.equal(used.size, 8);
  assert.ok(same < 60, `${same} of 288`);
});
