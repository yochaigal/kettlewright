import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../../app/static/src/js/maps/board_notes.js', import.meta.url), 'utf8')
  .replace(/^import .*;\n/gm, '')
  .replace(/^export /gm, '');
const TYPE = 'application/x-kettlewright-article';
const osk = { id: 7, title: 'Miller Osk', note: 'He hides a key.', revealed: true };

function board({ article = osk, ok = true, agrees = true } = {}) {
  const handlers = {},
    asked = [],
    updates = [],
    toasts = [];
  let editable = true,
    generation = 1;
  const context = vm.createContext({
    document: { addEventListener: (name, run) => (handlers[name] = run), getElementById: () => null },
    crypto: { randomUUID: () => 'uuid' },
    AbortSignal,
    CaptureUpdateAction: { IMMEDIATELY: 'now' },
    restoreElements: (elements) => elements,
    // As Excalidraw does: the label becomes a text of its own, and the shape grows to fit it.
    convertToExcalidrawElements: ([{ label, ...shape }]) => [
      { ...shape, height: 300 },
      { type: 'text', containerId: shape.id, x: 5, y: 5, text: label.text },
    ],
    ask: async (text) => (asked.push(text), agrees),
    fetch: async (url) => {
      assert.equal(url, '/articles/7');
      return { ok, status: ok ? 200 : 500, json: async () => article };
    },
  });
  vm.runInContext(source + '\nthis.setup = setupBoardNotes; this.middle = middle;', context);
  const api = {
    getAppState: () => ({ offsetLeft: 10, offsetTop: 20, zoom: { value: 2 }, scrollX: 100, scrollY: 0 }),
    getSceneElementsIncludingDeleted: () => [{ id: 'old' }],
    updateScene: (update) => updates.push(update),
    setActiveTool() {},
    setToast: ({ message }) => toasts.push(message),
  };
  context.setup({
    editor: {
      addEventListener: (name, run) => (handlers[name] = run),
      getBoundingClientRect: () => ({ left: 0, right: 1000, top: 0, bottom: 600 }),
    },
    config: { articlesUrl: '/articles', messages: { noteHidden: 'Add {title}?', noteFailed: 'Failed' } },
    getApi: () => api,
    getGeneration: () => generation,
    canInsert: () => editable,
    beforeInsert() {},
  });
  const drop = async (type = TYPE) => {
    const event = {
      clientX: 410,
      clientY: 420,
      dataTransfer: { types: [type], getData: () => '7' },
      preventDefault: () => (event.taken = true),
      stopPropagation() {},
    };
    handlers.drop(event);
    await new Promise((resolve) => setTimeout(resolve));
    return event;
  };
  return { asked, updates, toasts, handlers, drop, middle: context.middle, lock: () => (editable = false), replace: () => generation++ }; // prettier-ignore
}

test('an article dropped on the board becomes a note under the pointer, over what is there', async () => {
  const { drop, updates, asked } = board();
  await drop();
  const [old, box, text] = updates[0].elements;
  assert.equal(old.id, 'old');
  // Scene (100, 200): centred across, and a tall note hangs from the pointer.
  assert.deepEqual([box.x + box.width / 2, box.y], [100, 100]);
  assert.deepEqual([text.x - box.x, text.y - box.y], [5, 5]);
  assert.equal(text.text, 'Miller Osk\n\nHe hides a key.');
  assert.equal(updates[0].captureUpdate, 'now');
  assert.deepEqual(asked, []);
});

test('an article the party has not seen asks first, and No adds nothing', async () => {
  const article = { ...osk, revealed: false };
  const no = board({ article, agrees: false });
  await no.drop();
  assert.deepEqual(no.asked, ['Add Miller Osk?']);
  assert.equal(no.updates.length, 0);
  const yes = board({ article });
  await yes.drop();
  assert.equal(yes.updates.length, 1);
});

test('nothing is added to a board that cannot be edited or was replaced meanwhile, or by another drag', async () => {
  const locked = board();
  locked.lock();
  await locked.drop();
  const replaced = board();
  const dropping = replaced.drop();
  replaced.replace();
  await dropping;
  const other = board();
  assert.equal((await other.drop('application/x-kettlewright-actor')).taken, undefined);
  for (const { updates } of [locked, replaced, other]) assert.equal(updates.length, 0);
});

test('a failed read says so', async () => {
  const { drop, updates, toasts } = board({ ok: false });
  await drop();
  assert.equal(updates.length, 0);
  assert.deepEqual(toasts, ['Failed']);
});

test('the button adds it in the middle of the board the panel leaves', async () => {
  const { handlers, updates, middle } = board();
  let added = false;
  await handlers['kw-board-note']({ detail: { id: 7, added: () => (added = true) } });
  assert.equal(updates.length, 1);
  assert.equal(added, true);
  const rect = { left: 0, right: 1000, top: 0, bottom: 600 };
  assert.equal(middle(rect, { left: 600 }).x, 300);
  assert.equal(middle(rect, { left: 1000 }).x, 500); // Beside the board.
  assert.equal(middle(rect, { left: 0 }).x, 500); // Over all of it, as on a phone.
});
