import test from 'node:test';
import assert from 'node:assert/strict';
import articleImage, { shrinkSize } from '../../app/static/src/js/alpine/components/article-image.js';

test('big pictures shrink to 1600 px on their longest side, small ones stay', () => {
  assert.deepEqual(shrinkSize(4000, 3000), { width: 1600, height: 1200 });
  assert.deepEqual(shrinkSize(900, 3600), { width: 400, height: 1600 });
  assert.deepEqual(shrinkSize(640, 480), { width: 640, height: 480 });
});

test('remove clears the value the form sends', () => {
  const component = articleImage();
  component.$el = { dataset: { value: '/material-images/1/abc.webp', preview: '/materials/1/image' } };
  component.init();
  assert.equal(component.value, '/material-images/1/abc.webp');
  component.clear();
  assert.equal(component.value, '');
  assert.equal(component.preview, '');
});

test('a picture is sent as WebP, or as JPEG where the browser cannot write WebP (#569)', async () => {
  const { encode } = await import('../../app/static/src/js/alpine/components/article-image.js');
  const canvas = (types) => ({
    toDataURL: (type) => (types.includes(type) ? `data:${type};base64,AAAA` : 'data:image/png;base64,AAAA'),
  });
  assert.match(encode(canvas(['image/webp', 'image/jpeg'])), /^data:image\/webp/);
  assert.match(encode(canvas(['image/jpeg'])), /^data:image\/jpeg/);
});

test('a picture the browser cannot open says so instead of quietly not being added (#569)', async () => {
  const component = articleImage();
  component.$el = { dataset: { value: '', preview: '', tooBig: 'too big', unreadable: 'unreadable' } };
  component.init();
  globalThis.createImageBitmap = async () => {
    throw new Error('decode');
  };
  await component.pick({ target: { files: [{ size: 1000 }], value: 'x' } });
  assert.equal(component.error, 'unreadable');
  assert.equal(component.value, '');
  await component.pick({ target: { files: [{ size: 26 * 1024 * 1024 }], value: 'x' } });
  assert.equal(component.error, 'too big');
  delete globalThis.createImageBitmap;
});
