// A portrait's photo is made small before it is sent.
import test from 'node:test';
import assert from 'node:assert/strict';
import { drawnSize, shrinkChosen, smallPicture } from '../../app/static/src/js/small_picture.js';

const photo = (kb, name = 'hero.jpg') => new File([new Uint8Array(kb * 1024)], name, { type: 'image/jpeg' });

/** A browser that draws: what it was asked for, and the bytes of what it writes. */
function browser(t, { width = 4000, height = 3000, bytes = 40 * 1024, type = 'image/webp' } = {}) {
  const seen = {};
  const canvas = {
    getContext: () => ({ drawImage: (picture, ...at) => (seen.drawn = at) }),
    toBlob: (done) => done(bytes === null ? null : new Blob([new Uint8Array(bytes)], { type })),
  };
  globalThis.createImageBitmap = async (file, options) => {
    seen.options = options;
    return { width, height, close: () => (seen.closed = true) };
  };
  globalThis.document = { createElement: () => canvas };
  globalThis.DataTransfer = class {
    files = [];
    items = { add: (file) => this.files.push(file) };
  };
  t.after(() => ['createImageBitmap', 'document', 'DataTransfer'].forEach((name) => delete globalThis[name]));
  return seen;
}

test('the shorter side comes down to 512 pixels, and a small picture keeps its size', () => {
  assert.deepEqual(drawnSize(4000, 3000), [683, 512]);
  assert.deepEqual(drawnSize(3024, 4032), [512, 683]);
  assert.deepEqual(drawnSize(300, 900), [300, 900]);
});

test('a photo is sent small, upright and with its name', async (t) => {
  const seen = browser(t);
  const input = { files: [photo(3000)] };
  await shrinkChosen(input);
  const [sent] = input.files;
  assert.deepEqual([sent.name, sent.type, sent.size], ['hero.jpg', 'image/webp', 40 * 1024]);
  assert.deepEqual(seen, { options: { imageOrientation: 'from-image' }, drawn: [0, 0, 683, 512], closed: true });
});

test('a picture that is small already, or that would grow, is sent as it is', async (t) => {
  const seen = browser(t, { width: 500, height: 800 });
  const small = photo(400);
  assert.equal(await smallPicture(small), small);
  assert.equal(seen.drawn, undefined);
  browser(t, { bytes: 900 * 1024, type: 'image/png' }); // A browser that can't write WebP.
  const grows = photo(400);
  assert.equal(await smallPicture(grows), grows);
});

test('what the browser cannot open goes to the server, which says what is wrong', async (t) => {
  browser(t, { bytes: null });
  const file = photo(3000, 'notes.pdf');
  assert.equal(await smallPicture(file), file);
  globalThis.createImageBitmap = async () => {
    throw new DOMException('The source image could not be decoded.');
  };
  assert.equal(await smallPicture(file), file);
});

test('a picture chosen while the first is being made small stays', async (t) => {
  browser(t);
  const second = photo(50, 'second.jpg');
  const input = { files: [photo(3000)] };
  const done = shrinkChosen(input);
  input.files = [second];
  await done;
  assert.deepEqual(input.files, [second]);
});
