// A hex map's grid in the map iframe (#520): one canvas under Excalidraw's drawing (the hexes and their terrain),
// one over it and over the fog (the hex under the pointer, the chosen hex, the party, and painting terrain).
import { center, hexCovered, keyAt, keysAlong, paintGrid, paintMarks, parseKey } from './hexes.js';

export function createHexLayer({ editor, getApi, onPaint }) {
  const under = document.createElement('canvas'),
    over = document.createElement('canvas');
  under.className = 'hex-grid';
  over.className = 'hex-marks';
  for (const canvas of [under, over]) canvas.setAttribute('aria-hidden', 'true');
  let state = {
      grid: null,
      dark: false,
      selected: '',
      party: '',
      outlines: false,
      reach: [],
      avoid: [],
      fog: null,
      seesAll: true,
    },
    tool = null,
    hover = '';
  let painting = null,
    pan = null,
    frame = null,
    host = null;
  function size(canvas, rect, ratio) {
    if (canvas.width !== Math.round(rect.width * ratio) || canvas.height !== Math.round(rect.height * ratio)) {
      canvas.width = Math.round(rect.width * ratio);
      canvas.height = Math.round(rect.height * ratio);
    }
  }
  function draw() {
    frame = null;
    const nextHost = editor.querySelector('.excalidraw'),
      api = getApi();
    if (!nextHost || !api || !state.grid) return;
    if (host !== nextHost) {
      host = nextHost;
      host.prepend(under);
      host.insertBefore(over, host.querySelector(':scope > .SVGLayer'));
    }
    // Over the fog: the fog canvas is added when the party map gets its state, after this one.
    const fog = host.querySelector(':scope > canvas.whiteboard-fog');
    if (fog && fog.nextSibling !== over) fog.after(over);
    const rect = host.getBoundingClientRect(),
      ratio = window.devicePixelRatio || 1,
      view = api.getAppState();
    size(under, rect, ratio);
    size(over, rect, ratio);
    over.style.pointerEvents = tool !== null ? 'auto' : 'none';
    // Where there is fog, the names go over it, but not a covered hex's: its label could stick out into the next hex.
    const foggy = Boolean(state.fog?.enabled),
      party = parseKey(state.party),
      avoid = party ? [...state.avoid, center(state.grid, ...party)] : state.avoid;
    paintGrid(under.getContext('2d'), rect.width, rect.height, state.grid, view, {
      dark: state.dark,
      ratio,
      paint: painting?.cells,
      names: !foggy,
      avoid,
    });
    paintMarks(over.getContext('2d'), rect.width, rect.height, state.grid, view, {
      hover,
      selected: state.selected,
      party: state.party,
      dark: state.dark,
      ratio,
      outlines: state.outlines,
      reach: state.reach,
      names: foggy,
      avoid,
      hidden: (key) => !state.seesAll && hexCovered(state.fog, state.grid, key),
    });
  }
  function redraw() {
    if (frame === null) frame = requestAnimationFrame(draw);
  }
  function scenePoint(event) {
    const view = getApi().getAppState(),
      rect = host.getBoundingClientRect(),
      zoom = view.zoom.value;
    return [(event.clientX - rect.left) / zoom - view.scrollX, (event.clientY - rect.top) / zoom - view.scrollY];
  }
  const keyFor = (event) => keyAt(state.grid, ...scenePoint(event));
  // Every hex between the last pointer event and this one, so a quick drag leaves no gaps.
  function paintTo(event) {
    const point = scenePoint(event);
    for (const key of keysAlong(state.grid, painting.last || point, point))
      if (!(key in painting.cells)) painting.cells[key] = tool || null;
    painting.last = point;
  }
  // Painting terrain: drag across hexes; they are sent together when the button is released.
  over.addEventListener('pointerdown', (event) => {
    if (tool === null || !getApi() || painting || pan) return;
    if (event.button !== 0 && event.button !== 1) return;
    event.preventDefault();
    event.stopPropagation();
    over.setPointerCapture(event.pointerId);
    if (event.button === 1) {
      pan = [event.clientX, event.clientY];
      return;
    }
    painting = { cells: {}, last: null };
    paintTo(event);
    redraw();
  });
  over.addEventListener('pointermove', (event) => {
    if (!getApi() || !host) return;
    if (pan) {
      const view = getApi().getAppState();
      getApi().updateScene({
        appState: {
          scrollX: view.scrollX + (event.clientX - pan[0]) / view.zoom.value,
          scrollY: view.scrollY + (event.clientY - pan[1]) / view.zoom.value,
        },
      });
      pan = [event.clientX, event.clientY];
      return;
    }
    const key = keyFor(event);
    if (key !== hover) {
      hover = key;
      redraw();
    }
    if (painting) {
      paintTo(event);
      redraw();
    }
  });
  const end = (event) => {
    if (over.hasPointerCapture(event.pointerId)) over.releasePointerCapture(event.pointerId);
    pan = null;
    if (!painting) return;
    const { cells } = painting;
    painting = null;
    if (Object.keys(cells).length) onPaint({ hexes: Object.keys(cells), terrain: tool || null });
    redraw();
  };
  over.addEventListener('pointerup', end);
  over.addEventListener('pointercancel', () => {
    painting = null;
    pan = null;
    redraw();
  });
  over.addEventListener('pointerleave', () => {
    if (hover) {
      hover = '';
      redraw();
    }
  });
  // Without a tool the layer lets pointers through; it still shows the hex under them (setHover).
  const resize = new ResizeObserver(redraw);
  resize.observe(editor);
  return {
    redraw,
    setState(next) {
      state = { ...state, ...next };
      redraw();
    },
    // A terrain to paint, '' to clear terrain, null to stop painting.
    setTool(value) {
      tool = value;
      painting = null;
      redraw();
    },
    setHover(key) {
      if (key !== hover) {
        hover = key;
        redraw();
      }
    },
    keyAt: (x, y) => (state.grid ? keyAt(state.grid, x, y) : ''),
    destroy() {
      resize.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
      under.remove();
      over.remove();
    },
  };
}
