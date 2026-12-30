// Hex maps (#520): the grid's maths (the same as app/lib/hexes.py), the fog over whole hexes and the travel log.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  adjacent,
  center,
  neighbours,
  defaultGrid,
  fogCovers,
  gridBounds,
  hexCovered,
  hexLabel,
  inHex,
  keyAt,
  keysAlong,
  nameLines,
  paintMarks,
  placeLabels,
  paintGrid,
  remapPoint,
  spotInHex,
  TERRAINS,
  TERRAIN_PAPER,
} from '../../app/static/src/js/maps/hexes.js';
import { travelEntries } from '../../app/static/src/js/alpine/components/party-map.js';

const fogSource = readFileSync(new URL('../../app/static/src/js/maps/whiteboard_fog.js', import.meta.url), 'utf8');
const { paintFog } = await import(`data:text/javascript;base64,${Buffer.from(fogSource).toString('base64')}`);

for (const orientation of ['flat', 'pointy']) {
  test(`every ${orientation}-top hex centre and corner side is in its own hex`, () => {
    const grid = { ...defaultGrid(), orientation };
    for (let col = 0; col < grid.cols; col++)
      for (let row = 0; row < grid.rows; row++) {
        const [x, y] = center(grid, col, row);
        assert.equal(keyAt(grid, x, y), `${col},${row}`);
        assert.equal(keyAt(grid, x + grid.size * 0.4, y - grid.size * 0.4), `${col},${row}`);
      }
    assert.equal(keyAt(grid, -500, -500), ''); // Outside the grid.
    // The bounds hold the whole grid, and no more than a hex around it.
    const [, , width, height] = gridBounds(grid),
      [lx, ly] = center(grid, grid.cols - 1, grid.rows - 1);
    assert.ok(lx < width && ly < height && width - lx <= grid.size * 1.01 && height - ly <= grid.size * 1.8);
  });
}

test('the Python and JavaScript grids agree', () => {
  // app/lib/hexes.py center(default_grid(), 3, 2) and its pointy-top twin.
  assert.deepEqual(center(defaultGrid(), 3, 2).map(Math.round), [330, 312]);
  assert.deepEqual(center({ ...defaultGrid(), orientation: 'pointy' }, 3, 2).map(Math.round), [364, 240]);
});

test('hexes are numbered from 0101 and neighbours are one step apart', () => {
  assert.equal(hexLabel('2,9'), '0310');
  assert.equal(hexLabel('nope'), '');
  const grid = defaultGrid();
  assert.equal(adjacent(grid, '2,2', '3,2'), true);
  assert.equal(adjacent(grid, '2,2', '2,3'), true);
  assert.equal(adjacent(grid, '2,2', '4,2'), false);
  assert.equal(adjacent(grid, null, '4,2'), false);
});

test('a pin keeps its spot in its hex when the hexes change size or shape', () => {
  const old = defaultGrid(),
    next = { ...old, size: 90, orientation: 'pointy' };
  const [x, y] = center(old, 5, 4);
  const [nx, ny] = remapPoint(old, next, x + 10, y - 5);
  assert.equal(keyAt(next, nx, ny), '5,4');
  assert.ok(Math.abs(nx - (center(next, 5, 4)[0] + 15)) < 0.01);
});

test('pins put in a hex take its centre, then go around it', () => {
  const grid = defaultGrid(),
    spots = [0, 1, 2, 3, 4, 5, 6].map((i) => spotInHex(grid, '4,4', i));
  assert.deepEqual(spots[0], center(grid, 4, 4).map(Math.round));
  assert.equal(new Set(spots.map(String)).size, 7);
  assert.ok(spots.every(([x, y]) => inHex(grid, '4,4', { x, y })));
});

test("the fog over a hex follows the Warden's brushes and hexes in order", () => {
  const grid = defaultGrid(),
    [x, y] = center(grid, 3, 3);
  const fog = { enabled: true, base: 'covered', strokes: [] };
  assert.equal(hexCovered(fog, grid, '3,3'), true);
  fog.strokes.push({ type: 'reveal_hex', hexes: ['3,3'] });
  assert.equal(hexCovered(fog, grid, '3,3'), false);
  fog.strokes.push({
    type: 'cover',
    radius: 20,
    points: [
      [x - 40, y],
      [x + 40, y],
    ],
  });
  assert.equal(hexCovered(fog, grid, '3,3'), true);
  fog.strokes.push({ type: 'reveal', radius: 5, points: [[x, y]] });
  assert.equal(hexCovered(fog, grid, '3,3'), false);
  assert.equal(fogCovers({ ...fog, enabled: false }, grid, x, y), false);
  assert.equal(
    hexCovered({ enabled: true, base: 'clear', strokes: [{ type: 'cover_hex', hexes: ['1,1'] }] }, grid, '1,1'),
    true,
  );
});

test('fog draws whole hexes only on a hex map', () => {
  const calls = [];
  const ctx = new Proxy(
    {},
    {
      get: (obj, key) => obj[key] || ((...args) => calls.push([key, ...args])),
      set(obj, key, value) {
        obj[key] = value;
        calls.push([key, value]);
        return true;
      },
    },
  );
  const fog = {
    enabled: true,
    base: 'covered',
    strokes: [
      { type: 'reveal_hex', hexes: ['1,1'] },
      { type: 'cover_hex', hexes: ['1,1'] },
    ],
  };
  const traced = [];
  paintFog(ctx, 100, 100, fog, { zoom: { value: 1 }, scrollX: 0, scrollY: 0 }, 1, '#000', {
    trace: (_ctx, keys) => traced.push(keys),
  });
  assert.deepEqual(traced, [['1,1'], ['1,1']]);
  assert.deepEqual(
    calls.filter((call) => call[0] === 'globalCompositeOperation').map((call) => call[1]),
    ['source-over', 'destination-out', 'source-over', 'source-over'],
  );
  calls.length = 0;
  paintFog(ctx, 100, 100, fog, { zoom: { value: 1 }, scrollX: 0, scrollY: 0 }, 1, '#000'); // The whiteboard: no hexes.
  assert.equal(calls.filter((call) => call[0] === 'fill').length, 0);
});

test("the travel log lists moves newest first, with each hex's number and name", () => {
  const grid = { ...defaultGrid(), cells: { '2,3': { terrain: 'hills', name: 'Barrows' } } };
  const entries = travelEntries(
    {
      hex: '2,3',
      log: [
        { hex: '2,3', at: '2026-12-03T10:00:00+00:00', by: 'ann' },
        { hex: '1,3', at: '2026-12-03T09:00:00+00:00', by: 'warden' },
      ],
    },
    grid,
  );
  assert.deepEqual(
    entries.map(({ label, name, by }) => [label, name, by]),
    [
      ['0304', 'Barrows', 'ann'],
      ['0204', '', 'warden'],
    ],
  );
  assert.deepEqual(travelEntries(null, grid), []);
});

test('a quick drag paints every hex it crosses, in order, and none outside the grid', () => {
  for (const orientation of ['flat', 'pointy']) {
    const grid = { ...defaultGrid(), orientation };
    const [a, b] = [center(grid, 1, 4), center(grid, 9, 4)];
    const keys = keysAlong(grid, a, b);
    assert.equal(keys[0], '1,4');
    assert.equal(keys.at(-1), '9,4');
    // Neighbours all the way: no hex skipped between two pointer events.
    for (let i = 1; i < keys.length; i++) {
      assert.ok(adjacent(grid, keys[i - 1], keys[i]), `${keys[i - 1]} -> ${keys[i]}`);
    }
    assert.deepEqual(keysAlong(grid, a, a), ['1,4']);
    assert.deepEqual(keysAlong(grid, [-900, -900], [-800, -900]), []);
  }
});

test('the hexes next to one are its six neighbours, fewer at the edge', () => {
  for (const orientation of ['flat', 'pointy']) {
    const grid = { ...defaultGrid(), orientation };
    const around = neighbours(grid, '5,5');
    assert.equal(around.length, 6);
    assert.ok(around.every((key) => adjacent(grid, '5,5', key)));
    assert.equal(neighbours(grid, '0,0').length, 2); // A corner.
    assert.deepEqual(neighbours(grid, 'nowhere'), []);
  }
});

// What drawing needs of a browser, recording the calls.
const recorder = (calls) =>
  new Proxy(
    { measureText: (text) => ({ width: text.length * 7 }) },
    {
      get: (obj, key) => obj[key] || ((...args) => calls.push([key, ...args])),
      set(obj, key, value) {
        obj[key] = value;
        return true;
      },
    },
  );

// The hexes' sides are drawn with canvas paths.
globalThis.Path2D = class {
  moveTo() {}
  lineTo() {}
  closePath() {}
};

test("a hex's name is drawn over the hexes around it, so they do not cut it off", () => {
  for (const orientation of ['flat', 'pointy']) {
    const calls = [];
    const grid = {
      ...defaultGrid(),
      orientation,
      cols: 4,
      rows: 4,
      cells: { '1,1': { terrain: 'forest', name: 'Mirror Tarn' } },
    };
    paintGrid(recorder(calls), 400, 400, grid, { scrollX: 0, scrollY: 0, zoom: { value: 1 } });
    const name = calls.findIndex((call) => call[0] === 'fillText' && call[1] === 'Mirror Tarn');
    assert.ok(name > 0);
    assert.equal(calls.filter((call) => call[0] === 'fill' && call.length === 1).length, 17); // Every hex's paper, and the name's.
    assert.ok(calls.every((call, i) => call[0] !== 'fill' || i < name));
  }
});

test("a terrain is only its hex's colour, on the map and on its button", () => {
  const css = readFileSync(new URL('../../app/static/src/css/campaigns.css', import.meta.url), 'utf8');
  const painted = (cells, dark) => {
    const calls = [],
      fills = [];
    const ctx = recorder(calls);
    ctx.fill = (path) => path || fills.push(ctx.fillStyle); // Not the sides, which fill a path.
    const grid = { ...defaultGrid(), cols: 3, rows: 3, cells };
    paintGrid(ctx, 400, 400, grid, { scrollX: 0, scrollY: 0, zoom: { value: 1 } }, { dark });
    return { fills, calls: calls.map(([name]) => name) };
  };
  for (const terrain of TERRAINS)
    for (const dark of [false, true]) {
      const bare = painted({}, dark),
        one = painted({ '1,1': { terrain } }, dark),
        colour = TERRAIN_PAPER[terrain][dark ? 'dark' : 'light'];
      assert.deepEqual(one.calls, bare.calls); // Nothing more is drawn in it.
      assert.deepEqual(
        one.fills.filter((fill, i) => fill !== bare.fills[i]),
        [colour],
      );
      assert.ok(css.includes(`${dark ? 'body.dark-mode ' : ''}[data-terrain="${terrain}"] {--terrain:${colour};}`));
    }
});

test('a long name takes two lines of about the same width, and only then is it cut short', () => {
  const measure = (text) => text.length;
  assert.deepEqual(nameLines('Old Wood', 12, measure), ['Old Wood']);
  assert.deepEqual(nameLines('The Illuminated Circle', 16, measure), ['The Illuminated', 'Circle']);
  assert.deepEqual(nameLines('Bridge of the Three Sleeping Giants', 12, measure), ['Bridge of t…', 'Sleeping Gi…']);
  assert.deepEqual(nameLines('Frostspineholm', 10, measure), ['Frostspin…']);
});

test('labels keep off pins and one another, and stay on the map', () => {
  const size = 60,
    label = { width: 100, height: 30 },
    bounds = [0, 0, 600, 600];
  const at = (labels, avoid = []) => placeLabels(labels, size, avoid, bounds);
  // At the foot of its hex; over its head when a pin is at its foot.
  assert.deepEqual(at([{ x: 300, y: 300, ...label }], [[300, 300]])[0], [250, 321.6]);
  assert.ok(at([{ x: 300, y: 300, ...label }], [[300, 340]])[0][1] + label.height < 300);
  const [[x0, y0], [x1, y1]] = at([
    { x: 300, y: 300, ...label },
    { x: 330, y: 310, ...label },
  ]);
  assert.ok(Math.abs(x0 - x1) >= label.width || Math.abs(y0 - y1) >= label.height);
  assert.deepEqual(at([{ x: 10, y: 590, ...label }])[0], [0, 570]);
});

test("a covered hex's name is not written for players, not even over the hexes around it", () => {
  const grid = { ...defaultGrid(), cells: { '1,1': { name: 'Mirror Tarn' }, '4,4': { name: 'Old Wood' } } };
  const fog = { enabled: true, base: 'covered', strokes: [{ type: 'reveal_hex', hexes: ['4,4'] }] };
  const written = (options) => {
    const calls = [];
    paintMarks(recorder(calls), 900, 900, grid, { scrollX: 0, scrollY: 0, zoom: { value: 1 } }, options);
    return calls.filter((call) => call[0] === 'fillText').map((call) => call[1]);
  };
  assert.deepEqual(written({ names: true, hidden: (key) => hexCovered(fog, grid, key) }), ['Old Wood']);
  assert.deepEqual(written({ names: true }), ['Mirror Tarn', 'Old Wood']);
  assert.deepEqual(written({}), []);
});
