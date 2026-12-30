// The hand-drawn look of a hex map: each terrain and each side of a hex as pen strokes, uneven like ink on paper.
// Everything here is in units of a hex's radius, around its centre (y down), so one drawing serves every size.
// Drawings are picked by the hex's place and made once: a map looks the same each time it is drawn, and hexes of the
// same terrain differ from one another.

const VARIANTS = 8;
const EDGE_VARIANTS = 12;

// A small seeded generator (mulberry32): the same drawing from the same seed.
function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
// Which drawing the hex (or its side) gets: neighbours rarely get the same one.
export function variantOf(col, row, salt = 0, count = VARIANTS) {
  const mixed = Math.imul(col * 73 + row * 179 + salt * 283 + 11, 2654435761) >>> 0;
  return (mixed >>> 16) % count;
}

// A curve through the points (Catmull-Rom).
function smooth(points, steps = 6) {
  if (points.length < 3) return points;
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

// A sheet to draw on: layers of closed shapes, in ink or in the hex's own colour ('paper': it hides what is behind).
function sheet(random) {
  const layers = [];
  const add = (kind, shape) => {
    if (layers.at(-1)?.kind !== kind) layers.push({ kind, shapes: [] });
    layers.at(-1).shapes.push(shape);
  };
  const pen = {
    layers,
    random,
    jitter: (amount) => (random() * 2 - 1) * amount,
    paper: (points) => add('paper', points),
    // One stroke: w is its width, heavier in the middle and thinner where the pen lands (start) and lifts (end).
    line(points, w = 0.035, { start = 0.5, end = 0.25, curve = false } = {}) {
      const path = curve ? smooth(points) : points,
        left = [],
        right = [];
      path.forEach(([x, y], i) => {
        const [ax, ay] = path[Math.max(0, i - 1)],
          [bx, by] = path[Math.min(path.length - 1, i + 1)];
        const length = Math.hypot(bx - ax, by - ay) || 1,
          t = i / (path.length - 1);
        const taper = t < 0.5 ? start + (1 - start) * t * 2 : end + (1 - end) * (1 - t) * 2;
        const half = (w / 2) * taper * (0.85 + random() * 0.3);
        const nx = (-(by - ay) / length) * half,
          ny = ((bx - ax) / length) * half;
        left.push([x + nx, y + ny]);
        right.push([x - nx, y - ny]);
      });
      add('ink', [...left, ...right.reverse()]);
    },
    dot(x, y, r = 0.02) {
      add(
        'ink',
        Array.from({ length: 6 }, (_, i) => {
          const angle = (-i * Math.PI) / 3; // The same way round as line(), so shapes add up where they overlap.
          return [x + r * Math.cos(angle) * (0.8 + random() * 0.4), y + r * Math.sin(angle) * (0.8 + random() * 0.4)];
        }),
      );
    },
  };
  return pen;
}

// A few blades of grass, loose from one another.
function tuft(pen, x, y, size) {
  const blades = pen.random() < 0.4 ? [-0.7, 0.55] : [-0.8, -0.05, 0.75];
  for (const lean of blades) {
    const foot = x + lean * size * 0.45,
      tall = size * (1 - Math.abs(lean) * 0.35) * (0.85 + pen.random() * 0.3);
    pen.line(
      [
        [foot, y + pen.jitter(0.012)],
        [foot + lean * size * 0.18, y - tall * 0.5],
        [foot + lean * size * 0.5, y - tall],
      ],
      0.03,
      { start: 0.8, end: 0.35 },
    );
  }
}

// A peak: two rough slopes, the ridge between them and the shaded side hatched.
function peak(pen, x, y, half, height) {
  const j = pen.jitter,
    base = y + height;
  const slope = (side, reach) => [
    [x, y],
    [x + side * reach * 0.22 + j(0.015), y + height * 0.27],
    [x + side * reach * 0.42 + j(0.02), y + height * 0.42],
    [x + side * reach * 0.68 + j(0.02), y + height * 0.72],
    [x + side * reach, base + j(0.03)],
  ];
  const left = slope(-1, half),
    right = slope(1, half * (1 + pen.random() * 0.15));
  pen.paper([...left].reverse().concat(right.slice(1)));
  const ridge = [
    [x, y],
    [x + half * 0.1, y + height * 0.2],
    [x - half * 0.04, y + height * 0.36],
    [x + half * 0.13, y + height * 0.55],
    [x + half * 0.02 + j(0.02), y + height * 0.72],
  ];
  const at = (line, t) => {
    const place = Math.min(0.999, t) * (line.length - 1),
      i = Math.floor(place),
      f = place - i;
    return [0, 1].map((k) => line[i][k] + (line[i + 1][k] - line[i][k]) * f);
  };
  // Hatching, close together near the top and shorter toward the foot.
  const count = Math.round(5 + height * 7);
  for (let i = 0; i < count; i++) {
    const t = 0.1 + (i / count) * 0.72,
      from = at(left, t),
      to = at(ridge, Math.min(0.98, t + 0.14)),
      reach = (0.92 - t * 0.55) * (0.75 + pen.random() * 0.3);
    pen.line(
      [
        [from[0] + 0.01, from[1]],
        [from[0] + (to[0] - from[0]) * reach, from[1] + (to[1] - from[1]) * reach + 0.02],
      ],
      0.036 * (1.15 - t * 0.6),
      { start: 0.9, end: 0.2 },
    );
  }
  pen.line([...left].reverse(), 0.045, { start: 0.3, end: 0.9 });
  pen.line(right, 0.05, { start: 0.9, end: 0.35 });
  pen.line(ridge, 0.03, { start: 0.9, end: 0.2 });
}

// A hill: one sweep of the pen, with a heavy shaded flank.
function hill(pen, x, y, half, height) {
  const j = pen.jitter;
  const back = [
    [x - half, y],
    [x - half * 0.62, y - height * 0.62 + j(0.015)],
    [x - half * 0.08, y - height],
    [x + half * 0.5, y - height * 0.72 + j(0.015)],
    [x + half, y - height * 0.08],
  ];
  const curve = smooth(back);
  pen.paper(curve);
  pen.line(back, 0.05, { start: 0.45, end: 0.25, curve: true });
  for (let i = 0; i < 7; i++) {
    const [px, py] = curve[3 + i],
      length = height * (0.42 - Math.abs(i - 2.5) * 0.055) * (0.8 + pen.random() * 0.4);
    pen.line(
      [
        [px, py],
        [px - length * 0.35, py + length],
      ],
      0.038,
      { start: 1, end: 0.15 },
    );
  }
}

// A leafy tree: a lumpy crown shaded on one side, over a crooked trunk on a line of ground.
function tree(pen, x, y, size) {
  const j = pen.jitter,
    crown = y - size * 0.62;
  pen.line(
    [
      [x - size * 0.42, y + j(0.01)],
      [x, y + size * 0.03],
      [x + size * 0.32, y + j(0.01)],
    ],
    0.03,
  );
  for (const side of [-1, 1])
    pen.line(
      [
        [x + side * size * 0.07, y],
        [x + side * size * 0.045 + j(0.008), y - size * 0.25],
        [x + side * size * 0.06, crown + size * 0.1],
      ],
      0.032,
      { start: 1, end: 0.8 },
    );
  // Lumps of uneven size: each bulges out, then dips in before the next.
  const lumps = Array.from({ length: 7 + Math.floor(pen.random() * 3) }, () => 0.55 + pen.random() * 0.9),
    round = lumps.reduce((sum, lump) => sum + lump, 0),
    outline = [];
  let along = pen.random() * round;
  for (const lump of lumps) {
    const bulge = 0.96 + lump * 0.1 + j(0.05);
    for (const [part, out] of [
      [0, 0.88 + j(0.04)],
      [0.3, bulge],
      [0.72, bulge],
    ]) {
      const angle = ((along + part * lump) / round) * Math.PI * 2;
      outline.push([x + Math.cos(angle) * 0.52 * out * size, crown + Math.sin(angle) * 0.41 * out * size]);
    }
    along += lump;
  }
  outline.push(outline[0]);
  const curve = smooth(outline, 4);
  pen.paper(curve);
  for (let i = 0; i < 7; i++) {
    const t = i / 6,
      hx = x - size * (0.4 - t * 0.42),
      hy = crown + size * (0.02 + t * 0.24);
    pen.line(
      [
        [hx + size * 0.13, hy - size * (0.2 + pen.random() * 0.08)],
        [hx, hy + size * 0.04],
      ],
      0.036,
      { start: 0.3, end: 0.9 },
    );
  }
  pen.line(curve, 0.042, { start: 0.7, end: 0.7 });
}

// A dune: a low crest that breaks on one side, with sand on its slope.
function dune(pen, x, y, half, height) {
  const j = pen.jitter;
  const crest = [
    [x - half, y],
    [x - half * 0.55, y - height * 0.45 + j(0.01)],
    [x - half * 0.1, y - height],
    [x + half * 0.25, y - height * 0.62],
    [x + half * 0.6, y - height * 0.38 + j(0.01)],
    [x + half, y + height * 0.1],
  ];
  pen.paper(smooth(crest));
  pen.line(crest, 0.042, { start: 0.3, end: 0.25, curve: true });
  pen.line(
    [
      [x - half * 0.1, y - height],
      [x + half * 0.02, y - height * 0.6],
      [x - half * 0.08, y - height * 0.3],
      [x + half * 0.08, y + height * 0.05],
    ],
    0.026,
    { start: 0.9, end: 0.2, curve: true },
  );
  for (let i = 0; i < 6; i++)
    pen.dot(x + half * (0.12 + pen.random() * 0.6), y - height * (0.32 - pen.random() * 0.5), 0.015);
  for (let i = 0; i < 3; i++) {
    const at = x - half * (0.24 + i * 0.13);
    pen.line(
      [
        [at, y - height * (0.72 - i * 0.16)],
        [at - half * 0.05, y - height * (0.36 - i * 0.14)],
      ],
      0.026,
      { start: 0.9, end: 0.2 },
    );
  }
}

const wave = (x, y, half, height, bumps) =>
  Array.from({ length: bumps * 2 + 1 }, (_, i) => [
    x - half + (half * i) / bumps,
    y + (i % 2 ? -height : height * 0.4),
  ]);

// Where things stand in a hex, back to front: one of these, or its mirror image. [x, y, scale]
function layout(pen, choices) {
  const side = pen.random() < 0.5 ? -1 : 1,
    places = choices[Math.floor(pen.random() * choices.length)];
  return places.map(([x, y, scale]) => [side * x + pen.jitter(0.05), y + pen.jitter(0.035), scale]);
}

const DRAW = {
  plains(pen) {
    const places = layout(pen, [
      [
        [-0.34, -0.14],
        [0.3, 0.3],
      ],
      [
        [-0.4, 0.08],
        [0.34, -0.22],
        [0.1, 0.42],
      ],
      [
        [0.02, -0.3],
        [-0.36, 0.26],
        [0.42, 0.16],
      ],
    ]);
    for (const [x, y] of places) tuft(pen, x + pen.jitter(0.06), y + pen.jitter(0.05), 0.17 + pen.random() * 0.06);
    if (pen.random() < 0.6) for (let i = 0; i < 2; i++) pen.dot(pen.jitter(0.5), pen.jitter(0.35), 0.015);
  },
  forest(pen) {
    const places = layout(pen, [
      [
        [-0.36, 0.1, 0.56],
        [0.38, 0.18, 0.62],
        [-0.02, 0.52, 0.74],
      ],
      [
        [-0.28, 0.2, 0.68],
        [0.3, 0.5, 0.74],
      ],
      [
        [0.02, -0.02, 0.52],
        [-0.34, 0.4, 0.72],
        [0.34, 0.5, 0.7],
      ],
    ]);
    for (const [x, y, size] of places) tree(pen, x, y, size);
  },
  hills(pen) {
    const places = layout(pen, [
      [
        [0.22, 0, 0.44],
        [-0.26, 0.2, 0.42],
        [0.16, 0.46, 0.4],
      ],
      [
        [0.2, -0.04, 0.42],
        [-0.08, 0.34, 0.56],
      ],
      [
        [-0.02, -0.1, 0.36],
        [-0.3, 0.18, 0.4],
        [0.3, 0.3, 0.46],
      ],
    ]);
    for (const [x, y, half] of places) hill(pen, x, y, half, half * 0.6);
  },
  mountains(pen) {
    const places = layout(pen, [
      [
        [0.36, -0.3, 0.52],
        [-0.4, -0.2, 0.5],
        [0, -0.44, 0.92],
      ],
      [
        [0.2, -0.46, 0.76],
        [-0.24, -0.2, 0.66],
      ],
      [
        [-0.12, -0.46, 0.66],
        [0.4, -0.14, 0.5],
        [-0.36, 0.02, 0.48],
        [0.1, -0.08, 0.58],
      ],
    ]);
    for (const [x, y, height] of places) peak(pen, x, y, height * 0.52, height);
  },
  swamp(pen) {
    const j = pen.jitter;
    for (const [x, y, half] of layout(pen, [
      [
        [0.12, -0.38, 0.3],
        [-0.28, -0.14, 0.34],
        [0.34, 0.02, 0.32],
        [-0.12, 0.24, 0.42],
        [0.16, 0.46, 0.3],
      ],
    ])) {
      const at = x + j(0.07),
        level = y + j(0.02);
      pen.line(
        [
          [at - half, level + j(0.012)],
          [at, level + j(0.012)],
          [at + half, level + j(0.012)],
        ],
        0.034,
        { start: 0.5, end: 0.3 },
      );
      if (pen.random() < 0.75) tuft(pen, at + j(half * 0.5), level, 0.18);
    }
  },
  water(pen) {
    const j = pen.jitter;
    for (const [x, y, bumps] of layout(pen, [
      [
        [0.1, -0.36, 3],
        [-0.3, -0.12, 3],
        [0.38, 0.04, 3],
        [-0.1, 0.26, 4],
        [0.16, 0.48, 2],
      ],
    ]))
      pen.line(wave(x, y, bumps * (0.11 + j(0.01)), 0.05, bumps), 0.04, { start: 0.4, end: 0.3, curve: true });
  },
  desert(pen) {
    const places = layout(pen, [
      [
        [-0.26, -0.08, 0.46],
        [0.32, 0.14, 0.44],
        [-0.1, 0.46, 0.48],
      ],
      [
        [0.16, -0.02, 0.56],
        [-0.14, 0.38, 0.6],
      ],
    ]);
    for (const [x, y, half] of places) dune(pen, x, y, half, half * 0.56);
  },
  tundra(pen) {
    const j = pen.jitter;
    // Snowdrifts, and flakes over them.
    for (const [x, y, half] of [
      [-0.2, 0.18, 0.42],
      [0.26, 0.44, 0.38],
    ]) {
      const at = x + j(0.06);
      pen.line(
        [
          [at - half, y + 0.05],
          [at - half * 0.3, y - 0.07],
          [at + half * 0.3, y],
          [at + half, y - 0.03],
        ],
        0.036,
        { start: 0.4, end: 0.2, curve: true },
      );
    }
    for (const [x, y, size] of [
      [-0.34, -0.2, 0.13],
      [0.3, -0.06, 0.16],
      [0.02, -0.4, 0.1],
    ]) {
      const cx = x + j(0.07),
        cy = y + j(0.05),
        turn = pen.random();
      for (let i = 0; i < 3; i++) {
        const angle = turn + (i * Math.PI) / 3,
          dx = Math.cos(angle) * size,
          dy = Math.sin(angle) * size;
        pen.line(
          [
            [cx - dx, cy - dy],
            [cx, cy],
            [cx + dx, cy + dy],
          ],
          0.034,
          { start: 0.5, end: 0.4 },
        );
      }
    }
    for (let i = 0; i < 4; i++) pen.dot(j(0.6), j(0.42), 0.018);
  },
};

// A terrain's drawing: layers of {kind: 'ink' or 'paper', shapes: [[[x, y], ...], ...]}, back to front.
export function terrainInk(terrain, variant = 0) {
  if (!DRAW[terrain]) return [];
  const pen = sheet(seeded(Object.keys(DRAW).indexOf(terrain) * 1000 + variant * 37 + 5));
  DRAW[terrain](pen);
  return pen.layers;
}

// A side of a hex, from (0, 0) to (1, 0): drawn in one go or, now and then, with the pen lifted on the way.
export function edgeInk(variant = 0) {
  const pen = sheet(seeded(90000 + variant * 53)),
    j = pen.jitter;
  const stroke = (from, to) => {
    const points = [0, 0.33, 0.66, 1].map((t) => [from + (to - from) * t, t % 1 ? j(0.013) : 0]);
    pen.line(points, 0.04, { start: 0.75, end: 0.6, curve: true });
  };
  if (variant % 3 === 0) {
    const gap = 0.3 + pen.random() * 0.4;
    stroke(-0.01, gap - 0.025);
    stroke(gap + 0.025, 1.01);
  } else stroke(-0.01, 1.01);
  return pen.layers;
}

// The layers as canvas paths, each made the first time it is needed.
const made = new Map();
function paths(name, variant, make) {
  const key = `${name}:${variant}`;
  if (!made.has(key))
    made.set(
      key,
      make().map(({ kind, shapes }) => {
        const path = new Path2D();
        for (const shape of shapes) {
          shape.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)));
          path.closePath();
        }
        return { kind, path };
      }),
    );
  return made.get(key);
}

// Fills the layers. thin: how much wider, in hex units, each ink shape gets so that it still shows on a small map.
function fill(ctx, layers, ink, paper, thin) {
  for (const { kind, path } of layers) {
    ctx.fillStyle = kind === 'ink' ? ink : paper;
    ctx.fill(path);
    if (kind === 'ink' && thin > 0) {
      ctx.strokeStyle = ink;
      ctx.lineWidth = thin;
      ctx.stroke(path);
    }
  }
}

// Terrains already drawn at the size and colours in use. A map repeats few drawings over many hexes, and copying a
// picture is far quicker than inking it again; a new zoom starts over.
let stamps = { look: '', pictures: new Map() };
const MARGIN = 1.1; // A drawing's reach from the hex's centre, with a little room.

export function drawTerrain(ctx, terrain, col, row, [x, y], size, { ink, paper, thin = 0 }) {
  const variant = variantOf(col, row),
    layers = paths(terrain, variant, () => terrainInk(terrain, variant));
  const view = ctx.getTransform(),
    scale = view.a * size; // Pixels to a hex's radius.
  if (scale > 120) {
    // Close up there are few hexes, and their pictures would be large.
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(size, size);
    fill(ctx, layers, ink, paper, thin);
    ctx.restore();
    return;
  }
  const look = `${scale} ${ink}`,
    half = Math.ceil(scale * MARGIN),
    key = `${terrain}:${variant}`;
  if (stamps.look !== look) stamps = { look, pictures: new Map() };
  let picture = stamps.pictures.get(key);
  if (!picture) {
    picture = document.createElement('canvas');
    picture.width = picture.height = 2 * half;
    const pen = picture.getContext('2d');
    pen.setTransform(scale, 0, 0, scale, half, half);
    fill(pen, layers, ink, paper, thin);
    stamps.pictures.set(key, picture);
  }
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0); // On whole pixels, so the copy stays sharp.
  ctx.drawImage(picture, Math.round(view.a * x + view.e) - half, Math.round(view.d * y + view.f) - half);
  ctx.restore();
}

export function drawEdge(ctx, col, row, side, [ax, ay], [bx, by], { ink, thin = 0 }) {
  const variant = variantOf(col, row, side + 1, EDGE_VARIANTS),
    size = Math.hypot(bx - ax, by - ay);
  ctx.save();
  ctx.translate(ax, ay);
  ctx.rotate(Math.atan2(by - ay, bx - ax));
  ctx.scale(size, size);
  fill(
    ctx,
    paths('edge', variant, () => edgeInk(variant)),
    ink,
    ink,
    thin,
  );
  ctx.restore();
}
