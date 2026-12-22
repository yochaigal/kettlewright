// A random hex map (#608), laid out the way Cairn 2e's Warden's Guide builds a region (Setting Seeds):
// the realm generator rolls the terrain dice (1d6 of them: Easy, Tough or Perilous, each with a terrain and a
// landmark) and 3 to 8 points of interest, the first being the Heart. Here they are dropped on the grid:
//  1. each terrain die lands on a hex and grows into a zone around it, with uneven borders;
//  2. its landmark names the hex it landed on;
//  3. a river runs from the highest ground (Perilous, else Tough) down and off the map;
//  4. the Heart is beside the water, and the other points of interest are spread over the land.
// Pure: no DOM, so node --test checks it (tests/js/hex_generator.test.mjs).
import {
  center,
  defaultGrid,
  distance,
  hexKey,
  hexLabel,
  keysAlong,
  neighbours,
  parseKey,
  spotInHex,
} from './hexes.js';
import { generateResult, graphFromResult } from '../content_generators.js';
import { terrainSource } from '../naming.js';

// Cairn's terrains drawn with the map's eight. The hex's terrain also sets how hard travel is (app/lib/hexes.py):
// plains are Easy, forest, hills, desert, tundra and water Tough, mountains and swamp Perilous.
const TERRAIN_WORDS = [
  [/forest|wood|taiga|thicket|jungle/i, 'forest'],
  [/mountain|alpine|cliff|crag|crater|crevasse|gorge|ravine|boulder|cavern|hollow|lava|geyser/i, 'mountains'],
  [/bog|swamp|quagmire|peat|fen|marsh|mangrove/i, 'swamp'],
  [/glacier|ice|tundra/i, 'tundra'],
  [/desert|dune|barren|waste/i, 'desert'],
  [/reef|estuar/i, 'water'],
  [/hill|canyon|chaparral|scrub|heathland|moorland/i, 'hills'],
];
const BY_DIFFICULTY = { Easy: 'plains', Tough: 'hills', Perilous: 'mountains' };

export function hexTerrain(name, difficulty) {
  if (difficulty === 'Easy') return 'plains'; // Easy ground is open: the map's only Easy terrain.
  return TERRAIN_WORDS.find(([words]) => words.test(name || ''))?.[1] || BY_DIFFICULTY[difficulty] || 'plains';
}

// "Forests. Difficulty: Tough. Landmark: Titan's Table." (worldbuilding.js) as its three parts.
export function terrainDie(text) {
  const match = /^\s*(.*?)\.\s*Difficulty:\s*(Easy|Tough|Perilous)\.\s*Landmark:\s*(.*?)\.?\s*$/s.exec(text || '');
  return match ? { terrain: match[1].trim(), difficulty: match[2], landmark: match[3].trim() } : null;
}

// A realm's Terrain texts as dice, each with the map terrain it paints. In a translated page the terrain's name is
// translated, so its English source (`tables`' TerrainKeys) says which one it is.
const terrainDice = (terrain, tables) =>
  (terrain || [])
    .map(terrainDie)
    .filter(Boolean)
    .map((die) => ({ ...die, type: hexTerrain(terrainSource(tables, die.terrain), die.difficulty) }));

const allKeys = (grid) => {
  const keys = [];
  for (let col = 0; col < grid.cols; col++) for (let row = 0; row < grid.rows; row++) keys.push(hexKey(col, row));
  return keys;
};
const hexDistance = (grid, a, b) => distance(grid, parseKey(a), parseKey(b));
const pick = (items, random) => items[Math.min(items.length - 1, Math.floor(random() * items.length))];

// Of a dozen tries, the hex farthest from those already taken: dice spread over the map, as on a table.
function spread(grid, keys, taken, random) {
  let best = null;
  for (let i = 0; i < 12 && keys.length; i++) {
    const key = pick(keys, random);
    const room = Math.min(Infinity, ...taken.map((other) => hexDistance(grid, key, other)));
    if (!best || room > best.room) best = { key, room };
  }
  return best?.key ?? null;
}

// A river from one hex to another, bending through a point beside the straight line, then on to the map's edge.
function riverPath(grid, from, to, random) {
  const [ax, ay] = center(grid, ...parseKey(from)),
    [bx, by] = center(grid, ...parseKey(to));
  const bend = (random() - 0.5) * Math.hypot(bx - ax, by - ay) * 0.5;
  const length = Math.hypot(bx - ax, by - ay) || 1;
  const middle = [(ax + bx) / 2 - ((by - ay) / length) * bend, (ay + by) / 2 + ((bx - ax) / length) * bend];
  const keys = [...keysAlong(grid, [ax, ay], middle), ...keysAlong(grid, middle, [bx, by])];
  // Past the low ground, straight on until it leaves the map.
  const step = [((bx - ax) / length) * grid.size, ((by - ay) / length) * grid.size];
  let [x, y] = [bx, by];
  for (let i = 0; i < grid.cols + grid.rows; i++) {
    [x, y] = [x + step[0], y + step[1]];
    const next = keysAlong(grid, [x - step[0], y - step[1]], [x, y]);
    if (!next.length) break;
    keys.push(...next);
  }
  return [...new Set(keys)];
}

// How far, in hexes, the zones already painted reach into empty ground before a new terrain die may land there.
const REACH = 4;

// A hex map's empty hexes filled (#652), say after the grid grew, without touching the others. Each empty hex takes
// the terrain of the nearest painted hex, give or take a hex, so the zones on the map run on into it. Where empty
// ground is farther than REACH from them, a new terrain die (a realm's Terrain, as in hexRealm) lands and grows a zone
// of its own, its landmark naming the hex it landed on. Water does not spread: a river is not a lake. Returns the
// grid's new cells; names and painted hexes stay as they were. `tables`: the generator tables the dice came from.
export function fillHexes(grid, terrain = [], random = Math.random, tables = {}) {
  const cells = { ...grid.cells },
    keys = allKeys(grid);
  const empty = keys.filter((key) => !cells[key]?.terrain);
  if (!empty.length) return cells;
  const seeds = keys
    .filter((key) => cells[key]?.terrain && cells[key].terrain !== 'water')
    .map((key) => ({ key, type: cells[key].terrain }));
  for (const die of terrainDice(terrain, tables)) {
    const key = spread(
      grid,
      empty,
      seeds.map((seed) => seed.key),
      random,
    );
    const room = Math.min(Infinity, ...seeds.map((seed) => hexDistance(grid, key, seed.key)));
    if (room > REACH) seeds.push({ key, type: die.type, landmark: die.landmark });
  }
  if (!seeds.length) seeds.push({ key: empty[0], type: 'plains' }); // Only water on the map, and no dice.
  for (const key of empty) {
    let best = null;
    for (const seed of seeds) {
      const score = hexDistance(grid, key, seed.key) + random() * 1.6;
      if (!best || score < best.score) best = { score, type: seed.type };
    }
    cells[key] = { ...cells[key], terrain: best.type };
  }
  for (const seed of seeds)
    if (seed.landmark && !cells[seed.key].name)
      cells[seed.key] = { ...cells[seed.key], name: seed.landmark.slice(0, 80) };
  return cells;
}

// Where a generated realm falls on this grid: its cells, painted and named, the hex of each terrain die's landmark and
// the hex of each point of interest, in the realm's order. app/lib/hex_generator.py does the same for the public API,
// roll for roll (tests/hex_map.json); keep the two in step.
export function hexLayout(result, grid, random = Math.random, tables = {}, count = result.fields?.POIs?.length || 0) {
  const keys = allKeys(grid);
  const dice = terrainDice(result.fields?.Terrain, tables);
  if (!dice.length) dice.push({ terrain: 'Plains', difficulty: 'Easy', landmark: '', type: 'plains' });
  // 1. The terrain dice land, and each grows into a zone: every hex goes to the nearest die, give or take a hex.
  const seeds = [];
  for (const die of dice)
    seeds.push({
      ...die,
      key: spread(
        grid,
        keys,
        seeds.map((seed) => seed.key),
        random,
      ),
    });
  const jitter = new Map(keys.map((key) => [key, seeds.map(() => random() * 1.6)]));
  const cells = {};
  for (const key of keys) {
    let best = 0;
    seeds.forEach((seed, i) => {
      const score = hexDistance(grid, key, seed.key) + jitter.get(key)[i];
      if (score < hexDistance(grid, key, seeds[best].key) + jitter.get(key)[best]) best = i;
    });
    cells[key] = { terrain: seeds[best].type };
  }
  // 2. Each die's landmark names the hex where it landed.
  for (const seed of seeds)
    if (seed.landmark) cells[seed.key] = { ...cells[seed.key], name: seed.landmark.slice(0, 80) };
  // 3. The river: from the highest ground down past the lowest, and off the map.
  const height = { Perilous: 2, Tough: 1, Easy: 0 };
  const ordered = [...seeds].sort((a, b) => height[b.difficulty] - height[a.difficulty]);
  const source = ordered[0].key;
  const low =
    ordered.length > 1
      ? ordered[ordered.length - 1].key
      : keys.reduce(
          (far, key) => (hexDistance(grid, key, source) > hexDistance(grid, far, source) ? key : far),
          source,
        );
  const river = riverPath(grid, source, low, random).filter((key) => !cells[key].name);
  for (const key of river) cells[key] = { ...cells[key], terrain: 'water' };
  // 4. The Heart beside the water, the other points spread over the land.
  // Reefs and estuaries are water: when every die is one there is no land, and each point is on an island of its own.
  const dry = keys.filter((key) => cells[key].terrain !== 'water'),
    land = dry.length ? dry : keys;
  const shore = land.filter((key) => neighbours(grid, key).some((next) => cells[next].terrain === 'water'));
  const places = [];
  for (let i = 0; i < count; i++) {
    const free = (i === 0 && shore.length ? shore : land).filter((key) => !places.includes(key) && !cells[key].name);
    const from = free.length ? free : land;
    places.push(i === 0 ? pick(from, random) : spread(grid, from, places, random));
  }
  if (!dry.length) for (const key of places) cells[key] = { ...cells[key], terrain: 'plains' };
  return { cells, landmarks: seeds.map((seed) => seed.key), places };
}

// The graph of a generated realm (graphFromResult) as a hex map on this grid: cells painted and named, its points in
// their hexes, no paths (a hex map's travel is hex by hex).
export function hexRealm(
  graph,
  result,
  grid,
  random = Math.random,
  tables = {},
  layout = hexLayout(result, grid, random, tables, graph.nodes.length),
) {
  const nodes = graph.nodes.map((node, i) => {
    const [x, y] = spotInHex(grid, layout.places[i]);
    return { ...node, x, y };
  });
  const children = (graph.children || []).filter((child) => child.category !== 'paths');
  return { ...graph, kind: 'hex', nodes, edges: [], children, hex_grid: { ...grid, cells: layout.cells } };
}

// The Tools' Hex map: a realm rolled and laid out on a grid in one go. The result is the realm's, saying which hex each
// landmark and point of interest is in, with the map already drawn (`graph`), so looking at it, saving it or
// downloading its picture never rolls it again.
export function generateHexMap(tables, random = Math.random, grid = defaultGrid(), options = {}) {
  const realm = generateResult(tables, 'Worldbuilding', 'Realm', random);
  const layout = hexLayout(realm, grid, random, tables);
  const graph = hexRealm(graphFromResult(realm, random, tables, options), realm, grid, random, tables, layout);
  const line = (key, ...texts) => `${hexLabel(key)} · ${texts.join('. ')}`.replace(/\s+/g, ' ').trim();
  return {
    ...realm,
    mapKind: 'hex',
    fields: {
      ...realm.fields,
      Terrain: realm.fields.Terrain.map((text, i) => line(layout.landmarks[i], text)),
      POIs: realm.fields.POIs.map((text, i) => `${i + 1} · ${line(layout.places[i], realm.poiNames[i], text)}`),
    },
    graph,
  };
}
