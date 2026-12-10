import test from 'node:test';
import assert from 'node:assert/strict';
import {
  readCanvasUI,
  writeCanvasUI,
  applyCanvasUI,
  bindCanvasToggles,
} from '../../app/static/src/js/maps/canvas_ui.js';

const memory =
  (values = {}) =>
  () => ({
    getItem: (key) => values[key] ?? null,
    setItem(key, value) {
      values[key] = value;
    },
  });
const classes = () => {
  const set = new Set();
  return { set, toggle: (name, on) => (on ? set.add(name) : set.delete(name)) };
};

test('every control shows until hidden, and a broken or blocked store shows everything', () => {
  assert.deepEqual(readCanvasUI('k', memory()), { drawing: true, zoom: true, fog: true, palettes: true });
  assert.deepEqual(readCanvasUI('k', memory({ k: '{"zoom":false}' })), {
    drawing: true,
    zoom: false,
    fog: true,
    palettes: true,
  });
  assert.deepEqual(readCanvasUI('k', memory({ k: 'not json' })), {
    drawing: true,
    zoom: true,
    fog: true,
    palettes: true,
  });
  assert.deepEqual(
    readCanvasUI('k', () => {
      throw new Error('blocked');
    }),
    { drawing: true, zoom: true, fog: true, palettes: true },
  );
  const values = {};
  writeCanvasUI('k', { drawing: false, zoom: true }, memory(values));
  assert.equal(values.k, '{"drawing":false,"zoom":true}');
});

test('hidden groups become classes the canvas styles hide', () => {
  const body = { classList: classes() };
  applyCanvasUI(body, { drawing: false, zoom: true });
  assert.deepEqual([...body.classList.set], ['hide-drawing-tools']);
  applyCanvasUI(body, { drawing: true, zoom: false });
  assert.deepEqual([...body.classList.set], ['hide-zoom']);
});

test("the whiteboard's toggles hide and show, pressed while shown, and remember", () => {
  const values = {},
    body = { classList: classes() };
  const button = (group) => ({
    dataset: { canvasUi: group },
    attributes: {},
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    addEventListener(name, fn) {
      this.click = fn;
    },
  });
  const drawing = button('drawing'),
    zoom = button('zoom');
  bindCanvasToggles({ buttons: [drawing, zoom], key: 'kw-board-ui', target: body, storage: memory(values) });
  assert.equal(drawing.attributes['aria-pressed'], 'true');
  drawing.click();
  assert.equal(drawing.attributes['aria-pressed'], 'false');
  assert.ok(body.classList.set.has('hide-drawing-tools'));
  assert.equal(JSON.parse(values['kw-board-ui']).drawing, false);
  drawing.click();
  assert.ok(!body.classList.set.has('hide-drawing-tools'));
});

test('Tokens and Library hide on their own toggle, apart from the drawing tools, where a page has one', () => {
  const body = { classList: classes() };
  applyCanvasUI(body, { drawing: true, zoom: true, palettes: false });
  assert.deepEqual([...body.classList.set], ['hide-palettes']);
  const values = {},
    board = { classList: classes() };
  const button = (group) => ({
    dataset: { canvasUi: group },
    attributes: {},
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    addEventListener(name, fn) {
      this.click = fn;
    },
  });
  const drawing = button('drawing'),
    palettes = button('palettes');
  bindCanvasToggles({ buttons: [drawing, palettes], key: 'kw-board-ui', target: board, storage: memory(values) });
  assert.ok(board.classList.set.has('separate-palettes')); // So canvas_ui.css hides the drawing tools without them.
  palettes.click();
  assert.equal(palettes.attributes['aria-pressed'], 'false');
  assert.ok(board.classList.set.has('hide-palettes') && !board.classList.set.has('hide-drawing-tools'));
  assert.equal(JSON.parse(values['kw-board-ui']).palettes, false);
  // A page without the toggle (the map editor) keeps them with the drawing tools.
  const editor = { classList: classes() };
  bindCanvasToggles({ buttons: [button('drawing')], key: 'kw-map-ui', target: editor, storage: memory({}) });
  assert.ok(!editor.classList.set.has('separate-palettes'));
});
