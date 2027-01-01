import { createElement as h } from 'react';
import { createRoot } from 'react-dom/client';
import { Excalidraw, restoreElements, convertToExcalidrawElements, CaptureUpdateAction } from 'excalidraw';
import { drawingFromScene, drawingImagesReady, drawingForSave } from './scene.js';
import { ask } from './board_ask.js';
import { createActorUpdates } from './actor_updates.js';
import { mergeDrawings, sameDrawing } from './shared_map_merge.js';
import { loadLibraries, MAP_LIBRARIES } from './libraries.js';
import { createFogLayer, applyFogOperation, placeUnder } from './whiteboard_fog.js';
import { createDungeonLayer } from './whiteboard_dungeon_layer.js';
import { FLOOR_COLORS } from './whiteboard_dungeon.js';
import { setupMapImport } from './whiteboard_import.js';
import { setupPartyTokens } from './party_tokens.js';
import { setupBoardNotes } from './board_notes.js';
import { createLaserSync } from './whiteboard_laser.js';
import { stateFromUpdate } from './whiteboard_updates.js';
import { setupBoardControls } from './board_controls.js';
import { createTokenStats } from './token_stats.js';
import { createBoardRolls } from './board_rolls.js';
import { createRollOsd } from './board_roll_osd.js';
import dice3d from '../dice3d.js';
import { createTokenPortraits } from './token_portraits.js';
import { createImageCompressor } from './whiteboard_images.js';
import { createPictures } from './pictures.js';
import { setupCharacterSheet } from './character_sheet.js';
import { editorLocale } from './locale.js';
import { hideablePanel } from './board_panels.js';
import { bindCanvasToggles } from './canvas_ui.js';

const config = JSON.parse(document.getElementById('shared-map-config').textContent);
// The whiteboard keeps its own 3D dice choice (#436); set before the roller and dice modal read it.
dice3d.setScope('whiteboard');
const editor = document.getElementById('editor'),
  root = createRoot(editor);
const status = document.getElementById('map-status');
const tell = (key) => {
  status.textContent = config.messages[key];
};
// Excalidraw mutates existing elements in place while dragging/resizing.
// Keep acknowledgements and queued saves detached from those live objects.
const snapshot = (elements, files, appState) =>
  structuredClone({
    ...drawingFromScene(portraits.elements(elements), pictures.saved(files)),
    appState: { viewBackgroundColor: appState.viewBackgroundColor || '#ffffff' },
  });
let api,
  props,
  version = -1,
  generation = 1,
  initialized = false,
  applying = false,
  stopped = false;
let pending = null,
  saving = false,
  loading = false,
  importing = false,
  refreshAgain = false,
  timer,
  poll;
let lastDrawing = null,
  baseDrawing = null,
  saveBlocked = false,
  saveFailed = false,
  readFailed = false;
let fog = { enabled: false, base: 'covered', strokes: [], applied: [] },
  fogVersion = 0;
let fogQueue = [],
  fogSaving = false,
  fogBlocked = false,
  fogTimer,
  fogFailed = false;
let playerPreview = false,
  theme = 'light',
  connected = false,
  lastTool;
let socketUpdates = [];
let waitingForImages = false,
  refusedBecause = '',
  csrfRenewals = 0;
// What was chosen in Appearance or, until then, what the device uses (as in board_theme.js).
const themeFor = (chosen) =>
  (chosen === null ? window.matchMedia('(prefers-color-scheme: dark)').matches : chosen === 'true') ? 'dark' : 'light';
try {
  theme = themeFor(localStorage.getItem('darkMode'));
} catch (_) {
  /* storage blocked */
}
document.body.classList.toggle('dark-mode', theme === 'dark');
const layer = createFogLayer({ editor, getApi: () => api, warden: config.warden, onOperation: queueFog });
// The Dungeon brush (#439) draws ordinary shapes, so saving and sync need nothing new. Players use it too while the
// Warden lets them draw the dungeon (#547).
let playersDungeon = Boolean(config.playersDungeon);
const canDrawDungeon = () => config.warden || playersDungeon;
const toolbar = document.querySelector('.board-toolbar.board-island');
const dungeon = createDungeonLayer({
  editor,
  getApi: () => api,
  canEdit: () => canDrawDungeon() && config.editing && initialized && !stopped && !importing && !playerPreview,
  toElements: (shapes) => restoreElements(convertToExcalidrawElements(shapes, { regenerateIds: false }), null),
  captureUpdate: CaptureUpdateAction.IMMEDIATELY,
  onTooBig: () => api?.setToast({ message: config.messages.dungeonTooBig }),
  onChange: () => dungeonControls(),
});
// Fog and dungeon tools share the pointer; only one is active at a time.
function stopBrushes() {
  layer.setTool('');
  dungeon.setTool('');
  document
    .querySelectorAll('[data-fog-tool], [data-dungeon-tool]')
    .forEach((button) => button.setAttribute('aria-pressed', 'false'));
}
const brushActive = () =>
  Boolean(document.querySelector('[data-fog-tool][aria-pressed="true"], [data-dungeon-tool][aria-pressed="true"]'));
// Picking a tool on Excalidraw's own toolbar puts the brush down (#460): the
// brush's overlay would otherwise keep taking every click on the board.
editor.addEventListener(
  'pointerdown',
  (event) => {
    if (
      brushActive() &&
      event.target.closest?.(
        '.App-toolbar-container .ToolIcon, .App-toolbar-content .ToolIcon, .App-toolbar__extra-tools-dropdown',
      )
    )
      stopBrushes();
  },
  true,
);
function dungeonControls() {
  if (!toolbar) return;
  const usable = canDrawDungeon() && config.editing && !playerPreview && !importing && !stopped;
  if (!config.warden) {
    toolbar.hidden = !playersDungeon;
    document.body.classList.toggle('has-board-tools', playersDungeon);
  }
  document.getElementById('dungeon-players')?.setAttribute('aria-pressed', String(playersDungeon));
  const clear = document.getElementById('dungeon-clear');
  if (clear) clear.disabled = !dungeon.hasDungeon() || !usable;
  document.querySelectorAll('[data-dungeon-tool], [data-floor-color]').forEach((button) => {
    button.disabled = !usable;
  });
  if (!usable && dungeon.tool()) stopBrushes();
}
const library = loadLibraries([...MAP_LIBRARIES, 'clocks'], new URL(config.libraryUrl, location.href));
// Match the app's existing Socket.IO transport. HTTP polling below is the fallback.
// Inside a Discord Activity there is no cookie session; the socket signs in with the board's token (#423).
const socket = io({
  transports: ['websocket'],
  reconnectionDelay: 1000,
  reconnectionDelayMax: 10000,
  ...(config.activityToken ? { auth: { activity: config.activityToken } } : {}),
});
const actorUpdates = createActorUpdates({ config, socket, denied });
// Inside a Discord Activity, players get a compact sheet beside the board (#423).
const characterSheet = setupCharacterSheet({ config, socket });

const laser = createLaserSync({
  socket,
  getApi: () => api,
  getGeneration: () => generation,
  config,
  canSend: () => initialized && !stopped && !importing,
});
editor.addEventListener('pointerleave', () => laser.stop());
window.addEventListener('blur', () => laser.stop());

const inserting = {
  editor,
  config,
  getApi: () => api,
  getGeneration: () => generation,
  canInsert: () => config.editing && initialized && !stopped && !importing && !playerPreview,
  beforeInsert: stopBrushes,
};
const tokens = setupPartyTokens(inserting);
// The Warden's articles, dragged from their panel onto the board (#664).
if (config.articlesUrl) setupBoardNotes(inserting);

const boardControls = setupBoardControls({
  config,
  getApi: () => api,
  socket,
  canEdit: () => config.editing && initialized && !stopped && !importing && !playerPreview,
});
const rollOsd = createRollOsd({
  container: document.getElementById('board-roll-osd'),
  format: (name, result) => config.messages.rolled.replace('{name}', name).replace('{result}', result),
});
const boardRolls = createBoardRolls({
  config,
  getApi: () => api,
  updates: actorUpdates,
  canRoll: () => initialized && !stopped && !importing && !playerPreview,
  isPlayerPreview: () => playerPreview,
  osd: rollOsd,
  onActive: (id) => tokenStats.setActive(id),
});
const tokenStats = createTokenStats({
  editor,
  config,
  getApi: () => api,
  updates: actorUpdates,
  confirmReveal: boardControls.confirmReveal,
  canReveal: () => config.warden && initialized && !stopped && !importing && !playerPreview,
  isPlayerPreview: () => playerPreview,
});

const portraits = createTokenPortraits({
  getApi: () => api,
  updates: actorUpdates,
  onProjection: (update) => {
    applying = true;
    try {
      update();
    } finally {
      applying = false;
    }
  },
});
const pictures = createPictures({ getApi: () => api });
// Large images are compressed before they are saved (#386); the save waits like it does for a paste.
const images = createImageCompressor({
  getApi: () => api,
  captureUpdate: CaptureUpdateAction.NEVER,
  onSettled: () => {
    if (api) onChange(api.getSceneElementsIncludingDeleted(), api.getAppState(), api.getFiles());
  },
});

function showStatus() {
  if (stopped) {
    tell('denied');
    return;
  }
  tell(
    saveBlocked
      ? 'invalid'
      : saveFailed
        ? 'failed'
        : readFailed
          ? 'offline'
          : pending || saving || importing || waitingForImages
            ? 'saving'
            : 'saved',
  );
  // Say which limit was hit (#386): too many shapes, too many MB, or an unsupported image.
  // The full limits stay in the tooltip so the header keeps to one line.
  const because = saveBlocked && refusedBecause;
  if (because) status.textContent = config.messages.invalidBecause.replace('{reason}', refusedBecause);
  status.title = because ? config.messages.invalid : '';
  const fogStatus = document.getElementById('fog-status');
  if (fogStatus)
    fogStatus.textContent =
      config.messages[
        fogBlocked ? 'fogInvalid' : fogFailed ? 'fogFailed' : fogQueue.length || fogSaving ? 'saving' : ''
      ] || '';
  const discard = document.getElementById('discard-fog');
  if (discard) discard.hidden = !fogBlocked;
}

function renderEditor() {
  if (!props || stopped) return;
  root.render(
    h(Excalidraw, {
      ...props,
      langCode: editorLocale(document.documentElement.lang),
      // Tokens beside Library: a pawn, as Library has its book.
      renderTopRightUI: () =>
        h(
          'button',
          {
            type: 'button',
            className: 'party-tokens-button',
            disabled: !config.editing || playerPreview || importing,
            onClick: tokens.open,
          },
          h('i', { className: 'fa-solid fa-chess-pawn', 'aria-hidden': 'true' }),
          ' ',
          config.messages.tokens,
        ),
      viewModeEnabled: !config.editing || playerPreview || importing,
      // Reset the canvas and Open (which replaces the board with a file) are the Warden's (#437).
      UIOptions: {
        tools: { image: config.editing },
        canvasActions: {
          loadScene: config.editing && config.warden,
          clearCanvas: config.editing && config.warden,
          saveToActiveFile: false,
          toggleTheme: true,
          export: (!config.warden && fog.enabled) || playerPreview ? false : { saveFileToDisk: true },
          saveAsImage: !((!config.warden && fog.enabled) || playerPreview),
        },
      },
    }),
  );
}

function setTheme(value, persist = true) {
  if (!['light', 'dark'].includes(value) || value === theme) return;
  theme = value;
  document.body.classList.toggle('dark-mode', theme === 'dark');
  if (persist) {
    try {
      localStorage.setItem('darkMode', String(theme === 'dark'));
    } catch (_) {
      /* storage blocked */
    }
  }
  if (api && api.getAppState().theme !== value)
    api.updateScene({ appState: { theme: value }, captureUpdate: CaptureUpdateAction.NEVER });
}

function revoke() {
  stopped = true;
  pending = null;
  fogQueue = [];
  clearTimeout(timer);
  clearTimeout(fogTimer);
  clearInterval(poll);
  actorUpdates.destroy();
  boardControls.destroy();
  boardRolls.destroy();
  characterSheet.destroy();
  tokenStats.destroy();
  portraits.destroy();
  images.destroy();
  pictures.destroy();
  tokens.close();
  laser.destroy();
  layer.destroy();
  dungeon.destroy();
  root.unmount();
  api = null;
  tell('denied');
}
function denied(response) {
  if (response.redirected || [401, 403, 404].includes(response.status)) {
    revoke();
    return true;
  }
  return false;
}
function post(url, body, timeout = 15000) {
  return fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, csrf_token: config.csrfToken }),
    signal: AbortSignal.timeout(timeout),
  });
}
// What a refused save or fog change means: {reason: 'csrf' | 'invalid' | 'protected', message}.
async function refusal(response) {
  try {
    const data = await response.json();
    return { reason: String(data?.reason || ''), message: String(data?.message || '') };
  } catch (_) {
    return { reason: '', message: '' };
  }
}
// The server refused a player's change to locked objects, or wiping the board (#437): put the
// board back as the server has it instead of leaving this tab stuck on a change that never saves.
function putBack() {
  pending = null;
  saveBlocked = false;
  refusedBecause = '';
  if (api && baseDrawing) applyDrawing(baseDrawing);
  api?.setToast({ message: config.messages.protected });
}
function scheduleSave(delay = 400) {
  if (stopped || saveBlocked || waitingForImages) return;
  clearTimeout(timer);
  timer = setTimeout(() => {
    timer = null;
    save();
  }, delay);
}
async function save() {
  if (!pending || saving || loading || importing || stopped || saveBlocked || waitingForImages) return;
  const drawing = pending,
    sentGeneration = generation;
  pending = null;
  saving = true;
  showStatus();
  try {
    const response = await post(
      config.sceneUrl,
      { ...drawingForSave(drawing, baseDrawing), version, generation: sentGeneration },
      60000,
    );
    if (denied(response)) return;
    if (response.status === 409) {
      pending ||= drawing;
      refreshAgain = true;
      return;
    }
    if ([400, 413].includes(response.status)) {
      const { reason, message } = response.status === 400 ? await refusal(response) : { reason: '', message: '' };
      if (reason === 'csrf') {
        // The page's token expired: the next refresh brings a new one, then this saves again.
        // A token that keeps failing falls back to the slower retry of a failed save.
        pending ||= drawing;
        refreshAgain = true;
        saveFailed = ++csrfRenewals > 2;
        return;
      }
      // Edits made meanwhile still contain the refused change, so they go back too.
      if (reason === 'protected') {
        putBack();
        refreshAgain = true;
        return;
      }
      pending ||= drawing;
      saveBlocked = true;
      refusedBecause = message;
      return;
    }
    if (!response.ok) throw new Error();
    const answer = await response.json();
    version = answer.version;
    baseDrawing = drawing;
    if (answer.files) {
      // The pictures it was sent: from here on, the drawings of this page say where they are too.
      pictures.sent(answer.files);
      const placed = (value) => value && { ...value, ...drawingFromScene(value.elements, pictures.saved(value.files)) };
      [baseDrawing, lastDrawing, pending] = [baseDrawing, lastDrawing, pending].map(placed);
    }
    saveFailed = false;
    csrfRenewals = 0;
    actorUpdates.placed(drawing.elements);
  } catch (_) {
    pending ||= drawing;
    saveFailed = true;
    scheduleSave(2500);
  } finally {
    saving = false;
    drainUpdates();
    showStatus();
    if (refreshAgain) {
      refreshAgain = false;
      refresh();
    } else if (pending) scheduleSave(saveFailed ? 2500 : 400);
  }
}

function onChange(elements, appState, files) {
  layer.redraw();
  dungeon.redraw();
  dungeonControls();
  tokenStats.redraw();
  portraits.redraw();
  boardRolls.redraw();
  boardControls.selection(appState);
  if (stopped || appState.isLoading) return;
  setTheme(appState.theme);
  if (appState.activeTool?.type !== 'laser') laser.stop();
  // A tool picked by keyboard shortcut also puts the brush down (#460).
  const activeTool = appState.activeTool?.type;
  if (activeTool !== lastTool && lastTool !== undefined && brushActive()) stopBrushes();
  lastTool = activeTool;
  if (!api || applying) return;
  const drawing = snapshot(elements, files, appState);
  const imagesWerePending = waitingForImages;
  waitingForImages =
    !drawingImagesReady(drawing) ||
    (initialized && config.editing && !playerPreview && !importing && images.busy(drawing, baseDrawing));
  if (waitingForImages) {
    showStatus();
    return;
  }
  if (!initialized) {
    initialized = true;
    lastDrawing = baseDrawing = drawing;
    setTimeout(() => {
      if (stopped) return;
      api?.scrollToContent(undefined, { fitToContent: true });
      drainUpdates();
      if (refreshAgain && !saving && !loading) {
        refreshAgain = false;
        refresh();
      }
    }, 0);
    return;
  }
  if (!config.editing || playerPreview || importing) return;
  if (sameDrawing(drawing, lastDrawing)) {
    if (imagesWerePending) {
      showStatus();
      if (pending) scheduleSave();
      drainUpdates();
      if (refreshAgain && !saving && !loading) {
        refreshAgain = false;
        refresh();
      }
    }
    return;
  }
  lastDrawing = drawing;
  pending = drawing;
  saveBlocked = false;
  showStatus();
  scheduleSave();
}

function mount(data) {
  version = data.version;
  generation = data.generation || 1;
  props = {
    excalidrawAPI: (instance) => {
      api = instance;
      pictures.show(data.drawing.files);
      layer.redraw();
      tokenStats.redraw();
    },
    initialData: {
      elements: restoreElements(data.drawing.elements, null),
      libraryItems: library.then((result) => result.items),
      appState: { ...data.drawing.appState, theme, gridModeEnabled: true },
    },
    // Ctrl+Z and the other shortcuts also work after a click on the page's own bar (#578).
    handleKeyboardGlobally: true,
    isCollaborating: true,
    onChange,
    onPointerUpdate: laser.pointerUpdate,
    validateEmbeddable: () => false,
  };
  renderEditor();
  library.then((result) => {
    if (!stopped && result.failed) api?.setToast({ message: config.messages.libraryFailed });
  });
}
// Another player's change keeps this tab's undo (#578): it arrives with CaptureUpdateAction.NEVER, so
// Excalidraw leaves it out of the history and Ctrl+Z undoes only this tab's own changes. A board
// replaced, or a refused change put back, starts the history over.
function applyDrawing(drawing, { keepHistory = false } = {}) {
  applying = true;
  try {
    const elements = restoreElements(structuredClone(drawing.elements), null);
    lastDrawing = snapshot(elements, drawing.files, drawing.appState || {});
    pictures.show(drawing.files);
    api.updateScene({ elements, appState: drawing.appState, captureUpdate: CaptureUpdateAction.NEVER });
    if (!keepHistory) api.history.clear();
  } finally {
    applying = false;
    layer.redraw();
  }
}
function preserveDraft() {
  if (!pending && !fogQueue.length) return;
  const drawing = pending || lastDrawing;
  const data = {
    type: 'excalidraw',
    version: 2,
    source: location.origin,
    ...drawing,
    files: { ...drawing.files, ...drawingFromScene(drawing.elements, api.getFiles()).files },
    whiteboardFog: fogQueue.reduce(applyFogOperation, fog),
  };
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' }));
  link.download = `whiteboard-draft-${generation}.excalidraw`;
  link.textContent = config.messages.draft;
  document.getElementById('board-notices').append(link);
}
function displayFog() {
  const effective = fogQueue.reduce(applyFogOperation, fog);
  layer.setState(effective);
  const plain = document.getElementById('fog-plain');
  if (plain) plain.hidden = !effective.image;
  document.getElementById('fog-enabled')?.setAttribute('aria-pressed', String(fog.enabled));
  document.querySelectorAll('[data-fog-tool]').forEach((button) => {
    button.disabled = !fog.enabled || playerPreview;
  });
  renderEditor();
  showStatus();
}
function acceptState(data) {
  const nextGeneration = data.generation || 1;
  if (nextGeneration < generation) return;
  if (version >= 0 && nextGeneration !== generation) {
    tokens.close();
    laser.clear();
    preserveDraft();
    pending = null;
    fogQueue = [];
    saveBlocked = fogBlocked = saveFailed = fogFailed = false;
    clearTimeout(timer);
    timer = null;
    clearTimeout(fogTimer);
    fogTimer = null;
    stopBrushes();
    generation = nextGeneration;
    version = data.version;
    fogVersion = -1;
    applyDrawing(data.drawing);
    baseDrawing = lastDrawing;
    api?.setToast({ message: config.messages.replaced });
  } else if (version < 0) mount(data);
  else if (data.version > version && api && initialized) {
    const remote = snapshot(
      restoreElements(data.drawing.elements, null),
      data.drawing.files,
      data.drawing.appState || {},
    );
    const drawing = pending ? mergeDrawings(baseDrawing, pending, remote) : remote;
    baseDrawing = remote;
    version = data.version;
    if (pending) pending = drawing;
    applyDrawing(drawing, { keepHistory: true });
  }
  if (data.fog && data.fog_version >= fogVersion) {
    fog = data.fog;
    fogVersion = data.fog_version;
    fogQueue = fogQueue.filter((operation) => !fog.applied.includes(operation.id));
    displayFog();
  }
  actorUpdates.placed(data.drawing.elements);
}
async function refresh() {
  if (stopped || document.hidden) return;
  if (saving || loading || importing || waitingForImages) {
    refreshAgain = true;
    return;
  }
  loading = true;
  try {
    const query = version < 0 ? '' : `?version=${version}&generation=${generation}&fog_version=${fogVersion}`;
    const response = await fetch(config.sceneUrl + query, { cache: 'no-store', signal: AbortSignal.timeout(60000) });
    if (denied(response)) return;
    if (!response.ok) throw new Error();
    // Every read renews the CSRF token; the one in the page expires after an hour (#386, #399, #400).
    const token = response.headers.get('X-CSRF-Token');
    if (token) config.csrfToken = token;
    if (response.status === 204) {
      readFailed = false;
      return;
    }
    const data = await response.json();
    if (version < 0) await pictures.soon(data.drawing.files);
    if (!stopped) {
      acceptState(data);
      readFailed = false;
    }
  } catch (_) {
    readFailed = true;
    if (version < 0 && !stopped) tell('loadFailed');
  } finally {
    loading = false;
    drainUpdates();
    if (version >= 0) showStatus();
    if (refreshAgain) {
      refreshAgain = false;
      refresh();
    } else {
      if (pending) scheduleSave(readFailed || saveFailed ? 2500 : 180);
      scheduleFog();
    }
  }
}
function scheduleFog(delay = 180) {
  if (!fogTimer && fogQueue.length && !stopped && !fogBlocked)
    fogTimer = setTimeout(() => {
      fogTimer = null;
      saveFog();
    }, delay);
}
function queueFog(operation) {
  if (!config.warden || stopped || playerPreview || importing || version < 0) return;
  fogQueue.push({ ...operation, id: operation.id || crypto.randomUUID() });
  displayFog();
  scheduleFog();
}
async function saveFog() {
  if (!fogQueue.length || fogSaving || loading || importing || fogBlocked || stopped) return;
  fogSaving = true;
  const operation = fogQueue[0],
    sentGeneration = generation;
  try {
    const response = await post(config.fogUrl, { operation, generation: sentGeneration, fog_version: fogVersion });
    if (denied(response)) return;
    if (response.status === 409) {
      await refresh();
      return;
    }
    if (response.status === 400 && (await refusal(response)).reason === 'csrf') {
      // Renew the expired token, then send the stroke again.
      await refresh();
      scheduleFog(1000);
      return;
    }
    if ([400, 413].includes(response.status)) {
      fogBlocked = true;
      return;
    }
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (generation !== sentGeneration) return;
    fogQueue = fogQueue.filter((item) => item.id !== operation.id);
    if (data.fog_version >= fogVersion) {
      fog = data.fog;
      fogVersion = data.fog_version;
    }
    fogFailed = false;
    displayFog();
  } catch (_) {
    fogFailed = true;
    scheduleFog(2500);
  } finally {
    fogSaving = false;
    showStatus();
    scheduleFog();
  }
}

function drainUpdates() {
  if (saving || loading || importing || waitingForImages || !api || !initialized || stopped) return;
  const queued = socketUpdates;
  socketUpdates = [];
  for (const event of queued) {
    const state = stateFromUpdate(event, { drawing: baseDrawing, version, generation, fog, fog_version: fogVersion });
    if (!state) {
      refreshAgain = true;
      break;
    }
    acceptState(state);
  }
  if (pending) scheduleSave();
}
function receiveUpdate(data) {
  if (data.party_id !== config.partyId || stopped) return;
  if (!(data.version > version || data.generation > generation || data.fog_version > fogVersion)) return;
  if (!data.update) {
    refresh();
    return;
  } // Rolling upgrade from an older server.
  if (socketUpdates.length >= 100) {
    socketUpdates = [];
    refreshAgain = true;
  } else socketUpdates.push(data);
  drainUpdates();
  if (refreshAgain && !saving && !loading && !importing) {
    refreshAgain = false;
    refresh();
  }
}
function polling() {
  clearInterval(poll);
  poll = setInterval(
    () => {
      if (!document.hidden) refresh();
    },
    connected ? 60000 : 15000,
  );
}
socket.on('connect', () => {
  connected = true;
  polling();
  refresh();
});
socket.on('disconnect', () => {
  connected = false;
  polling();
  refresh();
});
socket.on('shared_map_changed', receiveUpdate);
socket.on('dice_rolled', (message) => {
  if (!stopped) rollOsd.received(message);
});
socket.on('party_members_changed', (data) => {
  if (data.party_id === config.partyId && data.members !== false) refresh(); // Who may see the board, and its tokens.
});
// The Warden lets players draw the dungeon, or stops them (#547).
socket.on('board_dungeon_drawing', (data) => {
  if (stopped || data?.party_id !== config.partyId) return;
  playersDungeon = Boolean(data.allowed);
  dungeonControls();
});
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});
window.addEventListener('online', () => {
  refresh();
  if (pending) scheduleSave();
  scheduleFog();
});
window.addEventListener('storage', (event) => {
  if (event.key === 'darkMode') setTheme(themeFor(event.newValue), false);
});
window.addEventListener('beforeunload', (event) => {
  if (pending || saving || waitingForImages || fogQueue.length || fogSaving || importing) {
    event.preventDefault();
    event.returnValue = '';
  }
});
document
  .getElementById('fit-map')
  .addEventListener('click', () => api?.scrollToContent(undefined, { fitToContent: true }));
document.getElementById('board-theme').addEventListener('click', () => setTheme(theme === 'dark' ? 'light' : 'dark'));
// Clean view (Discord feedback): Excalidraw's drawing tools and its zoom and undo, from the top bar, for everyone.
bindCanvasToggles({
  buttons: document.querySelectorAll('[data-canvas-ui]'),
  key: 'kw-board-ui',
  target: document.body,
});
// The dungeon tools, the Warden's and (while allowed) the players' (#547).
if (toolbar) {
  document.querySelectorAll('[data-dungeon-tool]').forEach((button) =>
    button.addEventListener('click', () => {
      const active = button.getAttribute('aria-pressed') !== 'true';
      stopBrushes();
      button.setAttribute('aria-pressed', String(active));
      dungeon.setTool(active ? button.dataset.dungeonTool : '');
    }),
  );
  // The island's "more" menus close after a choice or a click elsewhere.
  document.querySelectorAll('.tool-more').forEach((menu) =>
    menu.addEventListener('click', (event) => {
      if (event.target.closest('.tool-menu button')) menu.open = false;
    }),
  );
  document.addEventListener('pointerdown', (event) =>
    document.querySelectorAll('.tool-more[open]').forEach((menu) => {
      if (!menu.contains(event.target)) menu.open = false;
    }),
  );
  // Floor colors (#453): choosing one paints with it. The choice is remembered on this device.
  const swatch = document.getElementById('dungeon-color-swatch');
  const chooseColor = (color, remember = true) => {
    dungeon.setColor(color);
    swatch.style.background = dungeon.color();
    document
      .querySelectorAll('[data-floor-color]')
      .forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.floorColor === dungeon.color())));
    if (remember) {
      try {
        localStorage.setItem('whiteboardFloorColor', dungeon.color());
      } catch (_) {
        /* Optional. */
      }
    }
  };
  document.getElementById('dungeon-colors').append(
    ...FLOOR_COLORS.map(({ name, color }) => {
      const button = document.createElement('button'),
        chip = document.createElement('span');
      button.type = 'button';
      button.className = 'floor-color';
      button.dataset.floorColor = color;
      chip.className = 'floor-swatch';
      chip.style.background = color;
      chip.setAttribute('aria-hidden', 'true');
      button.append(chip, config.messages.floorColors[name]);
      button.addEventListener('click', () => {
        chooseColor(color);
        if (dungeon.tool() !== 'floor') document.querySelector('[data-dungeon-tool="floor"]')?.click();
      });
      return button;
    }),
  );
  let savedColor = null;
  try {
    savedColor = localStorage.getItem('whiteboardFloorColor');
  } catch (_) {
    /* Optional. */
  }
  chooseColor(FLOOR_COLORS.some(({ color }) => color === savedColor) ? savedColor : FLOOR_COLORS[0].color, false);
}
if (config.warden) {
  document.getElementById('dungeon-players').addEventListener('click', async () => {
    const allowed = !playersDungeon;
    try {
      const response = await post(config.dungeonDrawingUrl, { allowed });
      if (!response.ok) throw new Error(String(response.status));
      playersDungeon = allowed;
      dungeonControls();
    } catch (_) {
      api?.setToast({ message: config.messages.dungeonDrawingFailed });
    }
  });
  document.getElementById('fog-enabled').addEventListener('click', async () => {
    if (!(await ask(config.messages.confirmFog))) return;
    const effective = fogQueue.reduce(applyFogOperation, fog);
    queueFog({ type: effective.enabled ? 'disable' : 'hide_all' });
  });
  document.querySelectorAll('[data-fog-tool]').forEach((button) =>
    button.addEventListener('click', () => {
      const active = button.getAttribute('aria-pressed') !== 'true';
      stopBrushes();
      button.setAttribute('aria-pressed', String(active));
      layer.setTool(active ? button.dataset.fogTool : '');
    }),
  );
  // Hide the Warden tools (Discord feedback): × on the bar, Warden tools in the top bar shows it again. A brush in
  // use is put down, since its button is hidden.
  hideablePanel({
    panel: document.querySelector('.board-toolbar.board-island'),
    hide: document.querySelector('#board-tools-hide'),
    toggle: document.querySelector('#board-tools-toggle'),
    key: 'board-tools-hidden',
    onHide: stopBrushes,
  });
  document.getElementById('dungeon-clear').addEventListener('click', async () => {
    if (await ask(config.messages.confirmClearDungeon)) dungeon.clear();
  });
  document
    .getElementById('fog-radius')
    .addEventListener('input', (event) => layer.setRadius(Number(event.target.value)));
  document.querySelectorAll('[data-fog-action]').forEach((button) =>
    button.addEventListener('click', async () => {
      if (button.dataset.fogAction === 'undo' || (await ask(config.messages.confirmFog)))
        queueFog({ type: button.dataset.fogAction });
    }),
  );
  // The players' map as the fog (#519): the Warden selects it, placed over their own map. It lines up with that map
  // and goes under it; the fog then shows it where it covers, and revealing shows the Warden's map.
  document.getElementById('fog-image').addEventListener('click', async (event) => {
    event.currentTarget.closest('details')?.removeAttribute('open');
    if (!api) return;
    const selected = Object.keys(api.getAppState().selectedElementIds || {}).filter(
      (id) => api.getAppState().selectedElementIds[id],
    );
    const elements = api.getSceneElementsIncludingDeleted();
    const chosen =
      selected.length === 1 &&
      elements.find((element) => element.id === selected[0] && element.type === 'image' && !element.isDeleted);
    if (!chosen) {
      api.setToast({ message: config.messages.fogImageSelect });
      return;
    }
    if (!placeUnder(elements, chosen.id)) {
      api.setToast({ message: config.messages.fogImageOver });
      return;
    }
    if (!(await ask(config.messages.confirmFog))) return;
    const next = placeUnder(api.getSceneElementsIncludingDeleted(), chosen.id); // As the board is now.
    if (!next) return;
    api.updateScene({
      elements: next,
      appState: { selectedElementIds: {} },
      captureUpdate: CaptureUpdateAction.IMMEDIATELY,
    });
    if (!fogQueue.reduce(applyFogOperation, fog).enabled) queueFog({ type: 'hide_all' });
    queueFog({ type: 'image', element: chosen.id });
  });
  document.getElementById('fog-plain').addEventListener('click', async (event) => {
    event.currentTarget.closest('details')?.removeAttribute('open');
    if (await ask(config.messages.confirmFog)) queueFog({ type: 'image', element: null });
  });
  document.getElementById('player-preview').addEventListener('click', (event) => {
    playerPreview = !playerPreview;
    event.currentTarget.setAttribute('aria-pressed', String(playerPreview));
    layer.setPreview(playerPreview);
    tokenStats.reset();
    boardRolls.redraw();
    displayFog();
    dungeonControls();
    dungeon.redraw();
  });
  document.getElementById('discard-fog').addEventListener('click', async () => {
    if (await ask(config.messages.discardFog)) {
      fogQueue = [];
      fogBlocked = fogFailed = false;
      displayFog();
      refresh();
    }
  });
  if (config.canLoadMaps)
    setupMapImport({
      config,
      tell,
      replace: async (source, cover) => {
        if (pending || saving || waitingForImages || loading || fogQueue.length || fogSaving || version < 0)
          throw new Error(config.messages.waitForSave);
        importing = true;
        renderEditor();
        showStatus();
        dungeonControls();
        try {
          const response = await post(config.importUrl, {
            source_id: source.source_id,
            digest: source.digest,
            generation,
            version,
            fog_version: fogVersion,
            cover,
          });
          if (denied(response)) throw new Error(config.messages.denied);
          if (response.status === 409) {
            refreshAgain = true;
            throw new Error(config.messages.importChanged);
          }
          if (!response.ok) throw new Error(config.messages.importFailed);
          acceptState(await response.json());
          api?.scrollToContent(undefined, { fitToContent: true });
        } finally {
          importing = false;
          drainUpdates();
          renderEditor();
          showStatus();
          dungeonControls();
          if (refreshAgain) {
            refreshAgain = false;
            refresh();
          }
        }
      },
    });
}
polling();
refresh();
