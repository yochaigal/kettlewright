// Hex maps (#520): a grid of hexes the Warden sizes and paints with terrain, under the map's drawing.
// A hex is named "c,r" (column, row, from 0) and shown as four digits ("0304", from 01). Flat-top grids shift odd
// columns down half a hex; pointy-top grids shift odd rows right. The first hex's corner is at (0, 0) of the drawing.
// The same maths is in app/lib/hexes.py; keep the two in step.

export const TERRAINS = ['plains', 'forest', 'hills', 'mountains', 'swamp', 'water', 'desert', 'tundra'];
// Fill (light and dark theme) and the ink of its symbol. Every terrain has a symbol: colour is never the only cue.
export const TERRAIN_STYLES = {
  plains: { fill: '#e9f2c9', dark: '#3b4527', ink: '#6f8a2e' },
  forest: { fill: '#b7d9a8', dark: '#24442a', ink: '#2b6d3d' },
  hills: { fill: '#e6d3a3', dark: '#4a3f24', ink: '#8a6a2a' },
  mountains: { fill: '#cfc6bd', dark: '#3f3a36', ink: '#5f554c' },
  swamp: { fill: '#bfd3b8', dark: '#2d3d33', ink: '#4b6b4f' },
  water: { fill: '#b9dcf2', dark: '#1f3a52', ink: '#1971c2' },
  desert: { fill: '#f4e3b5', dark: '#544522', ink: '#b0852c' },
  tundra: { fill: '#e6eef2', dark: '#38434a', ink: '#6c8796' },
};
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

// A terrain's symbol, drawn in ink at the hex centre; s is the hex size.
function symbol(ctx, terrain, x, y, s) {
  const u = s / 6;
  ctx.beginPath();
  if (terrain === 'forest') {
    for (const [dx, dy] of [
      [-1.4, 0.5],
      [1.4, 0.5],
      [0, -0.6],
    ]) {
      ctx.moveTo(x + dx * u - u, y + dy * u + u);
      ctx.lineTo(x + dx * u, y + dy * u - u);
      ctx.lineTo(x + dx * u + u, y + dy * u + u);
      ctx.closePath();
      ctx.moveTo(x + dx * u, y + dy * u + u);
      ctx.lineTo(x + dx * u, y + dy * u + 1.6 * u);
    }
  } else if (terrain === 'hills') {
    for (const dx of [-1.1, 1.1]) {
      ctx.moveTo(x + dx * u - 1.2 * u, y + 0.6 * u);
      ctx.quadraticCurveTo(x + dx * u, y - 1.4 * u, x + dx * u + 1.2 * u, y + 0.6 * u);
    }
  } else if (terrain === 'mountains') {
    ctx.moveTo(x - 2.4 * u, y + 1.2 * u);
    ctx.lineTo(x - 0.8 * u, y - 1.4 * u);
    ctx.lineTo(x + 0.2 * u, y + 0.2 * u);
    ctx.lineTo(x + 1 * u, y - 0.8 * u);
    ctx.lineTo(x + 2.4 * u, y + 1.2 * u);
  } else if (terrain === 'swamp') {
    ctx.moveTo(x - 2 * u, y + u);
    ctx.lineTo(x + 2 * u, y + u);
    for (const dx of [-1, 0, 1]) {
      ctx.moveTo(x + dx * u, y + u);
      ctx.lineTo(x + dx * u, y - 0.6 * u);
    }
    ctx.moveTo(x - 1.6 * u, y + u);
    ctx.lineTo(x - 1.9 * u, y);
    ctx.moveTo(x + 1.6 * u, y + u);
    ctx.lineTo(x + 1.9 * u, y);
  } else if (terrain === 'water') {
    for (const dy of [-0.6, 0.6]) {
      ctx.moveTo(x - 2 * u, y + dy * u);
      ctx.bezierCurveTo(x - u, y + dy * u - 0.8 * u, x, y + dy * u + 0.8 * u, x + u, y + dy * u);
      ctx.quadraticCurveTo(x + 1.5 * u, y + dy * u - 0.5 * u, x + 2 * u, y + dy * u);
    }
  } else if (terrain === 'desert') {
    for (const [dx, dy] of [
      [-1.4, 0.6],
      [0, -0.6],
      [1.4, 0.6],
      [-0.7, -1.6],
      [0.7, 1.6],
      [-2, -0.6],
      [2, -0.6],
    ]) {
      ctx.moveTo(x + dx * u + 0.25 * u, y + dy * u);
      ctx.arc(x + dx * u, y + dy * u, 0.25 * u, 0, Math.PI * 2);
    }
  } else if (terrain === 'tundra') {
    for (let i = 0; i < 3; i++) {
      const angle = (i * Math.PI) / 3 + Math.PI / 2;
      ctx.moveTo(x - 1.4 * u * Math.cos(angle), y - 1.4 * u * Math.sin(angle));
      ctx.lineTo(x + 1.4 * u * Math.cos(angle), y + 1.4 * u * Math.sin(angle));
    }
  } else if (terrain === 'plains') {
    for (const [dx, dy] of [
      [-1.3, 0.4],
      [0.2, -0.6],
      [1.4, 0.6],
    ]) {
      ctx.moveTo(x + dx * u - 0.4 * u, y + dy * u + 0.6 * u);
      ctx.lineTo(x + dx * u - 0.6 * u, y + dy * u - 0.3 * u);
      ctx.moveTo(x + dx * u, y + dy * u + 0.6 * u);
      ctx.lineTo(x + dx * u, y + dy * u - 0.6 * u);
      ctx.moveTo(x + dx * u + 0.4 * u, y + dy * u + 0.6 * u);
      ctx.lineTo(x + dx * u + 0.6 * u, y + dy * u - 0.3 * u);
    }
  }
  ctx.stroke();
  if (terrain === 'desert') ctx.fill();
}

// The grid itself, under the drawing: the paper around it, each hex in its terrain, numbers once they are legible.
// view: the editor's {scrollX, scrollY, zoom}. paint: hexes being painted ({key: terrain or null}).
export function paintGrid(ctx, width, height, grid, view, { dark = false, paint = null, ratio = 1 } = {}) {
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
  const lineWidth = 1 / zoom,
    legible = grid.size * zoom >= 26,
    named = grid.size * zoom >= 14;
  // A hex's name stays readable when zoomed out: at least 11px on screen, never wider than its hex.
  const nameSize = Math.min(grid.size * 0.42, Math.max(grid.size * 0.22, 11 / zoom));
  const names = [];
  for (let row = Math.max(0, Math.min(r0, r1) - 1); row <= Math.min(grid.rows - 1, Math.max(r0, r1) + 1); row++) {
    for (let col = Math.max(0, Math.min(c0, c1) - 1); col <= Math.min(grid.cols - 1, Math.max(c0, c1) + 1); col++) {
      const key = hexKey(col, row),
        cell = grid.cells?.[key] || {};
      const terrain = paint && key in paint ? paint[key] : cell.terrain,
        style = TERRAIN_STYLES[terrain];
      ctx.beginPath();
      corners(grid, col, row).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.fillStyle = style ? (dark ? style.dark : style.fill) : dark ? '#1d1d23' : '#fbf9f3';
      ctx.fill();
      ctx.strokeStyle = dark ? '#4a4a55' : '#a8a293';
      ctx.lineWidth = lineWidth;
      ctx.stroke();
      const [x, y] = center(grid, col, row);
      if (style) {
        ctx.strokeStyle = ctx.fillStyle = dark ? style.fill : style.ink;
        ctx.lineWidth = Math.max(lineWidth, grid.size / 40);
        ctx.lineCap = ctx.lineJoin = 'round';
        symbol(ctx, terrain, x, y, grid.size);
      }
      if (legible) {
        ctx.fillStyle = dark ? '#9a9aa6' : '#6b665a';
        ctx.font = `${grid.size * 0.2}px system-ui, sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        ctx.fillText(hexLabel(key), x, y - grid.size * (grid.orientation === 'flat' ? 0.78 : 0.82));
      }
      if (named && cell.name) names.push([cell.name, x, y, style]);
    }
  }
  // The names go on last. One near the foot of its hex, where the hex narrows, runs over the neighbours below, and
  // those are drawn after it: on top of them, it is read whole.
  ctx.font = `600 ${nameSize}px system-ui, sans-serif`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'bottom';
  ctx.lineJoin = 'round';
  ctx.lineWidth = 3 / zoom;
  for (const [text, x, y, style] of names) {
    // On a halo of the hex's own colour, so it reads over the terrain symbol and the neighbours' lines.
    const name = text.length > 18 ? `${text.slice(0, 17)}…` : text;
    ctx.strokeStyle = style ? (dark ? style.dark : style.fill) : dark ? '#1d1d23' : '#fbf9f3';
    ctx.strokeText(name, x, y + grid.size * 0.82, grid.size * 1.7);
    ctx.fillStyle = dark ? '#f1f3f5' : '#1f1e1b';
    ctx.fillText(name, x, y + grid.size * 0.82, grid.size * 1.7);
  }
}

// Over the drawing (and the fog): the hex under the pointer, the chosen hex and the party.
// outlines: the grid's lines, faint, so the hexes under the fog can still be told apart and chosen.
// reach: the hexes the party can go to next, marked in its colour.
export function paintMarks(
  ctx,
  width,
  height,
  grid,
  view,
  { hover = '', selected = '', party = '', dark = false, ratio = 1, outlines = false, reach = [] } = {},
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
