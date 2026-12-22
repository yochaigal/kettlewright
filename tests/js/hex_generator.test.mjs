// A random hex map (#608): a generated realm (Cairn's Setting Seeds) dropped on a hex grid.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { generateResult, graphFromResult } from '../../app/static/src/js/content_generators.js';
import {
  fillHexes,
  generateHexMap,
  hexRealm,
  hexTerrain,
  terrainDie,
} from '../../app/static/src/js/maps/hex_generator.js';
import {
  TERRAINS,
  defaultGrid,
  distance,
  hexKey,
  hexLabel,
  keyAt,
  neighbours,
  parseKey,
} from '../../app/static/src/js/maps/hexes.js';

const data = {};
for (const name of ['dungeons', 'forests', 'realm', 'factions', 'npcs', 'names']) {
  Object.assign(
    data,
    JSON.parse(readFileSync(new URL(`../../system/cairn/content/generators/${name}.json`, import.meta.url))),
  );
}
function rng(seed) {
  return () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}

test('a terrain die reads as its terrain, difficulty and landmark, and paints a hex terrain of that difficulty', () => {
  assert.deepEqual(terrainDie("Forests. Difficulty: Tough. Landmark: Titan's Table.\n     "), {
    terrain: 'Forests',
    difficulty: 'Tough',
    landmark: "Titan's Table",
  });
  assert.equal(terrainDie('nonsense'), null);
  assert.equal(hexTerrain('Foothills', 'Easy'), 'plains'); // Easy ground stays Easy to cross.
  assert.equal(hexTerrain('Taiga', 'Tough'), 'forest');
  assert.equal(hexTerrain('Dunes', 'Tough'), 'desert');
  assert.equal(hexTerrain('Bogs', 'Perilous'), 'swamp');
  assert.equal(hexTerrain('Glaciers', 'Perilous'), 'tundra');
  assert.equal(hexTerrain('Mountains', 'Perilous'), 'mountains');
  assert.equal(hexTerrain('Something new', 'Perilous'), 'mountains');
  // Every terrain of the tables paints one of the map's terrains.
  const tables =
    data.Worldbuilding?.Realm?.Topography || Object.values(data).find((value) => value?.Topography)?.Topography;
  for (const [difficulty, rows] of Object.entries(tables.Terrain))
    for (const name of rows.Terrain) assert.ok(TERRAINS.includes(hexTerrain(name, difficulty)), name);
});

for (const orientation of ['flat', 'pointy'])
  test(`a generated ${orientation}-top hex region follows the Setting Seeds`, () => {
    for (let seed = 1; seed <= 15; seed++) {
      const result = generateResult(data, 'Worldbuilding', 'Realm', rng(seed));
      const grid = { ...defaultGrid(), orientation };
      const graph = hexRealm(graphFromResult(result, rng(seed), data), result, grid, rng(seed + 100));
      assert.deepEqual(graph, hexRealm(graphFromResult(result, rng(seed), data), result, grid, rng(seed + 100)));
      const cells = graph.hex_grid.cells;
      assert.equal(Object.keys(cells).length, grid.cols * grid.rows); // Every hex is painted.
      assert.ok(Object.values(cells).every((cell) => TERRAINS.includes(cell.terrain)));
      // Each terrain die's landmark names a hex; a river crosses the map.
      const landmarks = result.fields.Terrain.map(terrainDie).map((die) => die.landmark.slice(0, 80));
      const named = Object.values(cells)
        .map((cell) => cell.name)
        .filter(Boolean);
      assert.deepEqual([...new Set(named)].sort(), [...new Set(landmarks)].sort());
      assert.ok(Object.values(cells).some((cell) => cell.terrain === 'water'));
      // Every point of interest is on land, one to a hex, and the Heart is beside the water.
      assert.equal(graph.nodes.length, result.fields.POIs.length);
      const hexes = graph.nodes.map((node) => keyAt(grid, node.x, node.y));
      assert.equal(new Set(hexes).size, hexes.length);
      assert.ok(hexes.every((key) => key && cells[key].terrain !== 'water'));
      assert.ok(
        graph.nodes[0].is_heart && neighbours(grid, hexes[0]).some((key) => cells[key].terrain === 'water'),
        `seed ${seed}`,
      );
      assert.deepEqual(graph.edges, []);
      assert.equal(graph.kind, 'hex');
      assert.ok(!graph.children.some((child) => child.category === 'paths'));
    }
  });

// #652: the grid grew, and its new hexes had no terrain. Filling them leaves the painted ones as they were.
const DICE = [
  "Forests. Difficulty: Tough. Landmark: Titan's Table.",
  'Bogs. Difficulty: Perilous. Landmark: The Drowned Bell.',
  'Meadows. Difficulty: Easy. Landmark: Old Stones.',
];

test('filling a grown hex map paints only its empty hexes, as the zones beside them run on', () => {
  for (let seed = 1; seed <= 15; seed++) {
    const result = generateResult(data, 'Worldbuilding', 'Realm', rng(seed));
    const small = hexRealm(graphFromResult(result, rng(seed), data), result, defaultGrid(), rng(seed + 100)).hex_grid;
    small.cells['3,3'] = { name: 'A name, no terrain' };
    const grown = { ...small, cols: 24, rows: 18 };
    const cells = fillHexes(grown, DICE, rng(seed + 200));
    assert.deepEqual(cells, fillHexes(grown, DICE, rng(seed + 200)));
    for (const [key, cell] of Object.entries(small.cells)) if (cell.terrain) assert.deepEqual(cells[key], cell, key); // Painted hexes stay as they were.
    assert.equal(cells['3,3'].name, 'A name, no terrain');
    assert.ok(TERRAINS.includes(cells['3,3'].terrain));
    for (let col = 0; col < grown.cols; col++)
      for (let row = 0; row < grown.rows; row++)
        assert.ok(TERRAINS.includes(cells[hexKey(col, row)]?.terrain), hexKey(col, row));
    // A new hex beside the old map takes the terrain of a painted hex near it (never water: a river is not a lake).
    const painted = Object.entries(small.cells).filter(([, cell]) => cell.terrain && cell.terrain !== 'water');
    for (let row = 0; row < small.rows; row++) {
      const key = hexKey(small.cols, row);
      const near = painted.filter(([other]) => distance(grown, parseKey(key), parseKey(other)) <= 2);
      assert.ok(
        near.some(([, cell]) => cell.terrain === cells[key].terrain),
        `seed ${seed} ${key}`,
      );
    }
    // Far from the old map, new terrain dice land, their landmarks naming their hexes.
    const named = Object.values(cells).map((cell) => cell.name);
    assert.ok(
      ['The Drowned Bell', "Titan's Table", 'Old Stones'].some((name) => named.includes(name)),
      `seed ${seed}`,
    );
  }
});

test('filling an empty hex map rolls its zones from the terrain dice; a full map is left alone', () => {
  const grid = defaultGrid();
  const cells = fillHexes(grid, DICE, rng(7));
  assert.equal(Object.keys(cells).length, grid.cols * grid.rows);
  assert.deepEqual([...new Set(Object.values(cells).map((cell) => cell.terrain))].sort(), [
    'forest',
    'plains',
    'swamp',
  ]);
  assert.deepEqual(
    Object.values(cells)
      .map((cell) => cell.name)
      .filter(Boolean)
      .sort(),
    ['Old Stones', 'The Drowned Bell', "Titan's Table"],
  );
  assert.deepEqual(fillHexes({ ...grid, cells }, DICE, rng(8)), cells);
  // No dice and only water painted: the rest is plains, and the water stays where it was.
  const wet = fillHexes({ ...grid, cells: { '0,0': { terrain: 'water' } } }, [], rng(9));
  assert.equal(wet['0,0'].terrain, 'water');
  assert.ok(Object.entries(wet).every(([key, cell]) => key === '0,0' || cell.terrain === 'plains'));
});

test("a translated page's terrains paint the same hexes as their English names", () => {
  const realm = structuredClone(data.Realm);
  // As app/lib/translations.py sends them: the names translated, TerrainKeys back to the English ones.
  const TerrainKeys = { Bosques: 'Forests', Ciénagas: 'Bogs', Prados: 'Meadows' };
  const tables = { ...data, Realm: { ...realm, Topography: { ...realm.Topography, TerrainKeys } } };
  const translated = DICE.map((die) =>
    die.replace('Forests', 'Bosques').replace('Bogs', 'Ciénagas').replace('Meadows', 'Prados'),
  );
  const grid = defaultGrid();
  assert.deepEqual(fillHexes(grid, translated, rng(7), tables), fillHexes(grid, DICE, rng(7)));
  const draw = (Terrain, from) => hexRealm({ nodes: [] }, { fields: { Terrain } }, grid, rng(3), from).hex_grid;
  assert.deepEqual(draw(translated, tables), draw(DICE, data));
});

test('a realm of nothing but water has its points on islands', () => {
  const Terrain = ['Coral Reefs. Difficulty: Tough. Landmark: Algae Falls.'];
  const nodes = [{ is_heart: true }, {}, {}];
  for (let seed = 1; seed <= 15; seed++) {
    const { nodes: placed, hex_grid } = hexRealm({ nodes }, { fields: { Terrain } }, defaultGrid(), rng(seed));
    const hexes = placed.map((node) => keyAt(hex_grid, node.x, node.y));
    assert.equal(new Set(hexes).size, 3);
    for (const [key, cell] of Object.entries(hex_grid.cells))
      assert.equal(cell.terrain, hexes.includes(key) ? 'plains' : 'water');
  }
});

test("the Tools' hex map says which hex each landmark and point is in, with its map already drawn", () => {
  for (let seed = 1; seed <= 15; seed++) {
    const grid = { ...defaultGrid(), cols: 20, rows: 15 };
    const result = generateHexMap(data, rng(seed), grid);
    assert.equal(result.mapKind, 'hex');
    assert.equal(result.graph.kind, 'hex');
    const cells = result.graph.hex_grid.cells;
    assert.equal(Object.keys(cells).length, 300);
    for (const text of result.fields.Terrain) {
      const [, label, landmark] = /^(\d{4}) · .*Landmark: (.*)\.$/.exec(text);
      const key = Object.keys(cells).find((other) => hexLabel(other) === label);
      assert.ok(cells[key].name, landmark);
    }
    assert.equal(result.graph.nodes.length, result.fields.POIs.length);
    result.graph.nodes.forEach((node, i) => {
      const start = `${node.number} · ${hexLabel(keyAt(grid, node.x, node.y))} · ${node.title}. `;
      assert.ok(result.fields.POIs[i].startsWith(start), result.fields.POIs[i]);
    });
  }
});

// The public API rolls its hex maps on the server (app/lib/hex_generator.py). Both must draw the maps in
// tests/hex_map.json from the same dice (tests/unit/test_public_api.py). After a change to the generator or its tables:
// UPDATE_HEX_MAP=1 node --test tests/js/hex_generator.test.mjs
test('the hex maps of tests/hex_map.json, which the public API draws too', () => {
  const file = new URL('../hex_map.json', import.meta.url);
  const maps = [
    [1, 'flat', 12, 10],
    [2, 'pointy', 8, 7],
    [3, 'flat', 6, 6],
    [11, 'pointy', 15, 9],
  ].map(([seed, orientation, cols, rows]) => {
    const { title, category, fields, graph } = generateHexMap(data, rng(seed), {
      ...defaultGrid(),
      orientation,
      cols,
      rows,
    });
    const hexes = Object.fromEntries(Object.entries(graph.hex_grid.cells).map(([key, cell]) => [hexLabel(key), cell]));
    return { seed, roll: { title, category, fields }, map: { orientation, cols, rows, hexes } };
  });
  if (process.env.UPDATE_HEX_MAP) writeFileSync(file, `${JSON.stringify(maps)}\n`);
  assert.deepEqual(maps, JSON.parse(readFileSync(file)));
});
