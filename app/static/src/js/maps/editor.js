import { h, render } from 'preact';
import {
  Excalidraw,
  convertToExcalidrawElements,
  restoreElements,
  CaptureUpdateAction,
  getCommonBounds,
} from 'excalidraw';
import {
  drawingFromScene,
  emptyDrawing,
  graphShapes,
  stableSeed,
  movedLocations,
  isManaged,
  graphHit,
  editableGeography,
  shapeGeometry,
  pinShapes,
  pinHit,
  pinDiameter,
  pinTooltip,
  partyShapes,
} from './scene.js';
import { createFogLayer } from './whiteboard_fog.js';
import { createHexLayer } from './hex_layer.js';
import { center, fogCovers, gridBounds, keyAt, keysAlong, neighbours, parseKey, traceHexes } from './hexes.js';
import { loadLibraries } from './libraries.js';
import {
  fittedViewport,
  imageViewport,
  clampToImage,
  wheelScrollsPage,
  PLAYERS_MAP_ID,
  isMapPicture,
  playersMap,
} from './viewport.js';
import { editorLocale } from './locale.js';
import { createPictures } from './pictures.js';
import { applyCanvasUI } from './canvas_ui.js';

let api,
  state,
  applying = false,
  lastDrawing = '',
  inputDrawingKey = '',
  graphKey = '',
  disposed = false,
  repairing = false,
  initialized = false;
let waterTarget = null,
  brushStartIds = null;
const pictures = createPictures({ getApi: () => api });
const savedDrawing = (elements, files) => drawingFromScene(elements, pictures.saved(files));
// Party map view only: the party's fog (Warden uncovers it) and pins (click to place one).
let fogLayer = null,
  fogPreview = false, // The Warden sees the fog as the players do.
  picking = false;
// A hex map (#520): its grid under the drawing, and the marks over it (maps/hex_layer.js).
let hexLayer = null;
const isHexMap = () => state?.graph?.kind === 'hex' && Boolean(state.graph.hex_grid);
const hexHelpers = () =>
  isHexMap()
    ? {
        trace: (ctx, keys) => traceHexes(ctx, state.graph.hex_grid, keys),
        keyAt: (x, y) => keyAt(state.graph.hex_grid, x, y),
        along: (a, b) => keysAlong(state.graph.hex_grid, a, b),
      }
    : null;
const send = (type, detail = {}) => parent.postMessage({ channel: 'kw-map', type, ...detail }, location.origin);
const managedElements = (graph) =>
  restoreElements(
    convertToExcalidrawElements(
      [
        ...graphShapes(graph, state.selected, state.selectedEdge),
        ...pinShapes(state.pins, state.selectedPin, pinDiameter(graph)),
        ...partyShapes(graph, state.partyNode),
      ],
      { regenerateIds: false },
    ),
    null,
  )
    // A fixed seed per shape (#612): the hand-drawn lines stay the same each time the map is redrawn.
    .map((element) => ({ ...element, seed: stableSeed(element.id) }));
const sceneKey = () =>
  JSON.stringify([
    state.graph.nodes,
    state.graph.edges,
    state.graph.pin_size,
    state.selected,
    state.selectedEdge,
    state.pins || [],
    state.selectedPin || '',
    state.partyNode ?? '',
  ]);

function syncFog() {
  if (!state?.fog || !api) return;
  if (!fogLayer)
    fogLayer = createFogLayer({
      editor: document.getElementById('editor'),
      getApi: () => api,
      warden: Boolean(state.fogWarden),
      onOperation: (operation) => send('fog-operation', { operation }),
      getHexes: hexHelpers,
    });
  fogLayer.setState(partyFog());
}
// The fog over an image map with a players' version (#519): it shows that version where it covers.
const partyFog = () =>
  !state.fog.image && isImageMap() && playersMap(api.getSceneElements())
    ? { ...state.fog, image: PLAYERS_MAP_ID }
    : state.fog;
function syncHexes() {
  if (!api) return;
  if (!isHexMap()) {
    // New map: Hex, then Drawing or Image. The grid goes with it.
    hexLayer?.destroy();
    hexLayer = null;
    return;
  }
  if (!hexLayer)
    hexLayer = createHexLayer({
      editor: document.getElementById('editor'),
      getApi: () => api,
      onPaint: (paint) => send('hex-paint', paint),
    });
  // A party's map: the grid shows through the fog, and the hexes the party can go to next are marked.
  const partyMap = !state.editing && Boolean(state.fog);
  hexLayer.setState({
    grid: state.graph.hex_grid,
    dark: Boolean(state.dark),
    selected: state.selectedHex || '',
    party: state.party || '',
    outlines: partyMap && Boolean(state.fog.enabled),
    reach: partyMap && state.party ? neighbours(state.graph.hex_grid, state.party) : [],
    avoid: [...state.graph.nodes, ...(state.pins || [])]
      .filter((pin) => Number.isFinite(pin.x) && Number.isFinite(pin.y))
      .map((pin) => [pin.x, pin.y]),
    fog: partyMap ? state.fog : null,
    seesAll: Boolean(state.fogWarden) && !fogPreview,
  });
  hexLayer.setTool(state.editing && typeof state.hexTool === 'string' ? state.hexTool : null);
}
const orderedScene = (free, managed) => [
  ...managed.filter(
    (e) =>
      e.customData?.nodeId &&
      state.graph.nodes.some((n) => String(n.id) === e.customData.nodeId && n.category === 'terrain'),
  ),
  ...free,
  ...managed.filter(
    (e) =>
      !e.customData?.nodeId ||
      !state.graph.nodes.some((n) => String(n.id) === e.customData.nodeId && n.category === 'terrain'),
  ),
];

// An image map (#506): its drawing is one locked picture at (0, 0), the lowest element. Pins and fog
// are in its coordinates. Readers see the picture alone: no grid, no editor UI, no canvas around it.
const isImageMap = () => state?.graph?.kind === 'image';
const mapImage = () => api?.getSceneElements().find(isMapPicture);
const imageBounds = (image) => [image.x, image.y, image.x + image.width, image.y + image.height];
let clamping = false;

function imageMapLook() {
  const image = isImageMap();
  document.body.classList.toggle('image-map', image);
  document.body.classList.toggle('image-map-reading', image && !state.editing);
  // Drawing on a map: the tools are a rail on the side, as on the whiteboard (editor.html).
  document.body.classList.toggle('drawing-editor', !image && Boolean(state.editing));
  // Clean view (Discord feedback): the page's toggles hide Excalidraw's controls (css/canvas_ui.css).
  document.body.classList.toggle('canvas-reading', !state.editing);
  applyCanvasUI(document.body, state.ui);
  if (isHexMap()) return { gridModeEnabled: false, viewBackgroundColor: 'transparent' }; // The hexes are the grid.
  if (image) return { gridModeEnabled: false, viewBackgroundColor: 'transparent', zenModeEnabled: !state.editing };
  // A map of points has no squares behind it (#612); a drawing keeps them while it is drawn.
  return { gridModeEnabled: state.editing && !['realm', 'forest', 'dungeon'].includes(state.graph?.kind) };
}

const HEX_MARGIN = 56; // Screen pixels kept clear at the top and bottom of a fitted hex map.
function fitDrawing() {
  if (!api) return;
  const elements = api.getSceneElements();
  if (!elements.length && !isHexMap()) return;
  const { width, height } = api.getAppState();
  const image = isImageMap() && mapImage();
  // A hex map fits its grid and whatever is drawn beyond it.
  let bounds = elements.length ? getCommonBounds(elements) : null;
  if (isHexMap()) {
    const grid = gridBounds(state.graph.hex_grid),
      party = parseKey(state.party || '');
    if (!state.editing && state.fog && party) {
      // A party's map opens on the party and the hexes around it, not on a grid that is mostly fog.
      const [x, y] = center(state.graph.hex_grid, ...party),
        reach = state.graph.hex_grid.size * 4.5;
      bounds = [
        Math.max(grid[0], x - reach),
        Math.max(grid[1], y - reach),
        Math.min(grid[2], x + reach),
        Math.min(grid[3], y + reach),
      ];
    } else {
      bounds = bounds
        ? [
            Math.min(bounds[0], grid[0]),
            Math.min(bounds[1], grid[1]),
            Math.max(bounds[2], grid[2]),
            Math.max(bounds[3], grid[3]),
          ]
        : grid;
    }
    // The drawing tools above and the zoom bar below sit over the map: the hexes fit between them.
    const view = fittedViewport(bounds, width, Math.max(120, height - 2 * HEX_MARGIN));
    view.scrollY += HEX_MARGIN / view.zoom.value;
    api.updateScene({ appState: view, captureUpdate: CaptureUpdateAction.NEVER });
    return;
  }
  api.updateScene({
    appState: image ? imageViewport(imageBounds(image), width, height) : fittedViewport(bounds, width, height),
    captureUpdate: CaptureUpdateAction.NEVER,
  });
}

// A pin chosen in a list (#533): the view keeps its zoom and centres on it (inside the picture, on an image map).
function centerOn({ x, y }) {
  if (!api || !Number.isFinite(x) || !Number.isFinite(y)) return;
  const { width, height, zoom } = api.getAppState();
  api.updateScene({
    appState: { scrollX: width / (2 * zoom.value) - x, scrollY: height / (2 * zoom.value) - y },
    captureUpdate: CaptureUpdateAction.NEVER,
  });
  keepInsideImage(api.getAppState());
}

// Readers zoom and pan inside the picture only.
function keepInsideImage(appState) {
  if (clamping || !isImageMap() || state.editing) return;
  const image = mapImage();
  const next = image && clampToImage(imageBounds(image), appState);
  if (!next) return;
  clamping = true;
  try {
    api.updateScene({ appState: next, captureUpdate: CaptureUpdateAction.NEVER });
  } finally {
    clamping = false;
  }
}

// New map > Image, or Replace image: the picture becomes the map's lowest element, locked. A replacement
// keeps the old picture's width, so pins and fog stay where they were on a new version of the same map.
function setMapImage({ dataURL, mimeType, width, height }) {
  if (!api || !state?.editing || !dataURL || !(width > 0) || !(height > 0)) return;
  const fileId = crypto.randomUUID().replaceAll('-', '');
  api.addFiles([{ id: fileId, dataURL, mimeType, created: Date.now() }]);
  const elements = api.getSceneElements();
  const current = mapImage();
  // A new picture: 1600 units on its long side, so pins and the fog brush keep their usual size on it.
  const scale = current ? current.width / width : 1600 / Math.max(width, height);
  const [image] = restoreElements(
    convertToExcalidrawElements(
      [
        {
          type: 'image',
          id: current?.id || 'map-image',
          fileId,
          x: current?.x ?? 0,
          y: current?.y ?? 0,
          width: width * scale,
          height: height * scale,
          locked: true,
          status: 'saved',
        },
      ],
      { regenerateIds: false },
    ),
    null,
  );
  // The players' version (#519) stays under the picture, its size.
  const players = playersMap(elements);
  const under = players ? [pictureElement({ ...image, id: PLAYERS_MAP_ID, fileId: players.fileId })] : [];
  api.updateScene({
    elements: [
      ...under,
      image,
      ...elements.filter((element) => element.id !== image.id && element.id !== PLAYERS_MAP_ID),
    ],
    appState: imageMapLook(),
    captureUpdate: CaptureUpdateAction.IMMEDIATELY,
  });
  fitDrawing();
}

const pictureElement = ({ id, fileId, x, y, width, height }) =>
  restoreElements(
    convertToExcalidrawElements([{ type: 'image', id, fileId, x, y, width, height, locked: true, status: 'saved' }], {
      regenerateIds: false,
    }),
    null,
  )[0];

// An image map's players' version (#519): drawn at the map picture's place and size, under it; or taken away.
function setPlayersMap({ dataURL, mimeType } = {}) {
  const picture = mapImage();
  if (!api || !state?.editing || !isImageMap() || !picture) return;
  const others = api.getSceneElements().filter((element) => element.id !== PLAYERS_MAP_ID);
  let under = [];
  if (dataURL) {
    const fileId = crypto.randomUUID().replaceAll('-', '');
    api.addFiles([{ id: fileId, dataURL, mimeType, created: Date.now() }]);
    under = [
      pictureElement({
        id: PLAYERS_MAP_ID,
        fileId,
        x: picture.x,
        y: picture.y,
        width: picture.width,
        height: picture.height,
      }),
    ];
  }
  api.updateScene({ elements: [...under, ...others], captureUpdate: CaptureUpdateAction.IMMEDIATELY });
  syncFog();
}

function applyState(next) {
  const selectionChanged = state?.selected !== next.selected;
  state = next;
  if (!api || !initialized) return;
  applying = true;
  try {
    const drawing = state.graph.drawing || emptyDrawing();
    const nextKey = sceneKey();
    const drawingKey = JSON.stringify(drawing);
    if (nextKey !== graphKey || drawingKey !== inputDrawingKey) {
      const free =
        drawingKey === inputDrawingKey
          ? api.getSceneElements().filter((element) => !isManaged(element))
          : restoreElements(drawing.elements, null);
      const managed = managedElements(state.graph);
      pictures.show(drawing.files);
      api.updateScene({ elements: orderedScene(free, managed), captureUpdate: CaptureUpdateAction.NEVER });
      // Revoked/replaced snapshots must not remain in undo history.
      if (!state.editing || drawingKey !== inputDrawingKey) api.history.clear();
      graphKey = nextKey;
      inputDrawingKey = drawingKey;
      lastDrawing = JSON.stringify(savedDrawing(api.getSceneElements(), api.getFiles()));
    }
    syncFog();
    syncHexes();
    applyCanvasUI(document.body, state.ui);
    if (isHexMap() !== document.body.classList.contains('hex-map')) {
      document.body.classList.toggle('hex-map', isHexMap());
      api.updateScene({ appState: imageMapLook(), captureUpdate: CaptureUpdateAction.NEVER });
      if (isHexMap())
        setTimeout(() => {
          if (!disposed) fitDrawing();
        }, 0); // New map > Hex: the whole grid in view.
    }
    if (isImageMap() !== document.body.classList.contains('image-map')) {
      api.updateScene({ appState: imageMapLook(), captureUpdate: CaptureUpdateAction.NEVER });
    }
    if (selectionChanged) {
      const selectedElementIds = state.selected ? { [`kw-node-${state.selected}`]: true } : {};
      api.updateScene({ appState: { selectedElementIds }, captureUpdate: CaptureUpdateAction.NEVER });
    }
  } finally {
    applying = false;
  }
}

function onChange(elements, appState, files) {
  fogLayer?.redraw(); // Fog follows panning and zooming.
  hexLayer?.redraw();
  if (!api || !state || applying || disposed) return;
  if (initialized) keepInsideImage(appState);
  if (!initialized) {
    if (appState.isLoading) return;
    initialized = true;
    lastDrawing = JSON.stringify(savedDrawing(elements, files));
    graphKey = sceneKey();
    send('mounted');
    setTimeout(() => {
      if (!disposed) {
        applyState(state);
        fitDrawing();
      }
    }, 0);
    return;
  }
  const selected = elements.find(
    (element) => appState.selectedElementIds[element.id] && element.customData?.kwType === 'location',
  );
  if (selected && selected.customData.nodeId !== state.selected) {
    state.selected = selected.customData.nodeId;
    send('select', { id: state.selected, scroll: false });
  }
  if (!state.editing) return;
  if (waterTarget !== null && appState.activeTool.type !== 'freedraw') {
    waterTarget = null;
    brushStartIds = null;
  }
  // Graph cards have their own delete/rename workflow. Restore erased, duplicated
  // graph glyphs instead of silently diverging from the saved graph. Terrain
  // and water explicitly support resized and reshaped geometry.
  const managed = elements.filter((element) => isManaged(element) && !element.isDeleted);
  // The players' pins (#482) are drawn here too, read only: they are expected, not damage.
  const expected = [
    ...graphShapes(state.graph, state.selected, state.selectedEdge),
    ...pinShapes(state.pins, state.selectedPin, pinDiameter(state.graph)),
    ...partyShapes(state.graph, state.partyNode),
  ];
  const damaged =
    managed.length !== expected.length ||
    expected.some((shape) => {
      const actual = managed.find((element) => element.id === shape.id);
      const node = state.graph.nodes.find((node) => String(node.id) === shape.customData?.nodeId);
      return (
        !actual ||
        (shape.customData?.kwType === 'location' &&
          !editableGeography(node) &&
          (actual.type !== shape.type ||
            actual.width !== shape.width ||
            actual.height !== shape.height ||
            actual.angle !== 0)) ||
        (shape.type === 'text' && actual.text !== shape.text)
      );
    });
  if (damaged && !repairing) {
    repairing = true;
    setTimeout(() => {
      repairing = false;
      if (!disposed) {
        graphKey = '';
        applyState(state);
      }
    }, 0);
  }
  const moves = movedLocations(elements, state.graph);
  const drawing = savedDrawing(elements, files);
  const key = JSON.stringify(drawing);
  if (key === lastDrawing && !moves.length) return;
  lastDrawing = key;
  inputDrawingKey = key;
  state.graph.drawing = drawing;
  for (const move of moves)
    Object.assign(
      state.graph.nodes.find((node) => String(node.id) === move.id),
      move,
    );
  send('change', { drawing, moves });
}

async function mount(next) {
  state = next;
  const drawing = next.graph.drawing || emptyDrawing();
  const library = next.editing ? loadLibraries() : Promise.resolve({ items: [], failed: false });
  inputDrawingKey = JSON.stringify(drawing);
  await pictures.soon(drawing.files);
  if (disposed) return;
  render(
    h(Excalidraw, {
      excalidrawAPI: (instance) => {
        api = instance;
        pictures.show(drawing.files);
        library.then((result) => {
          if (!disposed && result.failed)
            api?.setToast({
              message: next.libraryError || 'Some map libraries could not load. Reload the editor to retry.',
            });
        });
      },
      initialData: {
        elements: orderedScene(restoreElements(drawing.elements, null), managedElements(next.graph)),
        libraryItems: library.then((result) => result.items),
        appState: imageMapLook(),
      },
      viewModeEnabled: !next.editing,
      theme: state.dark ? 'dark' : 'light',
      langCode: editorLocale(next.lang),
      onChange,
      validateEmbeddable: () => false,
      UIOptions: { canvasActions: { loadScene: false, saveToActiveFile: false, export: false, toggleTheme: false } },
    }),
    document.getElementById('editor'),
  );
}

window.addEventListener('message', (event) => {
  if (event.source !== parent || event.origin !== location.origin || event.data?.channel !== 'kw-map') return;
  const message = event.data;
  if (message.type === 'state') {
    if (!state) mount(message);
    else {
      applyState(message);
      // Keep the host's theme in sync without remounting the editor.
      api?.updateScene({ appState: { theme: message.dark ? 'dark' : 'light' } });
    }
  } else if (message.type === 'fit') fitDrawing();
  else if (message.type === 'center') centerOn(message);
  else if (message.type === 'set-image') setMapImage(message);
  else if (message.type === 'set-players-map') setPlayersMap(message);
  else if (message.type === 'water-brush' && state?.editing && api) {
    const target = state.graph.nodes.find(
      (node) => String(node.id) === String(message.nodeId) && node.category === 'water',
    );
    if (!target) return;
    waterTarget = null;
    api.updateScene({
      appState: {
        selectedElementIds: {},
        currentItemStrokeColor: '#1971c2',
        currentItemBackgroundColor: 'transparent',
        currentItemStrokeWidth: [2, 4, 8].includes(message.width) ? message.width : 4,
        currentItemRoughness: 0,
      },
    });
    api.setActiveTool({ type: 'freedraw' });
    waterTarget = target.id;
    brushStartIds = new Set(api.getSceneElements().map((e) => e.id));
  } else if (message.type === 'select-tool' && state?.editing && api) {
    waterTarget = null;
    brushStartIds = null;
    api.setActiveTool({ type: 'selection' });
  } else if (message.type === 'pick-point') {
    picking = Boolean(message.value);
  } else if (message.type === 'fog-tool' && fogLayer) {
    fogLayer.setTool(message.tool || '');
    if (message.radius) fogLayer.setRadius(message.radius);
  } else if (message.type === 'fog-preview' && fogLayer) {
    fogPreview = Boolean(message.value);
    fogLayer.setPreview(fogPreview);
    syncHexes();
  } else if (message.type === 'clear') {
    disposed = true;
    pictures.destroy();
    render(null, document.getElementById('editor'));
    api = null;
    state = null;
  }
});
send('ready');

let pointerStart;
// Moving a pin on the party map (#482): its maker or the Warden drags it (the canvas is read only there).
let dragging = null;
const pinReach = (zoom) => Math.max(16 / zoom, pinDiameter(state.graph) / 2 + 4 / zoom);
const scenePoint = (clientX, clientY) => {
  const view = api.getAppState(),
    zoom = view.zoom.value;
  return { x: (clientX - view.offsetLeft) / zoom - view.scrollX, y: (clientY - view.offsetTop) / zoom - view.scrollY };
};
document.getElementById('editor').addEventListener(
  'pointerdown',
  (event) => {
    if (event.target.tagName !== 'CANVAS' || event.button !== 0 || !api || !state || state.editing || picking) return;
    const point = scenePoint(event.clientX, event.clientY);
    const pin = pinHit(state.pins, point.x, point.y, pinReach(api.getAppState().zoom.value));
    if (!pin?.movable) return;
    // Keep the canvas from panning while the pin moves.
    event.stopPropagation();
    event.preventDefault();
    dragging = {
      pin,
      start: { x: event.clientX, y: event.clientY },
      origin: { x: pin.x, y: pin.y },
      offset: { x: pin.x - point.x, y: pin.y - point.y },
      moved: false,
    };
  },
  true,
);
window.addEventListener('pointermove', (event) => {
  if (!dragging || !api) return;
  if (!dragging.moved && Math.hypot(event.clientX - dragging.start.x, event.clientY - dragging.start.y) < 5) return;
  dragging.moved = true;
  const point = scenePoint(event.clientX, event.clientY);
  dragging.pin.x = Math.round(point.x + dragging.offset.x);
  dragging.pin.y = Math.round(point.y + dragging.offset.y);
  if (!dragging.frame)
    dragging.frame = requestAnimationFrame(() => {
      if (dragging) dragging.frame = null;
      applyState(state);
    });
});
window.addEventListener('pointerup', () => {
  if (!dragging) return;
  const { pin, moved, origin } = dragging;
  dragging = null;
  // A click without a drag selects the pin (the pointerup handler below).
  if (moved && (pin.x !== origin.x || pin.y !== origin.y)) send('move-pin', { id: String(pin.id), x: pin.x, y: pin.y });
});
// Labels are measured when the scene is built. The handwritten font (#612) arrives later, so measure them again
// once it has loaded, or they are cut short.
document.fonts?.addEventListener('loadingdone', (event) => {
  if (!disposed && state && event.fontfaces.some((face) => /excalifont/i.test(face.family))) {
    graphKey = '';
    applyState(state);
  }
});
document.getElementById('editor').addEventListener('keyup', (event) => {
  if (event.key.startsWith('Arrow') && state?.editing && state.graph.kind === 'realm') {
    graphKey = '';
    applyState(state);
  }
});
document.getElementById('editor').addEventListener(
  'pointerdown',
  (event) => {
    if (event.target.tagName !== 'CANVAS' || event.button !== 0 || !api) return;
    const tool = api.getAppState().activeTool.type;
    if (state.editing && !['selection', 'hand'].includes(tool)) return;
    // Screen coordinates measure the drag: focusing the frame can scroll the page between down and up.
    pointerStart = { x: event.clientX, y: event.clientY, screenX: event.screenX, screenY: event.screenY };
  },
  true,
);
document.getElementById('editor').addEventListener(
  'pointerup',
  (event) => {
    if (waterTarget !== null && api?.getAppState().activeTool.type === 'freedraw') {
      const target = waterTarget,
        previousIds = brushStartIds;
      setTimeout(() => {
        if (disposed || !api) return;
        const stroke = api.getSceneElements().find((e) => e.type === 'freedraw' && !previousIds.has(e.id));
        const node = state.graph.nodes.find((n) => n.id === target);
        if (!stroke || !node || stroke.points.length < 2) return;
        // The stroke belongs to this water article, so it follows the same
        // visibility rules as its former marker rather than the free drawing.
        node.geometry = shapeGeometry(stroke);
        node.x = stroke.x + stroke.width / 2;
        node.y = stroke.y + stroke.height / 2;
        const drawing = savedDrawing(
          api.getSceneElements().filter((e) => e.id !== stroke.id),
          api.getFiles(),
        );
        state.graph.drawing = drawing;
        waterTarget = null;
        brushStartIds = null;
        inputDrawingKey = '';
        graphKey = '';
        send('change', { drawing, moves: [{ id: String(node.id), x: node.x, y: node.y, geometry: node.geometry }] });
        api.setActiveTool({ type: 'selection' });
        applyState(state);
      }, 0);
    }
    const start = pointerStart;
    pointerStart = null;
    const moved = start ? Math.hypot(event.screenX - start.screenX, event.screenY - start.screenY) : 0;
    // Rebuild terrain around the final landmark position after a drag, without
    // replacing the scene while the pointer is still down.
    if (start && state?.editing && state.graph.kind === 'realm' && moved > 6) {
      setTimeout(() => {
        if (!disposed) {
          graphKey = '';
          applyState(state);
        }
      }, 0);
    }
    if (!start || !api || moved > 6) return;
    const view = api.getAppState(),
      zoom = view.zoom.value;
    const sceneX = (start.x - view.offsetLeft) / zoom - view.scrollX,
      sceneY = (start.y - view.offsetTop) / zoom - view.scrollY;
    if (picking) {
      picking = false;
      send('picked', { x: sceneX, y: sceneY });
      return;
    }
    const pin = pinHit(state.pins, sceneX, sceneY, pinReach(zoom));
    if (pin) {
      send('select-pin', { id: String(pin.id) });
      return;
    }
    const hit = graphHit(state.graph, sceneX, sceneY, 10 / zoom);
    if (hit) {
      send('select', hit);
      return;
    }
    // A hex map (#520): a click on the map chooses the hex there, and says whether the party's fog hides it.
    if (isHexMap() && (!state.editing || ['selection', 'hand'].includes(api.getAppState().activeTool.type))) {
      const key = keyAt(state.graph.hex_grid, sceneX, sceneY);
      send('select-hex', { key, covered: Boolean(key) && fogCovers(state.fog, state.graph.hex_grid, sceneX, sceneY) });
    }
  },
  true,
);
// The hex under the pointer, outlined (#520).
document.getElementById('editor').addEventListener('pointermove', (event) => {
  if (!hexLayer || !api || !isHexMap() || event.buttons || event.target.tagName !== 'CANVAS') return;
  const point = scenePoint(event.clientX, event.clientY);
  hexLayer.setHover(keyAt(state.graph.hex_grid, point.x, point.y));
});
document.getElementById('editor').addEventListener('pointerleave', () => hexLayer?.setHover(''));

// A pin's title on hover (#494): pins are drawn without it. Touch screens tap the pin to open it instead.
const tooltip = document.createElement('div');
tooltip.className = 'pin-tooltip';
tooltip.setAttribute('role', 'tooltip');
tooltip.hidden = true;
document.body.append(tooltip);
const hideTooltip = () => {
  tooltip.hidden = true;
};
document.getElementById('editor').addEventListener('pointermove', (event) => {
  if (event.pointerType === 'touch' || event.buttons || dragging || !api || !state || event.target.tagName !== 'CANVAS')
    return hideTooltip();
  const zoom = api.getAppState().zoom.value,
    point = scenePoint(event.clientX, event.clientY);
  const title = pinTooltip(state.graph, state.pins, point.x, point.y, 4 / zoom);
  if (!title) return hideTooltip();
  tooltip.textContent = title;
  tooltip.classList.toggle('is-dark', Boolean(state.dark));
  tooltip.hidden = false;
  // Beside the pointer, kept inside the frame.
  const x = Math.min(event.clientX + 14, innerWidth - tooltip.offsetWidth - 4),
    y =
      event.clientY + 18 + tooltip.offsetHeight > innerHeight
        ? event.clientY - tooltip.offsetHeight - 10
        : event.clientY + 18;
  tooltip.style.left = `${Math.max(4, x)}px`;
  tooltip.style.top = `${Math.max(4, y)}px`;
});
document.getElementById('editor').addEventListener('pointerleave', hideTooltip);
document.getElementById('editor').addEventListener('pointerdown', hideTooltip);
document.getElementById('editor').addEventListener('wheel', hideTooltip, { passive: true });

// An image map being read (#533): the wheel scrolls the page around it (wheelScrollsPage).
document.getElementById('editor').addEventListener(
  'wheel',
  (event) => {
    const image = api && state && isImageMap() && mapImage();
    if (!image) return;
    const view = api.getAppState();
    const fit = imageViewport(imageBounds(image), view.width, view.height).zoom.value;
    if (
      !wheelScrollsPage({
        editing: state.editing,
        imageMap: true,
        zoom: view.zoom.value,
        fitZoom: fit,
        ctrlKey: event.ctrlKey,
        metaKey: event.metaKey,
      })
    )
      return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const lines = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? window.innerHeight : 1;
    send('scroll', { x: event.deltaX * lines, y: event.deltaY * lines });
  },
  { capture: true, passive: false },
);
