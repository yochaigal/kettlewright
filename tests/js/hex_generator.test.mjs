// A random hex map (#608): a generated realm (Cairn's Setting Seeds) dropped on a hex grid.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { generateResult, graphFromResult } from '../../app/static/src/js/content_generators.js';
import { hexRealm, hexTerrain, terrainDie } from '../../app/static/src/js/maps/hex_generator.js';
import { TERRAINS, defaultGrid, keyAt, neighbours } from '../../app/static/src/js/maps/hexes.js';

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
