import { terrainRegions, insideRegion } from './terrain.js';
export const emptyDrawing = () => ({ elements: [], files: {} });
export const isManaged = (element) => element.id.startsWith('kw-') || Boolean(element.customData?.kwType);
export const editableGeography = (node) => ['terrain', 'water'].includes(node?.category);
export function shapeGeometry(element) {
  return Object.fromEntries(
    ['type', 'x', 'y', 'width', 'height', 'angle', 'points', 'strokeWidth']
      .filter((key) => element[key] !== undefined)
      .map((key) => [key, element[key]]),
  );
}
function sameGeometry(a, b) {
  if (typeof a === 'number' && typeof b === 'number') return Math.abs(a - b) < 0.001;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => sameGeometry(v, b[i]));
  if (a && b && typeof a === 'object' && typeof b === 'object')
    return Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((k) => sameGeometry(a[k], b[k]));
  return a === b;
}

// Only free drawing belongs in the snapshot. Cards are always projected by Flask.
export function drawingFromScene(elements, files) {
  const drawing = elements.filter((element) => !element.isDeleted && !isManaged(element));
  const fileIds = new Set(drawing.filter((element) => element.type === 'image').map((element) => element.fileId));
  return { elements: drawing, files: Object.fromEntries(Object.entries(files).filter(([id]) => fileIds.has(id))) };
}

// Pasting/dropping creates an image element before its asynchronous file read
// finishes. Never persist that intermediate state or omit the image silently.
export const drawingImagesReady = (drawing) =>
  drawing.elements.every(
    (element) => element.type !== 'image' || Boolean(element.fileId && drawing.files[element.fileId]?.dataURL),
  );

export function drawingForSave(drawing, base) {
  const files = {},
    reuse_files = [];
  for (const [id, file] of Object.entries(drawing.files)) {
    const previous = base?.files[id];
    if (previous && previous.mimeType === file.mimeType && previous.dataURL === file.dataURL) reuse_files.push(id);
    else files[id] = file;
  }
  return { drawing: { ...drawing, files }, reuse_files };
}

// Shape, colour and text all identify a type; colour is never the only cue.
export function nodeAppearance(node, kind) {
  const types = {
    terrain: {
      type: 'rectangle',
      width: 640,
      height: 700,
      stroke: '#5c713b',
      fill: '#e9efcf',
      label: 'Terrain',
      background: true,
    },
    landmark: { type: 'line', width: 64, height: 56, stroke: '#5c3d1e', fill: '#b08150', label: 'Landmark' },
    water: { type: 'ellipse', width: 170, height: 80, stroke: '#1971c2', fill: '#d0ebff', label: 'Water' },
    // Points are filled (#612): a solid dot reads on any background; the outline marks the chosen one.
    waypoint: { type: 'ellipse', width: 56, height: 56, stroke: '#7a4700', fill: '#f59f00', label: 'Waypoint' },
    settlement: { type: 'rectangle', width: 56, height: 56, stroke: '#7c2d12', fill: '#e8590c', label: 'Settlement' },
    forest: { type: 'ellipse', width: 60, height: 60, stroke: '#1f5130', fill: '#40c057', label: 'Forest' },
    dungeon: { type: 'diamond', width: 62, height: 62, stroke: '#47287d', fill: '#845ef7', label: 'Dungeon' },
    lair: { type: 'ellipse', width: 54, height: 54, stroke: '#8f1d1d', fill: '#fa5252', label: 'Lair' },
    curiosity: { type: 'ellipse', width: 54, height: 54, stroke: '#05535c', fill: '#15aabf', label: 'Curiosity' },
    // A pin and its note (the Warden's; a party's own pins are red).
    map_note: { type: 'ellipse', width: 26, height: 26, stroke: '#1864ab', fill: '#74c0fc', label: '' },
  };
  const style = types[node.category];
  if (!style) return { type: 'ellipse', width: 60, height: 60, stroke: '#1b1b1f', fill: '#ffffff', label: '' };
  if (node.category === 'terrain' && kind !== 'realm') return { ...style, width: 100, height: 70, background: false };
  return style;
}

// Pin size (#482): the Warden's choice for this map (PIN_SIZES on the server: 16, 24 or 34).
export function pinFontSize(graph) {
  return [16, 24, 34].includes(graph?.pin_size) ? graph.pin_size : 24;
}
// Pins are markers without their titles on the map (#494): a title on a busy map image is unreadable.
// Hovering shows it (pinTooltip) and clicking opens the pin, as before. The size sets the marker's diameter.
export function pinDiameter(graph) {
  return { 16: 18, 24: 26, 34: 38 }[pinFontSize(graph)];
}
// On a hex map (#520) every point is a marker in its hex, as small as a pin: a hex holds its number and name too.
// An article there is a diamond, a pin's note a circle.
const isPin = (node, graph) => node?.category === 'map_note' || graph?.kind === 'hex';
// A realm is drawn about 2000 units wide and shown whole (#612): its points, labels and paths are twice the size.
export const realmScale = (graph) => (graph?.kind === 'realm' ? 2 : 1);
function nodeStyle(node, graph) {
  const style = nodeAppearance(node, graph.kind);
  if (graph.kind === 'hex' && node.category !== 'map_note')
    return {
      type: 'diamond',
      width: pinDiameter(graph) + 4,
      height: pinDiameter(graph) + 4,
      stroke: '#5f3dc4',
      fill: '#b197fc',
      label: '',
    };
  if (isPin(node, graph)) return { ...style, width: pinDiameter(graph), height: pinDiameter(graph) };
  const scale = style.background ? 1 : realmScale(graph);
  return { ...style, width: style.width * scale, height: style.height * scale };
}

// A terrain's difficulty and kind, from its article (**Difficulty:** Tough, **Terrain:** Forests), for the map (#612).
export function terrainFacts(body = '') {
  const field = (name) => new RegExp(`\\*\\*${name}:\\*\\*\\s*([^\\n]+)`, 'i').exec(body)?.[1].trim() || '';
  const difficulty = field('Difficulty');
  return {
    difficulty: /^(easy|tough|perilous)$/i.test(difficulty)
      ? difficulty[0].toUpperCase() + difficulty.slice(1).toLowerCase()
      : '',
    terrain: field('Terrain'),
  };
}
// Each difficulty has its own colour and mark (#612), as the rules' Easy, Tough and Perilous: colour is never the only cue.
export const DIFFICULTY_LOOK = {
  Easy: { fill: '#d8f5a2', stroke: '#5c940d', mark: '●' },
  Tough: { fill: '#ffe066', stroke: '#e67700', mark: '▲' },
  Perilous: { fill: '#ffa8a8', stroke: '#c92a2a', mark: '✖' },
};
// A path's length in watches, when its article says so (Watches: 2), shown on it (#612).
export function pathWatches(body = '') {
  const match = /\bwatches?:\s*(\d+)/i.exec(body || '');
  return match ? Number(match[1]) : null;
}
// A zone's middle, its seed and the spots halfway to each corner, farthest from the points first (#612).
function zoneSpots(region, points) {
  const n = region.polygon.length,
    centre = region.polygon.reduce((sum, p) => [sum[0] + p[0] / n, sum[1] + p[1] / n], [0, 0]);
  const xs = region.polygon.map((p) => p[0]),
    ys = region.polygon.map((p) => p[1]);
  const [left, top, right, bottom] = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  // And a grid across it, so a crowded zone still has room somewhere.
  const grid = [1, 2, 3, 4, 5, 6, 7]
    .flatMap((i) => [1, 2, 3, 4, 5, 6, 7].map((j) => [left + ((right - left) * i) / 8, top + ((bottom - top) * j) / 8]))
    .filter(([x, y]) => insideRegion(region.polygon, x, y));
  const spots = [
    centre,
    [region.x, region.y],
    ...region.polygon.map((p) => [(p[0] + centre[0]) / 2, (p[1] + centre[1]) / 2]),
    ...grid,
  ];
  // A label is about eight letters wide and three lines high: score its middle, not its corner.
  const room = ([x, y]) => Math.min(Infinity, ...points.map((p) => Math.hypot(p.x - x, p.y - y)));
  return spots
    .map((spot, i) => [spot, room(spot), i])
    .sort((a, b) => b[1] - a[1] || a[2] - b[2])
    .map(([spot]) => spot);
}
// Labels are spread out (#612): each takes the first of its places that covers the least of the points, the labels
// placed before it and the paths. A label's box is estimated from its lines (handwriting is about half an em a letter).
function textBox(text, size) {
  const lines = text.split('\n');
  return { width: Math.max(...lines.map((line) => line.length)) * size * 0.5, height: lines.length * size * 1.25 };
}
const overlap = (a, b) =>
  Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)) *
  Math.max(0, Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y));
function crosses(box, [[x1, y1], [x2, y2]]) {
  // A segment crosses a box when it has an end inside or meets one of its sides; sampled finely enough for labels.
  for (let i = 0; i <= 16; i++) {
    const x = x1 + ((x2 - x1) * i) / 16,
      y = y1 + ((y2 - y1) * i) / 16;
    if (x >= box.x && x <= box.x + box.width && y >= box.y && y <= box.y + box.height) return true;
  }
  return false;
}
export function placeLabels(labels, obstacles, segments) {
  const placed = [...obstacles];
  for (const label of labels) {
    const { width, height } = textBox(label.shape.text, label.shape.fontSize);
    let best = null,
      bestScore = Infinity;
    // A little room around each name, so two names never read as one.
    const pad = label.shape.fontSize * 0.4;
    for (const [x, y] of label.spots) {
      const box = { x: x - pad, y: y - pad, width: width + pad * 2, height: height + pad * 2 };
      const score =
        placed.reduce((sum, other) => sum + overlap(box, other), 0) * 3 +
        segments.filter((segment) => crosses(box, segment)).length * width * height * 0.15;
      if (score < bestScore - 0.001) {
        best = box;
        bestScore = score;
      }
      if (score === 0) break;
    }
    Object.assign(label.shape, { x: best.x + pad, y: best.y + pad });
    placed.push(best);
  }
}
// Labels are sized for the map (#612): a realm is drawn about 2000 units wide, a dungeon or forest smaller.
export const labelSize = (graph) => (graph.kind === 'realm' ? 48 : 20);
// A map of points looks drawn by hand (#612), like a Warden's own sketch: rough lines, hatched zones, gently
// curved paths and handwritten labels (Excalidraw's Excalifont). A hex map stays crisp: its grid is a tool.
export const sketched = (graph) => graph?.kind !== 'hex';
const HAND_FONT = 5,
  PRINT_FONT = 2,
  INK = '#1e1e1e';
// The same sketch each time the map is drawn: Excalidraw's rough lines follow an element's seed.
export function stableSeed(id) {
  let hash = 2166136261;
  for (const char of String(id)) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  return ((hash >>> 0) % 2000000000) + 1;
}
// A path bows a little to one side, as a hand draws it: its middle is pushed off the straight line.
export function bow(id, dx, dy) {
  const length = Math.hypot(dx, dy),
    side = stableSeed(id) % 2 ? 1 : -1,
    amount = side * Math.min(length * 0.06, 60);
  return length ? [dx / 2 - (dy / length) * amount, dy / 2 + (dx / length) * amount] : [0, 0];
}

export function graphShapes(graph, selected = '', selectedEdge = '') {
  const nodes = new Map(graph.nodes.map((node) => [String(node.id), node]));
  const regions = terrainRegions(graph);
  const backgrounds = [],
    foregrounds = [],
    paths = [],
    fontSize = labelSize(graph);
  const hand = sketched(graph),
    rough = hand ? 1 : 0,
    font = hand ? HAND_FONT : PRINT_FONT;
  const pointLabels = [],
    zoneLabels = [],
    watchLabels = [],
    obstacles = [],
    segments = [];
  for (const node of graph.nodes) {
    const style = nodeStyle(node, graph),
      active = String(node.id) === selected;
    const shapes = style.background ? backgrounds : foregrounds;
    const region = regions.get(String(node.id));
    const shape = {
      id: `kw-node-${node.id}`,
      type: style.type,
      x: node.x - style.width / 2,
      y: node.y - style.height / 2,
      // Outlined in ink on a sketched map, as a pen would; the chosen one in orange.
      width: style.width,
      height: style.height,
      strokeColor: active ? '#e67700' : hand && !style.background && !editableGeography(node) ? INK : style.stroke,
      strokeWidth: (active && !editableGeography(node) ? 5 : 2) * (region ? 1 : realmScale(graph)),
      backgroundColor: style.fill,
      fillStyle: style.background ? 'hachure' : 'solid',
      roughness: rough,
      opacity: style.background ? 55 : 100,
      customData: { kwType: 'location', nodeId: String(node.id) },
    };
    const facts = node.category === 'terrain' ? terrainFacts(node.body) : null;
    if (region) {
      const polygon = region.polygon,
        [originX, originY] = polygon[0],
        look = DIFFICULTY_LOOK[facts.difficulty];
      Object.assign(shape, {
        type: 'line',
        x: originX,
        y: originY,
        locked: false,
        width: Math.max(...polygon.map((p) => p[0])) - Math.min(...polygon.map((p) => p[0])),
        height: Math.max(...polygon.map((p) => p[1])) - Math.min(...polygon.map((p) => p[1])),
        points: [...polygon, polygon[0]].map((p) => [p[0] - originX, p[1] - originY]),
        // A zone of the realm, tinted by its difficulty (#612), behind everything else.
        // Hatched by hand on a sketched map, its border drawn as a rough line.
        ...(look
          ? {
              backgroundColor: look.fill,
              strokeColor: active ? '#e67700' : look.stroke,
              fillStyle: hand ? 'hachure' : 'solid',
              opacity: hand ? 100 : 40,
            }
          : {}),
        customData: { kwType: 'location', nodeId: String(node.id) },
      });
    } else if (node.category === 'landmark') {
      shape.y = node.y + style.height / 2;
      shape.points = [
        [0, 0],
        [style.width / 2, -style.height],
        [style.width, 0],
        [0, 0],
      ];
    }
    if (node.geometry && editableGeography(node)) {
      Object.assign(shape, node.geometry, { locked: false });
      if (shape.type === 'freedraw')
        Object.assign(shape, { pressures: [], simulatePressure: true, backgroundColor: 'transparent' });
      if (node.category === 'water' && shape.type === 'line') shape.backgroundColor = 'transparent';
    }
    shapes.push(shape);
    if (!style.background && !region)
      obstacles.push({
        x: node.x - style.width / 2,
        y: node.y - style.height / 2,
        width: style.width,
        height: style.height,
      });
    if (isPin(node, graph)) continue;
    const typeLabel = node.is_heart ? 'Heart · Settlement' : style.label;
    const shortTitle = style.label
      ? node.title.replace(new RegExp('^' + style.label + ':\\s*', 'i'), '').split(',')[0]
      : node.title;
    // The name first, larger than before (#612); its type under it. A zone of terrain also says how hard it is.
    const name = `${node.number}. ${unnumbered(shortTitle, node.number)}`.replace(/(.{1,22})(?:\s+|$)/g, '$1\n').trim();
    const kindLine = facts?.difficulty
      ? `${DIFFICULTY_LOOK[facts.difficulty].mark} ${facts.difficulty}${facts.terrain ? ' · ' + facts.terrain : ''}`
      : facts?.terrain || typeLabel;
    const size = region ? Math.round(fontSize * 1.15) : fontSize;
    const label = {
      id: `kw-label-${node.id}`,
      type: 'text',
      x: node.geometry ? shape.x : node.x - (style.background ? style.width / 2 - 16 : size * 3.2),
      y: node.geometry
        ? shape.y - size * 2.8
        : style.background
          ? node.y - style.height / 2 + 12
          : node.y + style.height / 2 + 8,
      text: kindLine ? `${name}\n${kindLine}` : name,
      fontSize: size,
      fontFamily: font,
      locked: true,
      // Written in ink on a sketched map; a hex map's labels keep their type's colour.
      strokeColor: hand || (region && DIFFICULTY_LOOK[facts.difficulty]) ? INK : style.stroke,
      customData: { kwType: 'label' },
    };
    shapes.push(label);
    const { width, height } = textBox(label.text, size);
    if (region) {
      // A zone's name sits where its zone is emptiest (#612), away from the points' names and the paths.
      const spots = zoneSpots(
        region,
        graph.nodes.filter((item) => item.category !== 'terrain'),
      );
      // Spots where the whole name fits inside the zone come first.
      const boxes = spots.map(([x, y]) => [x - width / 2, y - height / 2]);
      const fits = ([x, y]) =>
        [
          [x, y],
          [x + width, y],
          [x, y + height],
          [x + width, y + height],
        ].every(([px, py]) => insideRegion(region.polygon, px, py));
      zoneLabels.push({ shape: label, spots: [...boxes.filter(fits), ...boxes.filter((box) => !fits(box))] });
    } else if (!node.geometry && !style.background) {
      // A point's name goes under it, or above, beside or at a corner of it, wherever it is clearest.
      const gap = 8 * realmScale(graph),
        w = style.width / 2 + gap,
        h = style.height / 2 + gap;
      pointLabels.push({
        shape: label,
        spots: [
          [node.x - width / 2, node.y + h],
          [node.x - width / 2, node.y - h - height],
          [node.x + w, node.y - height / 2],
          [node.x - w - width, node.y - height / 2],
          [node.x - style.width / 2, node.y + h],
          [node.x + style.width / 2 - width, node.y + h],
          [node.x - style.width / 2, node.y - h - height],
          [node.x + style.width / 2 - width, node.y - h - height],
          [node.x + w, node.y + h],
          [node.x - w - width, node.y + h],
          [node.x + w, node.y - h - height],
          [node.x - w - width, node.y - h - height],
        ],
      });
    }
  }
  for (const edge of graph.edges) {
    const a = nodes.get(String(edge.source)),
      b = nodes.get(String(edge.target));
    if (!a || !b) continue;
    const chosen = String(edge.id) === selectedEdge;
    // A path is bound to its two points (#612): dragging a point in the editor takes its paths with it.
    const bound = (id) =>
      graph.kind !== 'hex' && nodes.get(id) && !regions.has(id) && nodes.get(id).category !== 'landmark'
        ? { id: `kw-node-${id}` }
        : undefined;
    paths.push({
      id: `kw-edge-${edge.id}`,
      type: 'arrow',
      x: a.x,
      y: a.y,
      startArrowhead: null,
      endArrowhead: null,
      points: hand
        ? [[0, 0], bow(edge.id, b.x - a.x, b.y - a.y), [b.x - a.x, b.y - a.y]]
        : [
            [0, 0],
            [b.x - a.x, b.y - a.y],
          ],
      roundness: hand ? { type: 2 } : null,
      locked: true,
      start: bound(String(edge.source)),
      end: bound(String(edge.target)),
      strokeStyle: edge.path_type === 'hidden' ? 'dashed' : edge.path_type === 'conditional' ? 'dotted' : 'solid',
      strokeColor: chosen ? '#e67700' : hand ? INK : '#343a40',
      strokeWidth: (chosen ? 6 : hand ? 2 : 3) * realmScale(graph),
      roughness: rough,
      customData: { kwType: 'path', edgeId: String(edge.id) },
    });
    // Its length in watches beside its middle (#612), as Cairn counts a journey: (2 watches).
    const watches = pathWatches(edge.body);
    const middle = hand
      ? bow(edge.id, b.x - a.x, b.y - a.y).map((v, i) => v + [a.x, a.y][i])
      : [(a.x + b.x) / 2, (a.y + b.y) / 2];
    const line = [[a.x, a.y], middle, [b.x, b.y]];
    segments.push([line[0], line[1]], [line[1], line[2]]);
    if (watches == null) continue;
    const watch = {
      id: `kw-watch-${edge.id}`,
      type: 'text',
      x: middle[0] + 6,
      y: middle[1] - fontSize * 1.1,
      text: `(${watches} ${watches === 1 ? 'watch' : 'watches'})`,
      fontSize: Math.round(fontSize * 0.85),
      fontFamily: font,
      locked: true,
      strokeColor: hand ? INK : '#495057',
      customData: { kwType: 'label' },
    };
    paths.push(watch);
    // Beside the path, near its middle first, on either side: wherever the names leave room.
    const { width, height } = textBox(watch.text, watch.fontSize),
      length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
    const nx = -(b.y - a.y) / length,
      ny = (b.x - a.x) / length,
      off = (Math.abs(nx) * width) / 2 + (Math.abs(ny) * height) / 2 + 6 * realmScale(graph);
    const along = (f) =>
      f <= 0.5
        ? line[0].map((v, i) => v + (line[1][i] - v) * f * 2)
        : line[1].map((v, i) => v + (line[2][i] - v) * (f - 0.5) * 2);
    watchLabels.push({
      shape: watch,
      spots: [0.5, 0.4, 0.6, 0.3, 0.7].flatMap((f) => {
        const [x, y] = along(f);
        return [1, -1].map((side) => [x + side * nx * off - width / 2, y + side * ny * off - height / 2]);
      }),
    });
  }
  // Names of points first, then zones, then watches: each avoids what came before it.
  if (hand) placeLabels([...pointLabels, ...zoneLabels, ...watchLabels], obstacles, segments);
  else placeLabels(zoneLabels, obstacles, []);
  return [...backgrounds, ...paths, ...foregrounds];
}

export function movedLocations(elements, graph) {
  const nodes = new Map(graph.nodes.map((node) => [String(node.id), node]));
  const originals = new Map(
    graphShapes(graph)
      .filter((shape) => shape.customData?.kwType === 'location')
      .map((shape) => [shape.id, shape]),
  );
  return elements.flatMap((element) => {
    const id = element.customData?.nodeId;
    const node = nodes.get(id);
    const original = originals.get(element.id);
    if (!node || !original || element.isDeleted) return [];
    if (editableGeography(node)) {
      const geometry = shapeGeometry(element),
        initial = shapeGeometry(original);
      // Excalidraw supplies angle=0 even when the generated skeleton omits it.
      geometry.angle ??= 0;
      initial.angle ??= 0;
      if (sameGeometry(geometry, initial)) return [];
      return [{ id, x: node.x + element.x - original.x, y: node.y + element.y - original.y, geometry }];
    }
    const x = Math.round(node.x + element.x - original.x),
      y = Math.round(node.y + element.y - original.y);
    return x === node.x && y === node.y ? [] : [{ id, x, y }];
  });
}

// Hit testing also works for locked paths and the read-only party canvas.
export function graphHit(graph, x, y, tolerance = 10) {
  const regions = terrainRegions(graph);
  const hitNode = (node) => {
    if (node.geometry) {
      const g = node.geometry,
        angle = -(g.angle || 0),
        cx = g.x + g.width / 2,
        cy = g.y + g.height / 2;
      const px = Math.cos(angle) * (x - cx) - Math.sin(angle) * (y - cy) + g.width / 2;
      const py = Math.sin(angle) * (x - cx) + Math.cos(angle) * (y - cy) + g.height / 2;
      if (g.points) {
        if (node.category === 'terrain') return insideRegion(g.points, px, py);
        return g.points.slice(1).some((b, i) => {
          const a = g.points[i],
            dx = b[0] - a[0],
            dy = b[1] - a[1],
            length = dx * dx + dy * dy;
          const t = length ? Math.max(0, Math.min(1, ((px - a[0]) * dx + (py - a[1]) * dy) / length)) : 0;
          return Math.hypot(px - a[0] - t * dx, py - a[1] - t * dy) <= tolerance + (g.strokeWidth || 2) * 2;
        });
      }
      return px >= -tolerance && px <= g.width + tolerance && py >= -tolerance && py <= g.height + tolerance;
    }
    const style = nodeStyle(node, graph),
      dx = Math.abs(x - node.x),
      dy = Math.abs(y - node.y);
    const w = style.width / 2 + tolerance,
      h = style.height / 2 + tolerance;
    if (regions.has(String(node.id))) return insideRegion(regions.get(String(node.id)).polygon, x, y);
    return style.type === 'diamond'
      ? dx / w + dy / h <= 1
      : style.type === 'ellipse'
        ? (dx / w) ** 2 + (dy / h) ** 2 <= 1
        : dx <= w && dy <= h;
  };
  const foreground = graph.nodes.filter((node) => !nodeAppearance(node, graph.kind).background).reverse();
  for (const node of foreground) if (hitNode(node)) return { id: String(node.id), kind: 'location' };
  const nodes = new Map(graph.nodes.map((node) => [String(node.id), node]));
  let closest = null,
    distance = tolerance;
  for (const edge of graph.edges) {
    const a = nodes.get(String(edge.source)),
      b = nodes.get(String(edge.target));
    if (!a || !b) continue;
    // Along the path as drawn: bowed through its middle on a sketched map (#612), straight otherwise.
    const middle = sketched(graph) ? bow(edge.id, b.x - a.x, b.y - a.y).map((v, i) => v + [a.x, a.y][i]) : null;
    const stops = middle
      ? [[a.x, a.y], middle, [b.x, b.y]]
      : [
          [a.x, a.y],
          [b.x, b.y],
        ];
    const d = Math.min(
      ...stops.slice(1).map((end, i) => {
        const start = stops[i],
          dx = end[0] - start[0],
          dy = end[1] - start[1],
          length = dx * dx + dy * dy;
        const t = length ? Math.max(0, Math.min(1, ((x - start[0]) * dx + (y - start[1]) * dy) / length)) : 0;
        return Math.hypot(x - start[0] - t * dx, y - start[1] - t * dy);
      }),
    );
    if (d < distance) {
      closest = { id: String(edge.id), kind: 'path' };
      distance = d;
    }
  }
  if (closest) return closest;
  for (const node of [...graph.nodes].reverse())
    if (nodeAppearance(node, graph.kind).background && hitNode(node)) return { id: String(node.id), kind: 'location' };
  return null;
}

// Party map pins: a red marker, its title shown on hover (#494). Pins belong to the party map view, not the drawing.
// In the map editor they are the players' pins, read only, titled with their party (#482).
// A party pin's colours (#533): fill and outline, from the drawing editor's palette. app/lib/campaigns.py PIN_COLORS.
export const PIN_COLORS = {
  red: ['#e03131', '#7f1d1d'],
  orange: ['#f08c00', '#7c3a00'],
  yellow: ['#f0c419', '#5c4400'],
  green: ['#2f9e44', '#14532d'],
  blue: ['#1971c2', '#0c2a4d'],
  purple: ['#9c36b5', '#4a1458'],
};

export function pinShapes(pins = [], selectedPin = '', diameter = 26) {
  return pins.map((pin) => {
    const active = String(pin.id) === String(selectedPin);
    const [fill, outline] = PIN_COLORS[pin.color] || PIN_COLORS.red;
    return {
      id: `kw-pin-${pin.id}`,
      type: 'ellipse',
      x: pin.x - diameter / 2,
      y: pin.y - diameter / 2,
      width: diameter,
      height: diameter,
      locked: true,
      strokeColor: active ? '#e67700' : outline,
      backgroundColor: fill,
      fillStyle: 'solid',
      strokeWidth: active ? 4 : 2,
      roughness: 0,
      customData: { kwType: 'pin', pinId: String(pin.id) },
    };
  });
}

// Where the party is on a map of points (#604): a ring around its point and a flag on it (#611), drawn over the map,
// so it stands out from every pin. Its size follows the point's.
export function partyShapes(graph, nodeId) {
  const node = nodeId === '' || nodeId == null ? null : graph.nodes.find((item) => String(item.id) === String(nodeId));
  if (!node) return [];
  const style = nodeStyle(node, graph),
    size = Math.max(style.width, style.height) + 22;
  const pole = size * 0.9,
    top = node.y - size / 2 - pole,
    left = node.x + size * 0.18;
  const common = {
    locked: true,
    strokeColor: '#c92a2a',
    roughness: sketched(graph) ? 1 : 0,
    customData: { kwType: 'party' },
  };
  return [
    {
      ...common,
      id: 'kw-party',
      type: 'ellipse',
      x: node.x - size / 2,
      y: node.y - size / 2,
      width: size,
      height: size,
      backgroundColor: 'transparent',
      strokeWidth: 4,
    },
    {
      ...common,
      id: 'kw-party-pole',
      type: 'line',
      x: left,
      y: node.y - size / 2,
      width: 0,
      height: pole,
      points: [
        [0, 0],
        [0, -pole],
      ],
      strokeWidth: 3,
    },
    {
      ...common,
      id: 'kw-party-flag',
      type: 'line',
      x: left,
      y: top,
      width: pole * 0.6,
      height: pole * 0.4,
      points: [
        [0, 0],
        [pole * 0.6, pole * 0.2],
        [0, pole * 0.4],
        [0, 0],
      ],
      backgroundColor: '#fa5252',
      fillStyle: 'solid',
      strokeWidth: 2,
    },
  ];
}

// The pin under a click (scene coordinates), within tolerance.
export function pinHit(pins = [], x, y, tolerance = 14) {
  return pins.find((pin) => Math.hypot(pin.x - x, pin.y - y) <= tolerance) || null;
}

// What hovering a pin shows (#494): its title, or '' away from pins. Party pins are drawn above the Warden's.
// A title that already starts with its point's number ("11. Glade", "3a. Entry") isn't numbered twice (#572).
export function unnumbered(title, number) {
  return String(title || '').replace(new RegExp(`^${Number(number)}[a-z]?\\.\\s*`, 'i'), '');
}

// slack is extra reach in scene units (a few screen pixels at the current zoom).
export function pinTooltip(graph, pins = [], x, y, slack = 4) {
  const reach = pinDiameter(graph) / 2 + slack;
  const pin = pinHit(pins, x, y, reach);
  if (pin) return String(pin.title || '');
  const note = [...(graph?.nodes || [])]
    .reverse()
    .find((node) => isPin(node, graph) && Math.hypot(node.x - x, node.y - y) <= reach);
  return note ? `${note.number}. ${unnumbered(note.title, note.number)}` : '';
}
