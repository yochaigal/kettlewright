import test from 'node:test';
import assert from 'node:assert/strict';

test('adding an existing article retains its map and contents and prevents generation', async () => {
  const { default: pointcrawl } = await import('../../app/static/src/js/alpine/components/pointcrawl.js');
  for (const dataset of [
    { category: 'dungeon', nestedMapId: '42', hasContents: 'true' },
    { category: 'dungeon', nestedMapId: '', hasContents: 'true' },
  ]) {
    const component = pointcrawl();
    component.graph = { nodes: [], edges: [] };
    component.locationId = '12';
    component.$refs = { locationPicker: { selectedOptions: [{ textContent: 'Dungeon', dataset }] } };
    component.addNode();
    const node = component.graph.nodes[0];
    assert.equal(node.entry_id, 12);
    assert.equal(node.has_contents, true);
    assert.equal(node.nested_map_id, dataset.nestedMapId ? 42 : null);
    let loads = 0;
    component.loadTables = async () => {
      loads++;
    };
    await component.generateNested();
    assert.equal(loads, 0);
    assert(!node.nested_draft);
  }
});
import { drawingFromScene, graphShapes, movedLocations } from '../../app/static/src/js/maps/scene.js';

test('geography is separate from POIs and the water brush requires a Water article', async () => {
  const { default: pointcrawl } = await import('../../app/static/src/js/alpine/components/pointcrawl.js');
  const component = pointcrawl();
  component.graph.nodes = [
    'terrain',
    'landmark',
    'water',
    'forest',
    'settlement',
    'waypoint',
    'curiosity',
    'lair',
    'dungeon',
    'room',
  ].map((category, id) => ({ id: String(id), category }));
  assert.deepEqual(
    component.nodesForGroup('topography').map((n) => n.category),
    ['terrain', 'landmark', 'water', 'forest'],
  );
  assert.deepEqual(
    component.nodesForGroup('pois').map((n) => n.category),
    ['settlement', 'waypoint', 'curiosity', 'lair', 'dungeon'],
  );
  assert.deepEqual(
    component.nodesForGroup('other').map((n) => n.category),
    ['room'],
  );
  const messages = [];
  component.canvasReady = true;
  component.sendCanvas = (...args) => messages.push(args);
  component.$refs = { canvas: { scrollIntoView() {}, focus() {} } };
  component.waterBrush();
  component.selected = '0';
  component.waterBrush();
  assert.equal(messages.length, 0);
  component.selected = '2';
  component.waterBrush();
  assert.deepEqual(messages, [['water-brush', { width: 4, nodeId: '2' }]]);
});

test('drawing snapshots exclude graph labels, deleted content and unused images', () => {
  const elements = [
    { id: 'kw-label-1', type: 'text', text: 'Private room' },
    { id: 'duplicated', customData: { kwType: 'location' } },
    { id: 'deleted', isDeleted: true },
    { id: 'token', type: 'image', fileId: 'image1' },
  ];
  assert.deepEqual(drawingFromScene(elements, { image1: { id: 'image1' }, private: { id: 'private' } }), {
    elements: [elements[3]],
    files: { image1: { id: 'image1' } },
  });
});

test('graph conversion preserves IDs and skips paths with hidden endpoints', () => {
  const graph = {
    nodes: [{ id: 1, x: 50, y: 70, number: 1, title: 'Known room' }],
    edges: [{ id: 2, source: 1, target: 3 }],
  };
  const shapes = graphShapes(graph);
  assert.deepEqual(
    shapes.map((shape) => shape.id),
    ['kw-node-1', 'kw-label-1'],
  );
  assert.equal(shapes[0].x, 20);
  assert.equal(shapes[1].text, '1. Known room');
  assert.deepEqual(movedLocations([{ ...shapes[0], x: 25, y: 45 }], graph), [{ id: '1', x: 55, y: 75 }]);
  assert.deepEqual(movedLocations([{ ...shapes[0], id: 'copy', x: 25 }], graph), []);
});

test('locked paths and nodes are clickable without selecting hidden endpoints', async () => {
  const { graphHit } = await import('../../app/static/src/js/maps/scene.js');
  const graph = {
    nodes: [
      { id: 1, x: 0, y: 0 },
      { id: 2, x: 200, y: 0 },
    ],
    edges: [{ id: 1, source: 1, target: 2 }],
  };
  assert.deepEqual(graphHit(graph, 100, 4), { id: '1', kind: 'path' });
  assert.deepEqual(graphHit(graph, 0, 0), { id: '1', kind: 'location' });
  assert.equal(graphHit(graph, 100, 50), null);
  assert.equal(graphHit({ ...graph, nodes: graph.nodes.slice(0, 1) }, 100, 0), null);
});

test('realm geography has layered distinct markers and foreground-first hit testing', async () => {
  const { graphHit, nodeAppearance } = await import('../../app/static/src/js/maps/scene.js');
  const graph = {
    kind: 'realm',
    nodes: [
      { id: 1, category: 'terrain', number: 1, title: 'Hills', x: 300, y: 250 },
      { id: 2, category: 'water', number: 2, title: 'River', x: 410, y: 375 },
      { id: 3, category: 'waypoint', number: 3, title: 'Tower', x: 300, y: 250 },
      { id: 4, category: 'settlement', number: 4, title: 'Town', x: 155, y: 185 },
    ],
    edges: [{ id: 1, source: 3, target: 4, path_type: 'hidden' }],
  };
  const shapes = graphShapes(graph);
  assert.equal(shapes[0].type, 'line');
  assert.equal(shapes[0].locked, false);
  assert.equal(shapes[0].points.length, 5);
  assert.equal(shapes.find((shape) => shape.id === 'kw-node-2').type, 'ellipse');
  assert.equal(shapes.find((shape) => shape.id === 'kw-node-3').type, 'ellipse');
  assert.match(shapes.find((shape) => shape.id === 'kw-label-2').text, /Water/);
  assert.equal(new Set(graph.nodes.map((node) => nodeAppearance(node, 'realm').fill)).size, 4);
  assert.deepEqual(graphHit(graph, 300, 250), { id: '3', kind: 'location' });
  assert.deepEqual(graphHit(graph, 410, 375), { id: '2', kind: 'location' });
  assert.deepEqual(graphHit(graph, 100, 100), { id: '1', kind: 'location' });
  assert.deepEqual(graphHit(graph, 227.5, 217.5), { id: '1', kind: 'path' });
  assert.equal(movedLocations([{ ...shapes[0], x: 50, y: 60 }], graph)[0].geometry.x, 50);
  assert.deepEqual(drawingFromScene(shapes, {}), { elements: [], files: {} });
});

test('terrain partitions surround landmark seeds and follow moved landmarks without leaking into drawings', async () => {
  const { terrainRegions, insideRegion } = await import('../../app/static/src/js/maps/terrain.js');
  const graph = {
    kind: 'realm',
    edges: [],
    nodes: [
      { id: 1, category: 'terrain', title: 'Hills', x: 0, y: 0 },
      { id: 2, category: 'terrain', title: 'Plains', x: 900, y: 0 },
      { id: 3, category: 'terrain', title: 'Mountains', x: 700, y: 800 },
      { id: 4, category: 'landmark', title: 'Tower', terrain_id: 1, x: 0, y: 0 },
      { id: 5, category: 'landmark', title: 'Menhirs', terrain_id: 2, x: 900, y: 0 },
      { id: 6, category: 'landmark', title: 'Volcano', terrain_id: 3, x: 700, y: 800 },
    ],
  };
  const regions = terrainRegions(graph);
  assert.equal(regions.size, 3);
  for (const region of regions.values()) assert(insideRegion(region.polygon, region.x, region.y));
  // Every sampled point belongs to exactly one region; interiors do not overlap.
  for (let x = -300; x < 1200; x += 53)
    for (let y = -300; y < 1100; y += 47) {
      assert.equal([...regions.values()].filter((r) => insideRegion(r.polygon, x, y)).length, 1);
    }
  const shapes = graphShapes(graph),
    marker = shapes.find((s) => s.id === 'kw-node-4');
  assert.equal(marker.type, 'line');
  assert.equal(marker.points.length, 4);
  assert.deepEqual(marker.points[0], marker.points[3]);
  assert.deepEqual(movedLocations([{ ...marker, x: marker.x + 120, y: marker.y + 40 }], graph), [
    { id: '4', x: 120, y: 40 },
  ]);
  graph.nodes[3].x = 120;
  graph.nodes[3].y = 40;
  const updated = terrainRegions(graph);
  assert.equal(updated.get('1').x, 120);
  assert.notDeepEqual(updated.get('2').polygon, regions.get('2').polygon);
  assert.deepEqual(drawingFromScene(graphShapes(graph), {}), { elements: [], files: {} });
});

test('realm geography applies through the component endpoint and sends both versions', async (t) => {
  const { default: pointcrawl } = await import('../../app/static/src/js/alpine/components/pointcrawl.js');
  const component = pointcrawl();
  const fields = new Map();
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/maps/7/geography');
    assert.equal(options.method, 'POST');
    assert.equal(fields.get('version'), 4);
    assert.equal(fields.get('article_version'), 2);
    assert.equal(fields.get('children'), '[]');
    return { ok: true, json: async () => ({ nodes: [], edges: [], version: 5, article_version: 2 }) };
  });
  // Swap FormData by assignment: it is an accessor on Node 22, which mock.method cannot wrap.
  const RealFormData = globalThis.FormData;
  globalThis.FormData = function () {
    return { set: (key, value) => fields.set(key, value) };
  };
  t.after(() => {
    globalThis.FormData = RealFormData;
  });
  Object.assign(component, {
    $el: { dataset: {} },
    $refs: { saveForm: {} },
    $nextTick: (callback) => callback(),
    fit() {},
    geographyUrl: '/maps/7/geography',
    geographyDraft: [],
    graph: { version: 4, article_version: 2 },
    labels: { saved: 'Saved' },
  });
  await component.applyGeography();
  assert.equal(component.graph.version, 5);
  assert.equal(component.geographyDraft, null);
  assert.equal(component.dirty, false);
  assert.equal(component.status, 'Saved');
});

test('resized terrain and drawn water retain their shapes and article hit targets', async () => {
  const { graphHit } = await import('../../app/static/src/js/maps/scene.js');
  const graph = {
    kind: 'realm',
    edges: [],
    nodes: [
      { id: 1, category: 'terrain', title: 'Hills', x: 300, y: 250 },
      { id: 2, category: 'water', title: 'River', x: 100, y: 100 },
    ],
  };
  const shape = graphShapes(graph)[0];
  assert.deepEqual(movedLocations([{ ...shape, angle: 0 }], graph), []);
  assert.deepEqual(movedLocations([{ angle: 0, ...shape, width: shape.width + 1e-9 }], graph), []);
  const resized = { ...shape, width: shape.width * 2, points: shape.points.map(([x, y]) => [x * 2, y]) };
  const [change] = movedLocations([resized], graph);
  Object.assign(graph.nodes[0], change);
  assert.equal(graphShapes(graph)[0].width, resized.width);
  graph.nodes.push({ id: 3, category: 'landmark', title: 'Tower', terrain_id: 1, x: 2000, y: 2000 });
  assert.deepEqual(graphShapes(graph)[0].points, resized.points);
  graph.nodes[1].geometry = {
    type: 'freedraw',
    x: 0,
    y: 0,
    width: 300,
    height: 100,
    angle: 0,
    strokeWidth: 4,
    points: [
      [0, 0],
      [100, 100],
      [300, 0],
    ],
  };
  const water = graphShapes(graph).find((e) => e.id === 'kw-node-2');
  assert.equal(water.type, 'freedraw');
  assert.deepEqual(graphHit(graph, 200, 50), { id: '2', kind: 'location' });
  assert.notDeepEqual(graphHit(graph, 200, 100), { id: '2', kind: 'location' });
  assert.deepEqual(drawingFromScene(graphShapes(graph), {}), { elements: [], files: {} });
});

test('pins are markers without titles on the map; hovering shows the title (#494)', async () => {
  const { graphShapes, pinShapes, pinTooltip, pinDiameter, graphHit } =
    await import('../../app/static/src/js/maps/scene.js');
  const graph = {
    kind: 'freeform',
    pin_size: 34,
    nodes: [
      { id: 1, category: 'map_note', number: 1, title: 'Waterfall City', x: 100, y: 100 },
      { id: 2, category: 'settlement', number: 2, title: 'Town', x: 400, y: 100 },
    ],
    edges: [],
  };
  const shapes = graphShapes(graph);
  assert.deepEqual(
    shapes.map((s) => s.id),
    ['kw-node-1', 'kw-node-2', 'kw-label-2'],
  ); // Other locations keep labels.
  assert.equal(pinDiameter(graph), 38);
  assert.equal(shapes[0].width, 38);
  assert.equal(pinDiameter({}), 26); // Medium by default.
  assert.deepEqual(graphHit(graph, 100 + 18, 100), { id: '1', kind: 'location' }); // The whole bigger marker is clickable.
  const party = pinShapes([{ id: 7, title: 'Our camp', x: 300, y: 300 }], '', 26);
  assert.deepEqual(
    party.map((s) => [s.id, s.type, s.width]),
    [['kw-pin-7', 'ellipse', 26]],
  );
  assert.equal(pinTooltip(graph, [{ id: 7, title: 'Our camp', x: 300, y: 300 }], 305, 295), 'Our camp');
  assert.equal(pinTooltip(graph, [], 110, 90), '1. Waterfall City');
  assert.equal(pinTooltip(graph, [], 400, 100), ''); // Not a pin: it has its label.
  assert.equal(pinTooltip(graph, [], 200, 200), '');
});

test('party pins are drawn in their colour, red by default (#533)', async () => {
  const { pinShapes, PIN_COLORS } = await import('../../app/static/src/js/maps/scene.js');
  const [blue, plain, odd] = pinShapes([
    { id: 1, x: 0, y: 0, color: 'blue' },
    { id: 2, x: 0, y: 0 },
    { id: 3, x: 0, y: 0, color: 'chartreuse' },
  ]);
  assert.deepEqual([blue.backgroundColor, blue.strokeColor], PIN_COLORS.blue);
  assert.deepEqual([plain.backgroundColor, odd.backgroundColor], [PIN_COLORS.red[0], PIN_COLORS.red[0]]);
});

test('a point whose title starts with its number is not numbered twice (#572)', async () => {
  const { unnumbered } = await import('../../app/static/src/js/maps/scene.js');
  assert.equal(unnumbered('11. Glade', 11), 'Glade');
  assert.equal(unnumbered('3a. Entry', 3), 'Entry');
  assert.equal(unnumbered('C1. Campsite', 1), 'C1. Campsite');
  assert.equal(unnumbered('1. Gates', 2), '1. Gates');
  assert.equal(unnumbered('Deadmill', 1), 'Deadmill');
});

test('the party is a ring and a flag on its point on a map of points (#604, #611), and nothing elsewhere', async () => {
  const { partyShapes } = await import('../../app/static/src/js/maps/scene.js');
  const graph = { kind: 'freeform', nodes: [{ id: 7, x: 100, y: 50, title: 'Ford' }], edges: [] };
  const [ring, pole, flag] = partyShapes(graph, '7');
  assert.equal(ring.id, 'kw-party');
  assert.ok(pole.y <= ring.y && flag.y < pole.y && flag.backgroundColor !== 'transparent'); // The flag flies above it.
  assert.ok([ring, pole, flag].every((shape) => shape.locked && shape.customData.kwType === 'party'));
  assert.equal(ring.x + ring.width / 2, 100);
  assert.equal(ring.y + ring.height / 2, 50);
  assert.deepEqual(partyShapes(graph, ''), []);
  assert.deepEqual(partyShapes(graph, '8'), []); // A point the party no longer sees.
});

test('a map of points lists the points the party reached, newest first, by title (#604)', async () => {
  const { pointEntries } = await import('../../app/static/src/js/alpine/components/party-map.js');
  const entries = pointEntries(
    {
      node: 7,
      log: [
        { node: 7, at: 't2', by: 'warden' },
        { node: 3, at: 't1', by: 'warden' },
      ],
    },
    [{ id: 7, title: 'Ford' }],
  );
  assert.deepEqual(
    entries.map(({ title, by }) => [title, by]),
    [
      ['Ford', 'warden'],
      ['?', 'warden'],
    ],
  );
  assert.deepEqual(pointEntries(null, []), []);
});

test('a realm’s zones show their difficulty, paths are bound to their points and show their watches (#612)', async () => {
  const { graphShapes, terrainFacts, DIFFICULTY_LOOK } = await import('../../app/static/src/js/maps/scene.js');
  assert.deepEqual(terrainFacts('**Difficulty:** Tough\n\n**Terrain:** Forests'), {
    difficulty: 'Tough',
    terrain: 'Forests',
  });
  assert.deepEqual(terrainFacts('No facts'), { difficulty: '', terrain: '' });
  const graph = {
    kind: 'realm',
    nodes: [
      {
        id: 1,
        number: 1,
        x: 0,
        y: 0,
        title: 'Weald',
        category: 'terrain',
        body: '**Difficulty:** Perilous\n\n**Terrain:** Bogs',
      },
      { id: 2, number: 2, x: 300, y: 300, title: 'Vale', category: 'terrain', body: '**Difficulty:** Easy' },
      { id: 3, number: 3, x: 100, y: 100, title: 'Mill', category: 'settlement', body: '', is_heart: true },
      { id: 4, number: 4, x: 400, y: 120, title: 'Den', category: 'lair', body: '' },
    ],
    edges: [{ id: 9, source: 3, target: 4, body: 'Route: Trail. Distance: Short. Watches: 2.', path_type: 'standard' }],
  };
  const shapes = graphShapes(graph);
  const zone = shapes.find((shape) => shape.id === 'kw-node-1');
  assert.equal(zone.backgroundColor, DIFFICULTY_LOOK.Perilous.fill);
  assert.match(shapes.find((shape) => shape.id === 'kw-label-1').text, /Perilous · Bogs/);
  assert.match(shapes.find((shape) => shape.id === 'kw-label-3').text, /^3\. Mill\nHeart · Settlement$/);
  assert.ok(shapes.find((shape) => shape.id === 'kw-label-3').fontSize >= 24); // Readable on a whole realm.
  const path = shapes.find((shape) => shape.id === 'kw-edge-9');
  assert.equal(path.type, 'arrow');
  assert.deepEqual([path.start, path.end], [{ id: 'kw-node-3' }, { id: 'kw-node-4' }]);
  assert.equal(shapes.find((shape) => shape.id === 'kw-watch-9').text, '(2 watches)');
  assert.ok(shapes.find((shape) => shape.id === 'kw-node-3').backgroundColor !== '#ffffff'); // Filled.
});

test('a map of points looks hand-drawn, the same each time; a hex map stays crisp (#612)', async () => {
  const { graphShapes, graphHit, stableSeed, bow } = await import('../../app/static/src/js/maps/scene.js');
  const nodes = [
    { id: 1, number: 1, x: 0, y: 0, title: 'Mill', category: 'settlement', body: '' },
    { id: 2, number: 2, x: 400, y: 0, title: 'Den', category: 'lair', body: '' },
  ];
  const edges = [{ id: 7, source: 1, target: 2, body: 'Watches: 1.', path_type: 'standard' }];
  const shapes = graphShapes({ kind: 'dungeon', nodes, edges });
  const label = shapes.find((shape) => shape.id === 'kw-label-1'),
    path = shapes.find((shape) => shape.id === 'kw-edge-7');
  assert.equal(label.fontFamily, 5); // Excalifont, handwritten.
  assert.equal(shapes.find((shape) => shape.id === 'kw-node-1').roughness, 1);
  assert.equal(path.roughness, 1);
  assert.equal(path.points.length, 3); // Bowed through its middle.
  assert.equal(shapes.find((shape) => shape.id === 'kw-watch-7').text, '(1 watch)');
  assert.notEqual(path.points[1][1], 0);
  assert.deepEqual(
    graphShapes({ kind: 'dungeon', nodes, edges }).find((shape) => shape.id === 'kw-edge-7').points,
    path.points,
  );
  assert.equal(stableSeed('kw-node-1'), stableSeed('kw-node-1'));
  // Clicking the curve's middle picks the path.
  const [mx, my] = bow(7, 400, 0);
  assert.deepEqual(graphHit({ kind: 'dungeon', nodes, edges }, mx, my), { id: '7', kind: 'path' });
  const crisp = graphShapes({ kind: 'hex', nodes, edges }).find((shape) => shape.id === 'kw-edge-7');
  assert.equal(crisp.roughness, 0);
  assert.equal(crisp.points.length, 2);
});

test('names and watches are spread out so they do not cover each other (#612)', async () => {
  const { graphShapes, placeLabels } = await import('../../app/static/src/js/maps/scene.js');
  // Two points side by side: the second name cannot go under its point too, so it goes elsewhere.
  const nodes = [
    { id: 1, number: 1, x: 0, y: 0, title: 'The Long Mill Road', category: 'waypoint', body: '' },
    { id: 2, number: 2, x: 90, y: 0, title: 'The Old Weir Crossing', category: 'waypoint', body: '' },
  ];
  const edges = [{ id: 5, source: 1, target: 2, body: 'Watches: 1.', path_type: 'standard' }];
  const shapes = graphShapes({ kind: 'forest', nodes, edges });
  const box = (id) => {
    const shape = shapes.find((item) => item.id === id),
      lines = shape.text.split('\n');
    return {
      x: shape.x,
      y: shape.y,
      width: Math.max(...lines.map((line) => line.length)) * shape.fontSize * 0.5,
      height: lines.length * shape.fontSize * 1.25,
    };
  };
  const apart = (a, b) =>
    a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;
  assert.ok(apart(box('kw-label-1'), box('kw-label-2')));
  assert.ok(apart(box('kw-watch-5'), box('kw-label-1')) && apart(box('kw-watch-5'), box('kw-label-2')));
  // The first free spot wins; a label takes the least crowded one when none is free.
  const label = {
    shape: { text: 'Den', fontSize: 10 },
    spots: [
      [0, 0],
      [100, 100],
    ],
  };
  placeLabels([label], [{ x: -5, y: -5, width: 30, height: 30 }], []);
  assert.deepEqual([label.shape.x, label.shape.y], [100, 100]);
});
