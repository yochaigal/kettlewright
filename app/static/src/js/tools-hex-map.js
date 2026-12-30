// The Tools' Hex map: a picture of the map in its result, and the same picture to download. Anyone can use it, so the
// picture is how someone without an account keeps the map.
import { MAX_SIDE, defaultGrid, gridBounds, paintGrid } from './maps/hexes.js';

// The size chosen on the card ("12x10") as a grid; the usual one for anything else.
export function hexSizeGrid(value) {
  const [cols, rows] = String(value ?? '')
    .split('x')
    .map(Number);
  const fits = (side) => Number.isInteger(side) && side >= 1 && side <= MAX_SIDE;
  return fits(cols) && fits(rows) ? { ...defaultGrid(), cols, rows } : defaultGrid();
}

// Draws a generated hex map this wide (CSS pixels): its grid, then its points of interest, numbered as in the result.
export function drawHexMap(canvas, graph, width, { dark = false, ratio = 1 } = {}) {
  const grid = graph.hex_grid,
    [, , mapWidth, mapHeight] = gridBounds(grid);
  const margin = grid.size * 0.2,
    zoom = width / (mapWidth + 2 * margin),
    height = Math.round((mapHeight + 2 * margin) * zoom);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  paintGrid(
    ctx,
    width,
    height,
    grid,
    { scrollX: margin, scrollY: margin, zoom: { value: zoom } },
    { dark, ratio, avoid: graph.nodes.map((node) => [node.x, node.y]) },
  );
  // A pin keeps its size on screen, but never outgrows its hex.
  const radius = Math.min(grid.size * 0.5, Math.max(grid.size * 0.3, 9 / zoom));
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  for (const node of graph.nodes) {
    ctx.beginPath();
    ctx.arc(node.x, node.y, radius, 0, Math.PI * 2);
    ctx.fillStyle = node.is_heart ? '#c92a2a' : '#1f1e1b';
    ctx.fill();
    ctx.lineWidth = radius / 7;
    ctx.strokeStyle = '#ffffff';
    ctx.stroke();
    ctx.fillStyle = '#ffffff';
    ctx.font = `700 ${radius * 1.2}px system-ui, sans-serif`;
    ctx.fillText(String(node.number), node.x, node.y + radius * 0.08);
  }
  return height;
}

// The map's picture for its result: as wide as the result is, redrawn when that or the theme changes.
export function hexMapPreview(graph, label) {
  const canvas = document.createElement('canvas');
  canvas.className = 'tools-hex-map';
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', label);
  const draw = () => {
    const width = canvas.clientWidth; // None while its result is closed.
    if (width)
      drawHexMap(canvas, graph, width, {
        dark: document.body.classList.contains('dark-mode'),
        ratio: window.devicePixelRatio || 1,
      });
  };
  new ResizeObserver(draw).observe(canvas);
  const theme = new MutationObserver(() => (canvas.isConnected ? draw() : theme.disconnect()));
  theme.observe(document.body, { attributes: true, attributeFilter: ['class'] });
  return canvas;
}

// The whole map as a PNG, large enough to print, on light paper whatever the theme.
export function downloadHexMap(graph, title) {
  const canvas = document.createElement('canvas');
  drawHexMap(canvas, graph, 1600);
  canvas.toBlob((blob) => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = `${title.replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '') || 'hex-map'}.png`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }, 'image/png');
}
