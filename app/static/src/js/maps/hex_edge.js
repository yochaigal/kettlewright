// The hand-drawn look of a hex map's lines: each side of a hex as a pen stroke, uneven like ink on paper.
// A side is in units of its own length, from (0, 0) to (1, 0), so one stroke serves every size. Strokes are picked by
// the hex's place and made once: a map looks the same each time it is drawn, and neighbouring sides differ.

export const EDGE_VARIANTS = 12;

// A small seeded generator (mulberry32): the same stroke from the same seed.
function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
// Which stroke a side of a hex gets: neighbours rarely get the same one.
export function edgeVariant(col, row, side) {
  const mixed = Math.imul(col * 73 + row * 179 + (side + 1) * 283 + 11, 2654435761) >>> 0;
  return (mixed >>> 16) % EDGE_VARIANTS;
}

// A curve through the points (Catmull-Rom).
function smooth(points, steps = 6) {
  const curve = [];
  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[Math.max(0, i - 1)],
      p1 = points[i],
      p2 = points[i + 1],
      p3 = points[Math.min(points.length - 1, i + 2)];
    for (let s = 0; s < steps; s++) {
      const t = s / steps;
      curve.push(
        [0, 1].map(
          (k) =>
            0.5 *
            (2 * p1[k] +
              (p2[k] - p0[k]) * t +
              (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t * t +
              (3 * p1[k] - p0[k] - 3 * p2[k] + p3[k]) * t * t * t),
        ),
      );
    }
  }
  curve.push(points.at(-1));
  return curve;
}

const WIDTH = 0.04,
  START = 0.75, // The stroke is thinner where the pen lands and where it lifts.
  END = 0.6;

// A side's strokes, each a closed shape: drawn in one go or, now and then, with the pen lifted on the way.
export function edgeInk(variant = 0) {
  const random = seeded(90000 + variant * 53);
  const stroke = (from, to) => {
    const path = smooth(
      [0, 0.33, 0.66, 1].map((t) => [from + (to - from) * t, t % 1 ? (random() * 2 - 1) * 0.013 : 0]),
    );
    const left = [],
      right = [];
    path.forEach(([x, y], i) => {
      const [ax, ay] = path[Math.max(0, i - 1)],
        [bx, by] = path[Math.min(path.length - 1, i + 1)];
      const length = Math.hypot(bx - ax, by - ay) || 1,
        t = i / (path.length - 1);
      const taper = t < 0.5 ? START + (1 - START) * t * 2 : END + (1 - END) * (1 - t) * 2;
      const half = (WIDTH / 2) * taper * (0.85 + random() * 0.3);
      const nx = (-(by - ay) / length) * half,
        ny = ((bx - ax) / length) * half;
      left.push([x + nx, y + ny]);
      right.push([x - nx, y - ny]);
    });
    return [...left, ...right.reverse()];
  };
  if (variant % 3) return [stroke(-0.01, 1.01)];
  const gap = 0.3 + random() * 0.4;
  return [stroke(-0.01, gap - 0.025), stroke(gap + 0.025, 1.01)];
}

// The strokes as canvas paths, each made the first time it is needed.
const made = new Map();
function edgePath(variant) {
  if (!made.has(variant)) {
    const path = new Path2D();
    for (const shape of edgeInk(variant)) {
      shape.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)));
      path.closePath();
    }
    made.set(variant, path);
  }
  return made.get(variant);
}

// thin: how much wider, in units of the side, the stroke gets so that it still shows on a small map.
export function drawEdge(ctx, col, row, side, [ax, ay], [bx, by], { ink, thin = 0 }) {
  const path = edgePath(edgeVariant(col, row, side)),
    size = Math.hypot(bx - ax, by - ay);
  ctx.save();
  ctx.translate(ax, ay);
  ctx.rotate(Math.atan2(by - ay, bx - ax));
  ctx.scale(size, size);
  ctx.fillStyle = ink;
  ctx.fill(path);
  if (thin > 0) {
    ctx.strokeStyle = ink;
    ctx.lineWidth = thin;
    ctx.stroke(path);
  }
  ctx.restore();
}
