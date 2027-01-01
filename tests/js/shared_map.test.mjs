import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveObjectURL } from 'node:buffer';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { editorLocale } from '../../app/static/src/js/maps/locale.js';
import { hideablePanel } from '../../app/static/src/js/maps/board_panels.js';
import { bindCanvasToggles } from '../../app/static/src/js/maps/canvas_ui.js';
import { drawingFromScene, drawingImagesReady, drawingForSave } from '../../app/static/src/js/maps/scene.js';
import { createPictures } from '../../app/static/src/js/maps/pictures.js';

const source = readFileSync(new URL('../../app/static/src/js/maps/shared_map.js', import.meta.url), 'utf8').replace(
  /^import .*;\n/gm,
  '',
);
const librarySource = readFileSync(new URL('../../app/static/src/js/maps/libraries.js', import.meta.url), 'utf8')
  .replace(/^export /gm, '')
  .replace('import.meta.url', 'location.href');
const mergeSource = readFileSync(
  new URL('../../app/static/src/js/maps/shared_map_merge.js', import.meta.url),
  'utf8',
).replace(/^export /gm, '');
const updatesSource = readFileSync(
  new URL('../../app/static/src/js/maps/whiteboard_updates.js', import.meta.url),
  'utf8',
).replace(/^export /gm, '');
const imagesSource = readFileSync(
  new URL('../../app/static/src/js/maps/whiteboard_images.js', import.meta.url),
  'utf8',
).replace(/^export /gm, '');
const tick = () => new Promise((resolve) => setImmediate(resolve));
const empty = { elements: [], files: {} };
const response = (body, status = 200, headers = {}) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
  headers: new Headers(headers),
});

async function setup(editing = true, failedLibrary = null, language = 'en', warden = false) {
  const requests = [],
    libraryRequests = [],
    handlers = {},
    windowHandlers = {},
    intervals = [],
    drafts = [],
    pictures = new Map(),
    timers = new Map();
  let projection,
    nextTimer = 0,
    props,
    elements = [],
    files = {},
    appState = { viewBackgroundColor: '#ffffff', theme: 'light' };
  const config = {
    editing,
    warden,
    partyId: 1,
    sceneUrl: '/scene',
    libraryUrl: '/libraries/',
    messages: Object.fromEntries(
      ['saved', 'live', 'saving', 'conflict', 'denied', 'invalid', 'failed', 'offline', 'loadFailed', 'draft']
        .map((key) => [key, key])
        .concat([['invalidBecause', 'Unable to save: {reason}']]),
    ),
  };
  config.messages.floorColors = { stone: 'Stone' };
  const stored = new Map(),
    uiHandlers = {};
  // One Warden brush button; stopBrushes() releases it through querySelectorAll.
  const brush = {
    pressed: false,
    tools: [],
    button: {
      setAttribute(name, value) {
        if (name === 'aria-pressed') brush.pressed = value === 'true';
      },
    },
  };
  const status = { textContent: '' };
  const api = {
    setToast() {},
    scrollToContent() {},
    history: { clear() {} },
    addFiles(value) {
      for (const file of value) files[file.id] = file;
    },
    getSceneElements: () => elements,
    getFiles: () => files,
    getAppState: () => appState,
    updateScene(data) {
      if (data.elements) elements = data.elements;
      Object.assign(appState, data.appState);
      props.onChange(elements, appState, files);
    },
  };
  const context = vm.createContext({
    hideablePanel,
    bindCanvasToggles,
    document: {
      documentElement: { lang: language },
      body: { classList: { toggle() {} } },
      createElement: () => ({ dataset: {}, style: {}, append() {}, setAttribute() {}, addEventListener() {} }),
      getElementById: (id) =>
        id === 'shared-map-config'
          ? { textContent: JSON.stringify(config) }
          : id === 'map-status'
            ? status
            : {
                style: {},
                addEventListener(name, fn) {
                  uiHandlers[id + ':' + name] = fn;
                },
                setAttribute() {},
                append(value) {
                  drafts.push(value);
                },
              },
      addEventListener() {},
      querySelector: (selector) => (brush.pressed && selector.includes('[aria-pressed="true"]') ? brush.button : null),
      querySelectorAll: (selector) => (selector === '[data-fog-tool], [data-dungeon-tool]' ? [brush.button] : []),
    },
    window: {
      matchMedia: () => ({ matches: true }), // The device is dark.
      addEventListener(name, fn) {
        windowHandlers[name] = fn;
      },
    },
    localStorage: { getItem: (key) => stored.get(key) || 'false', setItem: (key, value) => stored.set(key, value) },
    createActorUpdates: () => ({ placed() {}, destroy() {} }),
    createFogLayer: () => ({ redraw() {}, destroy() {}, setState() {}, setTool() {} }),
    createDungeonLayer: () => {
      let color = '';
      return {
        redraw() {},
        destroy() {},
        setTool(value) {
          brush.tools.push(value);
        },
        tool: () => '',
        hasDungeon: () => false,
        setColor(value) {
          color = value;
        },
        color: () => color,
      };
    },
    FLOOR_COLORS: [{ name: 'stone', color: '#e6e6e6' }],
    convertToExcalidrawElements: (elements) => elements,
    applyFogOperation: (fog) => fog,
    setupMapImport() {},
    setupPartyTokens: () => ({ open() {}, close() {} }),
    setupBoardControls: () => ({ selection() {}, destroy() {} }),
    setupCharacterSheet: () => ({ destroy() {} }),
    createTokenPortraits: (options) => {
      projection = options.onProjection;
      return {
        elements: (elements) =>
          elements.map((element) =>
            element.fileId === 'live-image' ? { ...element, fileId: 'original-image' } : element,
          ),
        redraw() {},
        destroy() {},
      };
    },
    createPictures: (options) =>
      createPictures({ ...options, load: (address) => new Promise((resolve) => pictures.set(address, resolve)) }),
    createBoardRolls: () => ({ redraw() {}, destroy() {} }),
    createRollOsd: () => ({ received() {} }),
    dice3d: { setScope() {} },
    createTokenStats: () => ({ redraw() {}, reset() {}, destroy() {} }),
    Blob,
    structuredClone,
    editorLocale,
    createLaserSync: () => ({ pointerUpdate() {}, stop() {}, clear() {}, destroy() {} }),
    io: () => ({
      on: (name, handler) => {
        handlers[name] = handler;
      },
    }),
    setTimeout: (fn) => {
      timers.set(++nextTimer, fn);
      return nextTimer;
    },
    clearTimeout: (id) => timers.delete(id),
    setInterval(fn, delay) {
      intervals.push({ fn, delay });
      return intervals.length;
    },
    clearInterval() {},
    AbortSignal,
    URL,
    location: { href: 'https://example.test/map/' },
    Excalidraw: {},
    CaptureUpdateAction: { NEVER: 'never' },
    restoreElements: (elements) => elements,
    drawingFromScene,
    drawingImagesReady,
    drawingForSave,
    h: (_, value) => value,
    createRoot: () => ({
      unmount() {},
      render(value) {
        if (!value) return;
        const first = !props;
        props = value;
        if (!first) return;
        elements = value.initialData.elements;
        value.excalidrawAPI(api);
        value.onChange(elements, appState, files);
      },
    }),
    fetch: (url, options) => {
      if (url instanceof URL) url = url.pathname;
      if (url.startsWith('/libraries/')) {
        libraryRequests.push(url);
        const name = url.split('/').pop();
        const data = JSON.parse(
          readFileSync(new URL(`../../app/static/vendor/excalidraw-libraries/${name}`, import.meta.url), 'utf8'),
        );
        return Promise.resolve(response(data, name === failedLibrary ? 503 : 200));
      }
      return new Promise((resolve) => requests.push({ options, resolve }));
    },
  });
  vm.runInContext(
    librarySource + '\n' + mergeSource + '\n' + updatesSource + '\n' + imagesSource + '\n' + source,
    context,
  );
  requests.shift().resolve(response({ version: 0, drawing: empty }));
  await tick();
  return {
    requests,
    libraryRequests,
    handlers,
    windowHandlers,
    intervals,
    drafts,
    pictures,
    status,
    stored,
    uiHandlers,
    brush,
    get appState() {
      return appState;
    },
    get props() {
      return props;
    },
    pickTool(type) {
      appState = { ...appState, activeTool: { type } };
      props.onChange(elements, appState, files);
    },
    project() {
      projection(() => {
        files['live-image'] = { id: 'live-image', dataURL: 'fresh portrait' };
        elements[0] = { ...elements[0], fileId: 'live-image' };
        props.onChange(elements, appState, files);
      });
    },
    change(id) {
      elements = [{ id, type: 'rectangle' }];
      props.onChange(elements, appState, files);
    },
    image(fileId, available = false) {
      elements = [{ id: 'pasted', type: 'image', fileId }];
      if (available) files[fileId] = { id: fileId, mimeType: 'image/png', dataURL: 'data:image/png;base64,example' };
      props.onChange(elements, appState, files);
    },
    moveInPlace(x) {
      elements[0].x = x;
      elements[0].version = (elements[0].version || 1) + 1;
      props.onChange(elements, appState, files);
    },
    async timers() {
      const queued = [...timers.values()];
      timers.clear();
      queued.forEach((fn) => fn());
      await tick();
    },
    elements: () => elements,
    files: () => files,
  };
}

for (const [locale, code] of [
  ['ru', 'ru-RU'],
  ['uk', 'uk-UA'],
]) {
  test(`the shared board sends the accepted ${locale} locale to the editor`, async () => {
    // #given
    const state = await setup(true, null, locale);
    // #when
    const received = state.props.langCode;
    // #then
    assert.equal(received, code);
  });
}

test('remote changes never trigger writes on a view-only canvas', async () => {
  const state = await setup(false);
  assert.equal(state.props.viewModeEnabled, true);
  assert.equal(state.props.isCollaborating, true);
  assert.equal(state.props.initialData.appState.gridModeEnabled, true);
  state.change('unauthorized');
  await state.timers();
  assert.equal(state.requests.length, 0);
  state.handlers.shared_map_changed({ party_id: 1, version: 1 });
  state.requests.shift().resolve(response({ version: 1, drawing: { elements: [{ id: 'remote' }], files: {} } }));
  await tick();
  await state.timers();
  assert.equal(state.elements()[0].id, 'remote');
  assert.equal(state.requests.length, 0);
});

test('edits during an in-flight save are queued with the acknowledged revision', async () => {
  const state = await setup();
  state.change('first');
  await state.timers();
  const first = state.requests.shift();
  state.change('second');
  await state.timers();
  assert.equal(state.requests.length, 0);
  first.resolve(response({ version: 1 }));
  await tick();
  await state.timers();
  const second = state.requests.shift();
  assert.equal(JSON.parse(second.options.body).version, 1);
  assert.equal(JSON.parse(second.options.body).drawing.elements[0].id, 'second');
  second.resolve(response({ version: 2 }));
  await tick();
  assert.equal(state.status.textContent, 'saved');
});

test('a stale refresh cannot overwrite edits started while it was loading', async () => {
  const state = await setup();
  state.handlers.connect();
  const read = state.requests.shift();
  state.change('local');
  read.resolve(response({ version: 2, drawing: empty }));
  await tick();
  assert.equal(state.elements()[0].id, 'local');
  await state.timers();
  const save = JSON.parse(state.requests.shift().options.body);
  assert.equal(save.version, 2);
  assert.equal(save.drawing.elements[0].id, 'local');
});

test('concurrent edits rebase against the latest scene and retry without reload', async () => {
  const state = await setup();
  assert.equal(state.props.viewModeEnabled, false);
  state.change('local');
  await state.timers();
  state.requests.shift().resolve(response({}, 409));
  await tick();
  const refresh = state.requests.shift();
  assert.equal(refresh.options.method, undefined);
  state.change('more');
  await state.timers();
  assert.equal(state.requests.length, 0);
  refresh.resolve(response({ version: 1, drawing: { elements: [{ id: 'remote' }], files: {} } }));
  await tick();
  await state.timers();
  const retry = state.requests.shift();
  const payload = JSON.parse(retry.options.body);
  assert.equal(payload.version, 1);
  assert.deepEqual(
    payload.drawing.elements.map((element) => element.id),
    ['remote', 'more'],
  );
  retry.resolve(response({ version: 2 }));
  await tick();
  assert.equal(state.status.textContent, 'saved');
});

test('remote notification during save is fetched after acknowledgement', async () => {
  const state = await setup();
  state.change('local');
  await state.timers();
  const save = state.requests.shift();
  state.handlers.shared_map_changed({ party_id: 1, version: 2 });
  assert.equal(state.requests.length, 0);
  save.resolve(response({ version: 1 }));
  await tick();
  state.requests
    .shift()
    .resolve(response({ version: 2, drawing: { elements: [{ id: 'local' }, { id: 'remote' }], files: {} } }));
  await tick();
  await state.timers();
  assert.deepEqual(
    Array.from(state.elements(), (element) => element.id),
    ['local', 'remote'],
  );
  assert.equal(state.requests.length, 0);
});

test('two simultaneous editors converge without losing either drawing', async () => {
  const warden = await setup();
  const player = await setup();
  warden.change('warden');
  player.change('player');
  await warden.timers();
  await player.timers();
  const first = warden.requests.shift();
  const stale = player.requests.shift();
  assert.equal(JSON.parse(first.options.body).version, 0);
  assert.equal(JSON.parse(stale.options.body).version, 0);
  const saved = JSON.parse(first.options.body).drawing;
  first.resolve(response({ version: 1 }));
  stale.resolve(response({}, 409));
  await tick();
  player.requests.shift().resolve(response({ version: 1, drawing: saved }));
  await tick();
  await player.timers();
  const retry = player.requests.shift();
  const merged = JSON.parse(retry.options.body);
  assert.equal(merged.version, 1);
  assert.deepEqual(
    merged.drawing.elements.map((element) => element.id),
    ['warden', 'player'],
  );
  retry.resolve(response({ version: 2 }));
  await tick();
  warden.handlers.shared_map_changed({ party_id: 1, version: 2 });
  warden.requests.shift().resolve(response({ version: 2, drawing: merged.drawing }));
  await tick();
  await warden.timers();
  await player.timers();
  assert.deepEqual(JSON.parse(JSON.stringify(warden.elements())), JSON.parse(JSON.stringify(player.elements())));
  assert.equal(warden.requests.length + player.requests.length, 0);
  assert.equal(warden.status.textContent, 'saved');
  assert.equal(player.status.textContent, 'saved');
});

test('membership is revalidated even with unsaved work', async () => {
  const state = await setup();
  state.change('local');
  state.handlers.party_members_changed({ party_id: 1 });
  state.requests.shift().resolve(response({}, 403));
  await tick();
  await state.timers();
  assert.equal(state.status.textContent, 'denied');
  assert.equal(state.requests.length, 0);
});

test('failed saves retry the latest local drawing', async () => {
  const state = await setup();
  state.change('local');
  await state.timers();
  state.requests.shift().resolve(response({}, 503));
  await tick();
  state.change('latest');
  await state.timers();
  const retry = state.requests.shift();
  assert.equal(JSON.parse(retry.options.body).drawing.elements[0].id, 'latest');
  retry.resolve(response({ version: 1 }));
  await tick();
  assert.equal(state.status.textContent, 'saved');
});

test('all starter libraries preload without adding anything to the scene', async () => {
  const state = await setup();
  const items = await state.props.initialData.libraryItems;
  assert.equal(state.libraryRequests.length, 5);
  assert.equal(items.length, 208);
  const tokens = items.filter((item) => item.id.startsWith('creature-'));
  assert.equal(tokens.length, 99);
  assert.equal(tokens.flatMap((item) => item.elements).length, 355);
  for (const token of tokens) {
    assert.ok(token.elements.length <= 6);
    const ids = new Set(token.elements.map((element) => element.id));
    const groups = new Set(token.elements.flatMap((element) => element.groupIds));
    assert.equal(groups.size, 1);
    for (const element of token.elements) {
      if (element.containerId) assert.ok(ids.has(element.containerId));
      for (const binding of element.boundElements || []) assert.ok(ids.has(binding.id));
    }
  }
  assert.ok(items.length > tokens.length);
  assert.equal(state.elements().length, 0);
  await state.timers();
  assert.equal(state.requests.length, 0);
});

test('one unavailable library does not prevent the other libraries or canvas loading', async () => {
  const state = await setup(true, 'creatures.excalidrawlib');
  const items = await state.props.initialData.libraryItems;
  assert.ok(items.length > 0);
  assert.equal(items.filter((item) => item.id.startsWith('creature-')).length, 0);
  assert.equal(state.status.textContent, 'saved');
  assert.equal(state.elements().length, 0);
});

test('socket outage uses fast HTTP fallback without a false connection warning', async () => {
  const state = await setup();
  state.handlers.disconnect();
  assert.equal(state.intervals.at(-1).delay, 15000);
  assert.equal(state.status.textContent, 'saved');
  state.requests.shift().resolve(response({ version: 0, drawing: empty }));
  await tick();
  assert.equal(state.status.textContent, 'saved');
  state.handlers.connect();
  assert.equal(state.intervals.at(-1).delay, 60000);
  state.requests.shift().resolve(response({}, 503));
  await tick();
  assert.equal(state.status.textContent, 'offline');
});

test('replacement archives unsaved work and never merges it into the new board', async () => {
  const state = await setup();
  state.change('old-local');
  state.handlers.shared_map_changed({ party_id: 1, version: 1, generation: 2 });
  state.requests
    .shift()
    .resolve(response({ generation: 2, version: 1, drawing: { elements: [{ id: 'new-map' }], files: {} } }));
  await tick();
  await state.timers();
  assert.equal(state.drafts.length, 1);
  assert.equal(state.elements()[0].id, 'new-map');
  assert.equal(state.requests.length, 0);
  state.change('new-local');
  await state.timers();
  assert.equal(JSON.parse(state.requests.shift().options.body).generation, 2);
});

test('only the Warden can reset the canvas or open a file over it (#437)', async () => {
  const player = await setup();
  assert.equal(player.props.UIOptions.canvasActions.clearCanvas, false);
  assert.equal(player.props.UIOptions.canvasActions.loadScene, false);
  const warden = await setup(true, null, 'en', true);
  assert.equal(warden.props.UIOptions.canvasActions.clearCanvas, true);
  assert.equal(warden.props.UIOptions.canvasActions.loadScene, true);
});

test('picking an Excalidraw tool puts the Dungeon or Fog brush down (#460)', async () => {
  const state = await setup(true, null, 'en', true);
  const toolbar = {
    target: { closest: (selector) => (selector.includes('.App-toolbar-container .ToolIcon') ? {} : null) },
  };
  const canvas = { target: { closest: () => null } };
  state.pickTool('selection');
  // A click on the board itself leaves the brush on.
  state.brush.pressed = true;
  state.uiHandlers['editor:pointerdown'](canvas);
  assert.equal(state.brush.pressed, true);
  // Clicking a toolbar tool, even the one already chosen, releases it.
  state.uiHandlers['editor:pointerdown'](toolbar);
  assert.equal(state.brush.pressed, false);
  assert.equal(state.brush.tools.at(-1), '');
  // So does a keyboard shortcut that changes Excalidraw's tool.
  state.brush.pressed = true;
  state.brush.tools.length = 0;
  state.pickTool('hand');
  assert.equal(state.brush.pressed, false);
  assert.deepEqual(state.brush.tools, ['']);
});

test('fog updates disable player export without writing or clearing the drawing', async () => {
  const state = await setup();
  state.handlers.shared_map_changed({ party_id: 1, version: 0, fog_version: 1 });
  state.requests.shift().resolve(
    response({
      generation: 1,
      version: 0,
      drawing: empty,
      fog_version: 1,
      fog: { enabled: true, base: 'covered', strokes: [], applied: [] },
    }),
  );
  await tick();
  await state.timers();
  assert.equal(state.props.UIOptions.canvasActions.export, false);
  assert.equal(state.props.UIOptions.canvasActions.saveAsImage, false);
  assert.equal(state.props.viewModeEnabled, false);
  assert.equal(state.requests.length, 0);
});

test('theme changes persist locally and do not trigger scene saves', async () => {
  const state = await setup();
  state.uiHandlers['board-theme:click']();
  await state.timers();
  assert.equal(state.stored.get('darkMode'), 'true');
  assert.equal(state.requests.length, 0);
  state.windowHandlers.storage({ key: 'darkMode', newValue: 'false' });
  await state.timers();
  assert.equal(state.appState.theme, 'light');
  // The choice is gone: back to what the device uses.
  state.windowHandlers.storage({ key: 'darkMode', newValue: null });
  await state.timers();
  assert.equal(state.appState.theme, 'dark');
  assert.equal(state.requests.length, 0);
});

test('in-place Excalidraw movement is saved after an acknowledged drawing', async () => {
  const state = await setup();
  state.change('token');
  await state.timers();
  state.requests.shift().resolve(response({ version: 1 }));
  await tick();
  state.moveInPlace(240);
  await state.timers();
  assert.equal(state.requests.length, 1, 'moving an existing element must enqueue a scene save');
  const request = state.requests.shift();
  assert.equal(JSON.parse(request.options.body).drawing.elements[0].x, 240);
  request.resolve(response({ version: 2 }));
  await tick();
});

test('in-place movement of a received element survives a concurrent remote update', async () => {
  const state = await setup();
  state.handlers.shared_map_changed({ party_id: 1, version: 1 });
  state.requests.shift().resolve(
    response({
      version: 1,
      drawing: { elements: [{ id: 'token', type: 'rectangle', x: 0, version: 1 }], files: {} },
    }),
  );
  await tick();
  state.moveInPlace(240);
  state.handlers.shared_map_changed({ party_id: 1, version: 2 });
  state.requests.shift().resolve(
    response({
      version: 2,
      drawing: {
        elements: [
          { id: 'token', type: 'rectangle', x: 0, version: 1 },
          { id: 'remote', type: 'rectangle' },
        ],
        files: {},
      },
    }),
  );
  await tick();
  await state.timers();
  assert.equal(state.elements().find((e) => e.id === 'token').x, 240);
  assert.ok(state.elements().some((e) => e.id === 'remote'));
  assert.equal(JSON.parse(state.requests.shift().options.body).drawing.elements[0].x, 240);
});

const deltaEvent = (version, elements, extra = {}) => ({
  party_id: 1,
  generation: 1,
  version,
  fog_version: 0,
  update: {
    drawing: {
      base_version: version - 1,
      elements,
      order: elements.map((e) => e.id),
      files: {},
      appState: { viewBackgroundColor: '#ffffff' },
    },
  },
  ...extra,
});

test('socket drawing and fog updates apply without a scene GET or echo POST', async () => {
  const s = await setup();
  s.handlers.shared_map_changed(deltaEvent(1, [{ id: 'token', type: 'rectangle', x: 40 }]));
  assert.equal(s.elements()[0].x, 40);
  s.handlers.shared_map_changed({
    party_id: 1,
    generation: 1,
    version: 1,
    fog_version: 1,
    update: { fog: { enabled: true, base: 'covered', strokes: [], applied: [] } },
  });
  assert.equal(s.props.UIOptions.canvasActions.export, false);
  await s.timers();
  assert.equal(s.requests.length, 0);
});

test('socket updates wait for an in-flight POST then apply without GET', async () => {
  const s = await setup();
  s.change('local');
  await s.timers();
  const save = s.requests.shift();
  s.handlers.shared_map_changed(deltaEvent(1, [{ id: 'local', type: 'rectangle' }]));
  s.handlers.shared_map_changed(
    deltaEvent(2, [
      { id: 'local', type: 'rectangle' },
      { id: 'remote', type: 'ellipse' },
    ]),
  );
  assert.equal(s.requests.length, 0);
  save.resolve(response({ version: 1 }));
  await tick();
  await s.timers();
  assert.equal(s.elements().length, 2);
  assert.equal(s.requests.length, 0);
});

test('a missing socket base revision triggers an HTTP recovery', async () => {
  const s = await setup();
  s.handlers.shared_map_changed(deltaEvent(3, [{ id: 'remote', type: 'rectangle' }]));
  assert.equal(s.requests.length, 1);
  assert.equal(s.requests[0].options.method, undefined);
});

test('socket updates preserve pending local edits and save against the new revision', async () => {
  const s = await setup();
  s.change('local');
  s.handlers.shared_map_changed(deltaEvent(1, [{ id: 'remote', type: 'rectangle' }]));
  assert.equal(s.elements().length, 2);
  await s.timers();
  assert.equal(s.requests.length, 1);
  const data = JSON.parse(s.requests[0].options.body);
  assert.equal(data.version, 1);
  assert.equal(data.drawing.elements.length, 2);
});

test('live portrait projection never saves by itself and token moves save canonical artwork', async () => {
  const state = await setup();
  state.handlers.shared_map_changed({
    party_id: 1,
    generation: 1,
    version: 1,
    fog_version: 0,
    update: {
      drawing: {
        base_version: 0,
        elements: [{ id: 'actor-1-copy', type: 'image', fileId: 'original-image', x: 20 }],
        order: ['actor-1-copy'],
        files: { 'original-image': { id: 'original-image', dataURL: 'stored portrait' } },
        appState: {},
      },
    },
  });
  state.project();
  await state.timers();
  assert.equal(state.requests.length, 0);
  assert.equal(state.elements()[0].fileId, 'live-image');
  state.moveInPlace(60);
  await state.timers();
  const payload = JSON.parse(state.requests[0].options.body),
    saved = payload.drawing;
  assert.equal(saved.elements[0].x, 60);
  assert.equal(saved.elements[0].fileId, 'original-image');
  assert.deepEqual(saved.files, {});
  assert.deepEqual(payload.reuse_files, ['original-image']);
});

test('pasted and dropped images wait for both file IDs and binary data before autosaving', async () => {
  const state = await setup();
  state.image(null);
  await state.timers();
  assert.equal(state.requests.length, 0);
  assert.equal(state.status.textContent, 'saving');
  state.image('image');
  await state.timers();
  assert.equal(state.requests.length, 0);
  state.image('image', true);
  await state.timers();
  const upload = state.requests.shift();
  const payload = JSON.parse(upload.options.body);
  assert.equal(payload.drawing.elements[0].fileId, 'image');
  assert.ok(payload.drawing.files.image.dataURL);
  upload.resolve(response({ version: 1 }));
  await tick();
  state.moveInPlace(120);
  await state.timers();
  const move = JSON.parse(state.requests.shift().options.body);
  assert.deepEqual(move.drawing.files, {});
  assert.deepEqual(move.reuse_files, ['image']);
  assert.equal(move.drawing.elements[0].x, 120);
});

test('remote changes wait until image insertion is complete and keep both drawings', async () => {
  const state = await setup();
  state.image(null);
  state.handlers.shared_map_changed(deltaEvent(1, [{ id: 'remote', type: 'rectangle' }]));
  await state.timers();
  assert.equal(state.requests.length, 0);
  assert.equal(state.elements()[0].id, 'pasted');
  state.image('image', true);
  await state.timers();
  state.requests.shift().resolve(response({}, 409));
  await tick();
  state.requests
    .shift()
    .resolve(response({ version: 1, drawing: { elements: [{ id: 'remote', type: 'rectangle' }], files: {} } }));
  await tick();
  await state.timers();
  const payload = JSON.parse(state.requests.shift().options.body);
  assert.deepEqual(
    payload.drawing.elements.map((e) => e.id),
    ['remote', 'pasted'],
  );
  assert.ok(payload.drawing.files.image);
});

const keptPicture = (id) => ({ id, created: 0, mimeType: 'image/png', dataURL: `/drawing-images/${id}.png`, size: 9 });

test('a picture is sent whole once: then the drawing says where the server keeps it', async () => {
  const state = await setup();
  state.image('image', true);
  await state.timers();
  const upload = state.requests.shift();
  assert.equal(JSON.parse(upload.options.body).drawing.files.image.dataURL, 'data:image/png;base64,example');
  state.moveInPlace(40); // While it is being saved.
  upload.resolve(response({ version: 1, files: { image: keptPicture('image') } }));
  await tick();
  await state.timers();
  const move = state.requests.shift();
  assert.deepEqual(JSON.parse(move.options.body).drawing.files, {});
  assert.deepEqual(JSON.parse(move.options.body).reuse_files, ['image']);
  move.resolve(response({ version: 2 }));
  await tick();
  state.pickTool('hand');
  await state.timers();
  assert.equal(state.requests.length, 0); // The drawing hasn't changed: it only says where its picture is now.
  const event = deltaEvent(3, [{ id: 'remote', type: 'rectangle' }]);
  event.update.drawing.order = ['pasted', 'remote'];
  state.handlers.shared_map_changed(event);
  await state.timers();
  assert.equal(state.elements().length, 2);
  assert.equal(state.requests.length, 0); // What others draw isn't a change of this page's.
  assert.equal(state.pictures.size, 0); // Nor is the picture asked for: it came from here.
});

test('a picture of another player is asked for by its address, and its drawing can be saved meanwhile', async () => {
  const state = await setup();
  const event = deltaEvent(1, [{ id: 'photo', type: 'image', fileId: 'theirs', x: 0 }]);
  event.update.drawing.files = { theirs: keptPicture('theirs') };
  state.handlers.shared_map_changed(event);
  state.moveInPlace(70);
  await state.timers();
  const move = JSON.parse(state.requests.shift().options.body);
  assert.deepEqual([move.drawing.files, move.reuse_files], [{}, ['theirs']]);
  state.pictures.get('/drawing-images/theirs.png')('data:image/png;base64,theirs');
  await tick();
  assert.equal(state.files().theirs.dataURL, 'data:image/png;base64,theirs');
  state.moveInPlace(70);
  assert.equal(state.status.textContent, 'saving'); // Still the one save.
  await state.timers();
  assert.equal(state.requests.length, 0);
});

test('the draft of unsaved work has its pictures in it', async () => {
  const state = await setup();
  const event = deltaEvent(1, [{ id: 'photo', type: 'image', fileId: 'theirs', x: 0 }]);
  event.update.drawing.files = { theirs: keptPicture('theirs') };
  state.handlers.shared_map_changed(event);
  state.pictures.get('/drawing-images/theirs.png')('data:image/png;base64,theirs');
  await tick();
  state.moveInPlace(70);
  state.handlers.shared_map_changed({ party_id: 1, version: 1, generation: 2 });
  state.requests.shift().resolve(response({ generation: 2, version: 1, drawing: empty }));
  await tick();
  const draft = JSON.parse(await resolveObjectURL(state.drafts[0].href).text());
  assert.equal(draft.elements[0].x, 70);
  assert.equal(draft.files.theirs.dataURL, 'data:image/png;base64,theirs');
});

test('cancelled image insertion resumes previously queued edits', async () => {
  const state = await setup();
  state.change('local');
  state.image(null);
  await state.timers();
  assert.equal(state.requests.length, 0);
  state.change('local');
  await state.timers();
  assert.equal(JSON.parse(state.requests.shift().options.body).drawing.elements[0].id, 'local');
});

test('unchanged scene polls send revisions and accept 204 without reading JSON', async () => {
  const state = await setup();
  state.handlers.connect();
  const read = state.requests.shift();
  assert.equal(read.options.method, undefined);
  read.resolve({
    ok: true,
    status: 204,
    headers: new Headers({ 'X-CSRF-Token': 'renewed' }),
    json() {
      assert.fail('204 has no JSON body');
    },
  });
  await tick();
  await state.timers();
  assert.equal(state.status.textContent, 'saved');
  assert.equal(state.requests.length, 0);
  // Every read renews the page's CSRF token, which the next save sends (#386, #399).
  state.change('after-poll');
  await state.timers();
  assert.equal(JSON.parse(state.requests[0].options.body).csrf_token, 'renewed');
});

test('an expired CSRF token is renewed by a read and the same drawing is saved again (#399)', async () => {
  const state = await setup();
  state.change('kept');
  await state.timers();
  const first = state.requests.shift();
  first.resolve(response({ reason: 'csrf', message: 'expired' }, 400));
  await tick();
  assert.notEqual(state.status.textContent, 'invalid');
  const read = state.requests.shift();
  assert.equal(read.options.method, undefined);
  read.resolve(response(null, 204, { 'X-CSRF-Token': 'fresh' }));
  await tick();
  await state.timers();
  const retry = JSON.parse(state.requests.shift().options.body);
  assert.equal(retry.csrf_token, 'fresh');
  assert.deepEqual(
    retry.drawing.elements.map((element) => element.id),
    ['kept'],
  );
});

test('a refused player change puts the board back instead of blocking saves (#437)', async () => {
  const state = await setup();
  state.change('wiped');
  await state.timers();
  state.requests
    .shift()
    .resolve(response({ reason: 'protected', message: 'Only the Warden can clear the whole whiteboard.' }, 400));
  await tick();
  assert.deepEqual(state.elements(), []);
  assert.notEqual(state.status.textContent, 'invalid');
  state.requests.shift().resolve(response(null, 204));
  await tick();
  await state.timers();
  assert.equal(state.requests.length, 0);
});

test('other refusals stay visible with the reason the server gave (#386)', async () => {
  const state = await setup();
  state.change('huge');
  await state.timers();
  state.requests.shift().resolve(response({ reason: 'invalid', message: 'Drawing exceeds 12 MB.' }, 400));
  await tick();
  assert.equal(state.status.textContent, 'Unable to save: Drawing exceeds 12 MB.');
  assert.equal(state.status.title, 'invalid');
});
