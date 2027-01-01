import test from 'node:test';
import assert from 'node:assert/strict';
import { createPictures } from '../../app/static/src/js/maps/pictures.js';

const entry = (id, name = id) => ({
  id,
  created: 0,
  mimeType: 'image/webp',
  dataURL: `/drawing-images/${name}.webp`,
  size: 3,
});
const given = (id) => ({ id, created: 1, mimeType: 'image/png', dataURL: `data:image/png;base64,${id}` });
const tick = () => new Promise((resolve) => setImmediate(resolve));

// Excalidraw's files, and the loads and waits that are going on.
function setup({ open = true } = {}) {
  const files = {},
    added = [],
    loads = [],
    waits = [];
  const api = {
    getFiles: () => files,
    addFiles(list) {
      added.push(list.map((file) => file.id));
      for (const file of list) files[file.id] ||= file;
    },
  };
  const later = (list, value) => new Promise((resolve, reject) => list.push({ value, resolve, reject }));
  const pictures = createPictures({
    getApi: () => (open ? api : undefined),
    load: (address) => later(loads, address),
    wait: (time) => later(waits, time),
  });
  const opens = () => (open = true);
  return { pictures, files, added, loads, waits, opens };
}

test('a drawing says where a picture is, and Excalidraw has it whole once it is here', async () => {
  const { pictures, files, loads } = setup();
  pictures.show({ a: entry('a') });
  assert.deepEqual(
    loads.map((load) => load.value),
    ['/drawing-images/a.webp'],
  );
  assert.deepEqual(pictures.saved(files), { a: entry('a') }); // It can be saved meanwhile.
  loads[0].resolve('data:image/webp;base64,AAAA');
  await tick();
  assert.deepEqual(files.a, {
    id: 'a',
    created: 0,
    mimeType: 'image/webp',
    dataURL: 'data:image/webp;base64,AAAA',
  });
  assert.deepEqual(pictures.saved(files), { a: entry('a') });
  pictures.show({ a: entry('a') });
  assert.equal(loads.length, 1); // Asked for once.
});

test('a drawing opens with the pictures that are here in a moment, and does not wait for the others', async () => {
  for (const late of [false, true]) {
    const { pictures, files, added, loads, waits, opens } = setup({ open: false });
    const drawing = { a: entry('a'), b: entry('b'), c: given('c') };
    let waited = false;
    pictures.soon(drawing).then(() => (waited = true));
    loads[0].resolve('data:image/webp;base64,AAAA');
    await tick();
    assert.equal(waited, false);
    if (late) waits[0].resolve();
    else loads[1].resolve('data:image/webp;base64,BBBB');
    await tick();
    assert.equal(waited, true);
    opens();
    pictures.show(drawing);
    assert.deepEqual(added, [late ? ['a', 'c'] : ['a', 'b', 'c']]);
    loads[1].resolve('data:image/webp;base64,BBBB');
    await tick();
    assert.equal(files.b.dataURL, 'data:image/webp;base64,BBBB');
    assert.equal(loads.length, 2); // Each is asked for once.
  }
});

test('a drawing without pictures of its own opens at once', async () => {
  const { pictures, waits } = setup({ open: false });
  await pictures.soon({ c: given('c') });
  assert.equal(waits.length, 0);
});

test('a new picture goes whole to the server, once', async () => {
  const { pictures, files, loads } = setup();
  files.b = given('b');
  assert.deepEqual(pictures.saved(files), { b: given('b') });
  pictures.sent({ b: entry('b') });
  assert.deepEqual(pictures.saved(files), { b: entry('b') });
  pictures.show({ b: entry('b') });
  assert.equal(loads.length, 0);
  assert.equal(files.b.dataURL, given('b').dataURL);
});

test('a saved map that comes back with the address of a picture just added does not ask for it', () => {
  const { pictures, files, loads } = setup();
  files.b = given('b');
  pictures.show({ b: entry('b') });
  assert.equal(loads.length, 0);
  assert.deepEqual(pictures.saved(files), { b: entry('b') });
});

test('a picture that does not load is asked for again, less and less often', async () => {
  const { pictures, files, loads, waits } = setup();
  pictures.show({ a: entry('a') });
  for (let tries = 0; tries < 8; tries++) {
    loads.at(-1).reject(new Error('offline'));
    await tick();
    waits.at(-1).resolve();
    await tick();
  }
  assert.deepEqual(
    waits.map((wait) => wait.value),
    [2000, 4000, 8000, 16000, 32000, 60000, 60000, 60000],
  );
  assert.deepEqual(files, {});
  loads.at(-1).resolve('data:image/webp;base64,AAAA');
  await tick();
  assert.equal(files.a.dataURL, 'data:image/webp;base64,AAAA');
  assert.equal(loads.length, 9);
});

test('a lost picture keeps its place, and is sent whole when it is added again', async () => {
  const { pictures, files, loads, waits } = setup();
  pictures.show({ a: entry('a') });
  loads[0].resolve(null);
  await tick();
  assert.equal(waits.length, 0);
  assert.deepEqual(pictures.saved(files), { a: entry('a') });
  files.a = given('a');
  assert.deepEqual(pictures.saved(files), { a: given('a') });
  pictures.sent({ a: entry('a') });
  assert.deepEqual(pictures.saved(files), { a: entry('a') });
});

test('pictures written into a drawing go to Excalidraw at once, as copies', () => {
  const { pictures, files, added } = setup();
  const drawing = { a: entry('a'), b: given('b'), c: given('c') };
  pictures.show(drawing);
  assert.deepEqual(added, [['b', 'c']]);
  assert.deepEqual(files.b, drawing.b);
  assert.notEqual(files.b, drawing.b);
  pictures.show({});
  assert.equal(added.length, 1);
});

test('nothing is added to a canvas that is gone', async () => {
  const { pictures, added, loads, waits } = setup();
  pictures.show({ a: entry('a'), b: entry('b') });
  pictures.destroy();
  loads[0].resolve('data:image/webp;base64,AAAA');
  loads[1].reject(new Error('offline'));
  await tick();
  waits[0].resolve();
  await tick();
  assert.equal(loads.length, 2);
  assert.deepEqual(added, []);
});
