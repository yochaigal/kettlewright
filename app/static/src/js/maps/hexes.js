// Hex maps (#520): a grid of hexes the Warden sizes and paints with terrain, under the map's drawing.
// A hex is named "c,r" (column, row, from 0) and shown as four digits ("0304", from 01). Flat-top grids shift odd
// columns down half a hex; pointy-top grids shift odd rows right. The first hex's corner is at (0, 0) of the drawing.
// The same maths is in app/lib/hexes.py; keep the two in step.
import { drawEdge, drawTerrain } from './hex_ink.js';

export const TERRAINS = ['plains', 'forest', 'hills', 'mountains', 'swamp', 'water', 'desert', 'tundra'];
// The paper of each terrain (light and dark theme), under its drawing (hex_ink.js): colour is never the only cue.
export const TERRAIN_PAPER = {
  plains: { light: '#e9f2c9', dark: '#3b4527' },
  forest: { light: '#b7d9a8', dark: '#24442a' },
  hills: { light: '#e6d3a3', dark: '#4a3f24' },
  mountains: { light: '#cfc6bd', dark: '#3f3a36' },
  swamp: { light: '#bfd3b8', dark: '#2d3d33' },
  water: { light: '#b9dcf2', dark: '#1f3a52' },
  desert: { light: '#f4e3b5', dark: '#544522' },
  tundra: { light: '#e6eef2', dark: '#38434a' },
};
const BLANK = { light: '#fbf9f3', dark: '#1d1d23' }; // A hex without terrain, and a name's label.
const INK = { light: '#1f1c18', dark: '#dcd8cd' };
export const HEX_SIZES = [30, 200];
export const MAX_SIDE = 40;

export const defaultGrid = () => ({ orientation: 'flat', size: 60, cols: 12, rows: 10, cells: {} });
export const hexKey = (col, row) => `${col},${row}`;
export function parseKey(key) {
  const match = /^(\d{1,2}),(\d{1,2})$/.exec(String(key ?? ''));
  return match ? [Number(match[1]), Number(match[2])] : null;
}
export function hexLabel(key) {
  const place = parseKey(key);
  return place ? place.map((n) => String(n + 1).padStart(2, '0')).join('') : '';
}

const ROOT3 = Math.sqrt(3);
export function center(grid, col, row) {
  const size = grid.size;
  if (grid.orientation === 'flat')
    return [size + col * 1.5 * size, (ROOT3 * size) / 2 + row * ROOT3 * size + (col % 2 ? (ROOT3 * size) / 2 : 0)];
  return [(ROOT3 * size) / 2 + col * ROOT3 * size + (row % 2 ? (ROOT3 * size) / 2 : 0), size + row * 1.5 * size];
}
export function corners(grid, col, row, size = grid.size) {
  const [x, y] = center(grid, col, row),
    start = grid.orientation === 'flat' ? 0 : 30;
  return Array.from({ length: 6 }, (_, i) => {
    const angle = ((start + 60 * i) * Math.PI) / 180;
    return [x + size * Math.cos(angle), y + size * Math.sin(angle)];
  });
}
const axial = (grid, col, row) =>
  grid.orientation === 'flat' ? [col, row - (col - (col & 1)) / 2] : [col - (row - (row & 1)) / 2, row];
const offset = (grid, q, r) => (grid.orientation === 'flat' ? [q, r + (q - (q & 1)) / 2] : [q + (r - (r & 1)) / 2, r]);

// The hex under a point of the drawing, inside the grid or not.
export function hexAt(grid, x, y) {
  const [x0, y0] = center(grid, 0, 0),
    dx = x - x0,
    dy = y - y0,
    size = grid.size;
  const [q, r] =
    grid.orientation === 'flat'
      ? [((2 / 3) * dx) / size, ((-1 / 3) * dx + (ROOT3 / 3) * dy) / size]
      : [((ROOT3 / 3) * dx - (1 / 3) * dy) / size, ((2 / 3) * dy) / size];
  const s = -q - r;
  let rq = Math.round(q),
    rr = Math.round(r);
  const rs = Math.round(s),
    dq = Math.abs(rq - q),
    dr = Math.abs(rr - r),
    ds = Math.abs(rs - s);
  if (dq > dr && dq > ds) rq = -rr - rs;
  else if (dr > ds) rr = -rq - rs;
  return offset(grid, rq, rr);
}
export const inside = (grid, col, row) => col >= 0 && row >= 0 && col < grid.cols && row < grid.rows;
export function keyAt(grid, x, y) {
  const [col, row] = hexAt(grid, x, y);
  return inside(grid, col, row) ? hexKey(col, row) : '';
}
// The hexes a drag crossed between two pointer events, in order: a quick drag skips none of them.
export function keysAlong(grid, [x0, y0], [x1, y1]) {
  const steps = Math.min(400, Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / (grid.size / 4))));
  const keys = [];
  for (let i = 0; i <= steps; i++) {
    const key = keyAt(grid, x0 + ((x1 - x0) * i) / steps, y0 + ((y1 - y0) * i) / steps);
    if (key && !keys.includes(key)) keys.push(key);
  }
  return keys;
}
export function distance(grid, a, b) {
  const [aq, ar] = axial(grid, ...a),
    [bq, br] = axial(grid, ...b);
  return (Math.abs(aq - bq) + Math.abs(ar - br) + Math.abs(aq + ar - bq - br)) / 2;
}
// The hexes next to one, inside the grid: where the party can go from there.
export function neighbours(grid, key) {
  const place = parseKey(key);
  if (!place) return [];
  const [col, row] = place,
    keys = [];
  for (let c = col - 1; c <= col + 1; c++)
    for (let r = row - 1; r <= row + 1; r++) {
      if (inside(grid, c, r) && distance(grid, place, [c, r]) === 1) keys.push(hexKey(c, r));
    }
  return keys;
}
export function adjacent(grid, a, b) {
  const from = parseKey(a),
    to = parseKey(b);
  return Boolean(from && to) && distance(grid, from, to) === 1;
}
// The grid's size in drawing units (its corner is at 0, 0).
export function gridBounds(grid) {
  const size = grid.size;
  return grid.orientation === 'flat'
    ? [0, 0, size * (1.5 * grid.cols + 0.5), ROOT3 * size * (grid.rows + (grid.cols > 1 ? 0.5 : 0))]
    : [0, 0, ROOT3 * size * (grid.cols + (grid.rows > 1 ? 0.5 : 0)), size * (1.5 * grid.rows + 0.5)];
}

// A point's place after the grid changed size or orientation: the same spot of the same hex.
export function remapPoint(old, next, x, y) {
  const [col, row] = hexAt(old, x, y),
    [ox, oy] = center(old, col, row),
    [nx, ny] = center(next, col, row);
  const scale = next.size / old.size,
    round = (n) => Math.round(n * 100) / 100;
  return [round(nx + (x - ox) * scale), round(ny + (y - oy) * scale)];
}

// A free place in a hex for one more pin: its centre, then around it.
export function spotInHex(grid, key, taken = 0) {
  const [col, row] = parseKey(key),
    [x, y] = center(grid, col, row);
  if (!taken) return [Math.round(x), Math.round(y)];
  const angle = ((taken - 1) * Math.PI) / 3 - Math.PI / 2,
    reach = grid.size * 0.5;
  return [Math.round(x + reach * Math.cos(angle)), Math.round(y + reach * Math.sin(angle))];
}
export const inHex = (grid, key, item) =>
  Number.isFinite(item?.x) && Number.isFinite(item?.y) && keyAt(grid, item.x, item.y) === key;

function distanceToSegment(px, py, [ax, ay], [bx, by]) {
  const dx = bx - ax,
    dy = by - ay,
    length = dx * dx + dy * dy;
  const t = length ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / length)) : 0;
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}
// Is a point under the party's fog? Brush strokes and whole hexes, in the order the Warden made them.
export function fogCovers(fog, grid, x, y) {
  if (!fog?.enabled) return false;
  let covered = fog.base === 'covered';
  const key = grid ? keyAt(grid, x, y) : '';
  for (const stroke of fog.strokes || []) {
    if (stroke.type === 'reveal_hex' || stroke.type === 'cover_hex') {
      if (key && stroke.hexes?.includes(key)) covered = stroke.type === 'cover_hex';
      continue;
    }
    const points = stroke.points || [],
      reach = stroke.radius || 0;
    const hit =
      points.length === 1
        ? Math.hypot(x - points[0][0], y - points[0][1]) <= reach
        : points.some((point, i) => i > 0 && distanceToSegment(x, y, points[i - 1], point) <= reach);
    if (hit) covered = stroke.type === 'cover';
  }
  return covered;
}
export const hexCovered = (fog, grid, key) => {
  const place = parseKey(key);
  return Boolean(place) && fogCovers(fog, grid, ...center(grid, ...place));
};

// The fog layer's whole hexes (whiteboard_fog.js paintFog): the polygon of each.
export function traceHexes(ctx, grid, keys) {
  ctx.beginPath();
  for (const key of keys) {
    const place = parseKey(key);
    if (!place) continue;
    // A hair larger, so neighbouring uncovered hexes leave no seam of fog between them.
    corners(grid, ...place, grid.size + 0.75).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
  }
}

// A name in one line or, when it is too wide, two of about the same width; what still does not fit ends in "…".
// measure: the width of a text.
export function nameLines(name, width, measure) {
  if (measure(name) <= width) return [name];
  const words = name.split(' ');
  let lines = [name];
  for (let i = 1; i < words.length; i++) {
    const split = [words.slice(0, i).join(' '), words.slice(i).join(' ')];
    const widest = (texts) => Math.max(...texts.map(measure));
    if (widest(split) < widest(lines)) lines = split;
  }
  return lines.map((line) => {
    if (measure(line) <= width) return line;
    let end = line.length;
    while (end > 1 && measure(`${line.slice(0, end)}…`) > width) end--;
    return `${line.slice(0, end).trimEnd()}…`;
  });
}

// Where each name's label goes, in order: at the foot of its hex or, when that is taken, over its head or beside it.
// Labels keep off one another and off the points to avoid (pins, the party), and stay on the map. When every place is
// taken, the one with the least under it. labels: [{x, y, width, height}], x and y their hex's centre. Returns each
// label's [left, top].
export function placeLabels(labels, size, avoid, [left, top, right, bottom]) {
  const reach = size * 0.24,
    taken = avoid.map(([x, y]) => [x - reach, y - reach, x + reach, y + reach]);
  const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
  return labels.map(({ x, y, width, height }) => {
    const places = [
      [x - width / 2, Math.max(y + size * 0.84 - height, y + size * 0.36)],
      [x - width / 2, y - size * 0.36 - height],
      [x + size * 0.36, y - height / 2],
      [x - size * 0.36 - width, y - height / 2],
    ].map(([l, t]) => [clamp(l, left, right - width), clamp(t, top, bottom - height)]);
    let best = null;
    for (const [l, t] of places) {
      const under = taken.reduce(
        (sum, [x0, y0, x1, y1]) =>
          sum +
          Math.max(0, Math.min(l + width, x1) - Math.max(l, x0)) *
            Math.max(0, Math.min(t + height, y1) - Math.max(t, y0)),
        0,
      );
      if (!best || under < best.under) best = { under, place: [l, t] };
      if (!under) break;
    }
    const [l, t] = best.place;
    taken.push([l, t, l + width, t + height]);
    return best.place;
  });
}

// The hexes' names, each on a small paper label, so that they stand out from the terrain drawn behind them. At least
// 12px on screen: on a small map a label is wider than its hex. ctx is already in the drawing's units.
// hidden: whether a hex's name is kept from who is looking.
function paintNames(ctx, width, height, grid, view, { dark, avoid = [], hidden = () => false }) {
  const zoom = view.zoom.value,
    size = grid.size;
  if (size * zoom < 14) return;
  const theme = dark ? 'dark' : 'light',
    font = Math.max(size * 0.23, 12 / zoom),
    pad = font * 0.35,
    leading = font * 1.12,
    room = 4 * size; // Names just out of view count too, so that labels do not jump about as the map moves.
  ctx.font = `700 ${font}px system-ui, sans-serif`;
  const measure = (text) => ctx.measureText(text).width;
  const labels = [];
  for (const [key, cell] of Object.entries(grid.cells || {})) {
    const place = cell.name && parseKey(key);
    if (!place || !inside(grid, ...place) || hidden(key)) continue;
    const [x, y] = center(grid, ...place),
      sx = x + view.scrollX,
      sy = y + view.scrollY;
    if (sx < -room || sy < -room || sx > width / zoom + room || sy > height / zoom + room) continue;
    const lines = nameLines(cell.name, Math.max(size * 1.7, 72 / zoom), measure);
    labels.push({
      x,
      y,
      lines,
      width: Math.max(...lines.map(measure)) + 2 * pad,
      height: lines.length * leading + pad * 0.9,
    });
  }
  const skew = font * 0.09; // Cut by hand: no two corners quite square.
  ctx.lineWidth = Math.max(font * 0.09, 1 / zoom);
  ctx.lineJoin = 'round';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  placeLabels(labels, size, avoid, gridBounds(grid)).forEach(([left, top], i) => {
    const { lines, width: wide, height: high } = labels[i];
    ctx.beginPath();
    ctx.moveTo(left, top + skew);
    ctx.lineTo(left + wide - skew, top - skew);
    ctx.lineTo(left + wide + skew, top + high - skew);
    ctx.lineTo(left + skew, top + high + skew);
    ctx.closePath();
    ctx.fillStyle = BLANK[theme];
    ctx.fill();
    ctx.strokeStyle = ctx.fillStyle = INK[theme];
    ctx.stroke();
    lines.forEach((line, n) => ctx.fillText(line, left + wide / 2, top + pad * 0.5 + leading * (n + 0.52)));
  });
}

// The grid itself, under the drawing: the paper around it, each hex in its terrain, numbers once they are legible.
// view: the editor's {scrollX, scrollY, zoom}. paint: hexes being painted ({key: terrain or null}).
// names: off when paintMarks writes them. avoid: points ([x, y]) their labels keep off.
export function paintGrid(
  ctx,
  width,
  height,
  grid,
  view,
  { dark = false, paint = null, ratio = 1, names = true, avoid = [] } = {},
) {
  const zoom = view.zoom.value;
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.fillStyle = dark ? '#121216' : '#e7e3d8';
  ctx.fillRect(0, 0, width, height);
  ctx.setTransform(ratio * zoom, 0, 0, ratio * zoom, view.scrollX * zoom * ratio, view.scrollY * zoom * ratio);
  // Only the hexes in view.
  const left = -view.scrollX - grid.size,
    top = -view.scrollY - grid.size;
  const right = left + width / zoom + 2 * grid.size,
    bottom = top + height / zoom + 2 * grid.size;
  const [c0, r0] = hexAt({ ...grid, orientation: grid.orientation }, left, top),
    [c1, r1] = hexAt(grid, right, bottom);
  const legible = grid.size * zoom >= 26;
  const theme = dark ? 'dark' : 'light',
    ink = INK[theme],
    pencil = dark ? '#4a4a55' : '#bdb8ab';
  // A pen stroke is about 1/25 of a hex: on a small map it is drawn wider, so that it still shows.
  const thin = Math.max(0, 0.9 / (grid.size * zoom) - 0.03);
  const terrainAt = (key) => {
    const terrain = paint && key in paint ? paint[key] : grid.cells?.[key]?.terrain;
    return TERRAINS.includes(terrain) ? terrain : '';
  };
  const hexes = [];
  for (let row = Math.max(0, Math.min(r0, r1) - 1); row <= Math.min(grid.rows - 1, Math.max(r0, r1) + 1); row++) {
    for (let col = Math.max(0, Math.min(c0, c1) - 1); col <= Math.min(grid.cols - 1, Math.max(c0, c1) + 1); col++) {
      const key = hexKey(col, row),
        terrain = terrainAt(key),
        paper = (TERRAIN_PAPER[terrain] || BLANK)[theme];
      hexes.push({ key, col, row, terrain, paper, points: corners(grid, col, row), middle: center(grid, col, row) });
    }
  }
  // First the paper, then the hexes' sides, then what is in them: a side is shared, and no hex paints over it.
  for (const { points, paper } of hexes) {
    ctx.beginPath();
    points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    ctx.fillStyle = paper;
    ctx.fill();
  }
  // Far out the pen's wobble is too small to see: plain lines, all at once.
  const sketched = grid.size * zoom >= 20,
    sides = [[], []];
  for (const { col, row, terrain, points, middle } of hexes) {
    points.forEach((from, side) => {
      const to = points[(side + 1) % 6];
      const [c, r] = hexAt(grid, from[0] + to[0] - middle[0], from[1] + to[1] - middle[1]);
      const shared = inside(grid, c, r);
      if (shared && side > 2) return; // The hex on the other side draws it.
      // Inked around painted hexes; the bare grid is only pencilled in.
      const inked = terrain || (shared && terrainAt(hexKey(c, r)));
      if (sketched) drawEdge(ctx, col, row, side, from, to, { ink: inked ? ink : pencil, thin });
      else sides[inked ? 1 : 0].push([from, to]);
    });
  }
  sides.forEach((lines, inked) => {
    ctx.beginPath();
    for (const [from, to] of lines) {
      ctx.moveTo(...from);
      ctx.lineTo(...to);
    }
    ctx.strokeStyle = inked ? ink : pencil;
    ctx.lineWidth = 0.9 / zoom;
    ctx.stroke();
  });
  for (const { key, col, row, terrain, paper, middle } of hexes) {
    const [x, y] = middle;
    if (terrain) drawTerrain(ctx, terrain, col, row, middle, grid.size, { ink, paper, thin });
    if (legible) {
      ctx.fillStyle = dark ? '#9a9aa6' : '#6b665a';
      ctx.font = `${grid.size * 0.2}px system-ui, sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      ctx.fillText(hexLabel(key), x, y - grid.size * (grid.orientation === 'flat' ? 0.78 : 0.82));
    }
  }
  // The names go on last: on top of the hexes around them, they are read whole.
  if (names) paintNames(ctx, width, height, grid, view, { dark, avoid });
}

// Over the drawing (and the fog): the hex under the pointer, the chosen hex and the party.
// outlines: the grid's lines, faint, so the hexes under the fog can still be told apart and chosen.
// reach: the hexes the party can go to next, marked in its colour.
// names: the hexes' names over the fog, so it neither dims nor cuts them; hidden(key) keeps back a covered hex's.
export function paintMarks(
  ctx,
  width,
  height,
  grid,
  view,
  {
    hover = '',
    selected = '',
    party = '',
    dark = false,
    ratio = 1,
    outlines = false,
    reach = [],
    names = false,
    avoid = [],
    hidden,
  } = {},
) {
  const zoom = view.zoom.value;
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.setTransform(ratio * zoom, 0, 0, ratio * zoom, view.scrollX * zoom * ratio, view.scrollY * zoom * ratio);
  const outline = (key, color, widthPx, dash = []) => {
    const place = parseKey(key);
    if (!place || !inside(grid, ...place)) return;
    ctx.beginPath();
    corners(grid, ...place, grid.size - widthPx / zoom / 2).forEach(([x, y], i) =>
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y),
    );
    ctx.closePath();
    ctx.setLineDash(dash.map((n) => n / zoom));
    ctx.strokeStyle = color;
    ctx.lineWidth = widthPx / zoom;
    ctx.stroke();
    ctx.setLineDash([]);
  };
  if (outlines) {
    const left = -view.scrollX - grid.size,
      top = -view.scrollY - grid.size;
    const [c0, r0] = hexAt(grid, left, top),
      [c1, r1] = hexAt(grid, left + width / zoom + 2 * grid.size, top + height / zoom + 2 * grid.size);
    ctx.beginPath();
    for (let row = Math.max(0, Math.min(r0, r1) - 1); row <= Math.min(grid.rows - 1, Math.max(r0, r1) + 1); row++) {
      for (let col = Math.max(0, Math.min(c0, c1) - 1); col <= Math.min(grid.cols - 1, Math.max(c0, c1) + 1); col++) {
        corners(grid, col, row).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
        ctx.closePath();
      }
    }
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.22)';
    ctx.lineWidth = 1 / zoom;
    ctx.stroke();
  }
  for (const key of reach) {
    const place = parseKey(key);
    if (!place || !inside(grid, ...place) || key === selected) continue;
    ctx.beginPath();
    corners(grid, ...place, grid.size * 0.9).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    ctx.fillStyle = 'rgba(232, 89, 12, 0.16)';
    ctx.fill();
    outline(key, '#e8590c', 2, [6, 4]);
  }
  if (hover && hover !== selected) outline(hover, dark ? '#ced4da' : '#495057', 2, [6, 4]);
  if (selected) outline(selected, '#e67700', 4);
  if (names) paintNames(ctx, width, height, grid, view, { dark, avoid, hidden });
  const place = parseKey(party);
  if (place && inside(grid, ...place)) {
    // The party: a banner on a ring, the same size on screen at every zoom (but never larger than its hex).
    const [x, y] = center(grid, ...place),
      r = Math.min(grid.size * 0.42, 15 / zoom);
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = '#e8590c';
    ctx.fill();
    ctx.lineWidth = 2.5 / zoom;
    ctx.strokeStyle = '#ffffff';
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x - r * 0.35, y + r * 0.55);
    ctx.lineTo(x - r * 0.35, y - r * 0.6);
    ctx.lineTo(x + r * 0.5, y - r * 0.35);
    ctx.lineTo(x - r * 0.35, y - r * 0.1);
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 2 / zoom;
    ctx.lineJoin = 'round';
    ctx.stroke();
  }
}
