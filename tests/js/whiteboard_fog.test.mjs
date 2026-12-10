import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const source = readFileSync(new URL('../../app/static/src/js/maps/whiteboard_fog.js', import.meta.url), 'utf8');
const { fogPoint, paintFog, applyFogOperation } = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`
);

test('brush coordinates stay anchored after zoom, pan, and header resize', () => {
  assert.deepEqual(
    fogPoint(430, 270, { left: 10, top: 50 }, { zoom: { value: 2 }, scrollX: 100, scrollY: -20 }),
    [110, 130],
  );
  assert.deepEqual(
    fogPoint(110, 250, { left: 10, top: 100 }, { zoom: { value: 1 }, scrollX: -10, scrollY: 20 }),
    [110, 130],
  );
});

test('reveal clears and cover repaints the same opaque mask at device scale', () => {
  const calls = [];
  const ctx = new Proxy(
    {},
    {
      get: (obj, key) => obj[key] || ((...args) => calls.push([key, ...args])),
      set(obj, key, value) {
        obj[key] = value;
        calls.push([key, value]);
        return true;
      },
    },
  );
  paintFog(
    ctx,
    400,
    200,
    {
      enabled: true,
      base: 'covered',
      strokes: [
        { type: 'reveal', radius: 10, points: [[20, 30]] },
        {
          type: 'cover',
          radius: 5,
          points: [
            [20, 30],
            [40, 30],
          ],
        },
      ],
    },
    { zoom: { value: 2 }, scrollX: 3, scrollY: -4 },
    2,
  );
  assert.ok(calls.some((call) => JSON.stringify(call) === JSON.stringify(['setTransform', 4, 0, 0, 4, 12, -16])));
  assert.deepEqual(
    calls.filter((call) => call[0] === 'globalCompositeOperation').map((call) => call[1]),
    ['source-over', 'destination-out', 'source-over', 'source-over'],
  );
});

test('optimistic fog operations retain ordering and do not replay acknowledged strokes', () => {
  const base = { enabled: false, base: 'covered', strokes: [], applied: [] };
  const reveal = { id: 'one', type: 'reveal', radius: 20, points: [[0, 0]] };
  const fog = [{ type: 'hide_all' }, reveal].reduce(applyFogOperation, base);
  assert.equal(fog.enabled, true);
  assert.equal(fog.strokes.length, 1);
  assert.equal(applyFogOperation(fog, { type: 'undo' }).strokes.length, 0);
  assert.equal(applyFogOperation(fog, { type: 'reveal_all' }).base, 'clear');
  assert.equal(applyFogOperation({ ...fog, applied: ['one'] }, reveal).strokes.length, 1);
  assert.equal(base.strokes.length, 0);
});

test('the Warden sees light fog in dark mode; players always see a dark mask (#453)', async () => {
  const { fogColor, FOG_COLOR, WARDEN_DARK_FOG_COLOR } = await import(
    `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`
  );
  assert.equal(fogColor({ seeThrough: true, dark: true }), WARDEN_DARK_FOG_COLOR);
  assert.equal(fogColor({ seeThrough: true, dark: false }), FOG_COLOR);
  assert.equal(fogColor({ seeThrough: false, dark: true }), FOG_COLOR);
  assert.equal(fogColor({ seeThrough: false, dark: false }), FOG_COLOR);
});

// The players' map as the fog (#519).
const fogModule = () => import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
const image = (id, x, y, width, height, more = {}) => ({
  id,
  type: 'image',
  fileId: `file-${id}`,
  x,
  y,
  width,
  height,
  angle: 0,
  version: 1,
  isDeleted: false,
  ...more,
});

test("choosing the players' map keeps it through Cover all and Reveal all; plain fog drops it (#519)", async () => {
  const { applyFogOperation } = await fogModule();
  const base = { enabled: true, base: 'covered', strokes: [], applied: [] };
  const chosen = applyFogOperation(base, { type: 'image', element: 'players' });
  assert.equal(chosen.image, 'players');
  assert.equal(applyFogOperation(chosen, { type: 'hide_all' }).image, 'players');
  assert.equal(applyFogOperation(chosen, { type: 'reveal_all' }).image, 'players');
  assert.equal('image' in applyFogOperation(chosen, { type: 'image', element: null }), false);
});

test('the fog uses the image only while it is on the board with its picture (#519)', async () => {
  const { fogImageElement } = await fogModule();
  const players = image('players', 0, 0, 100, 80),
    files = { 'file-players': { dataURL: 'data:image/png;base64,AA==' } };
  assert.equal(fogImageElement({ image: 'players' }, [players], files), players);
  assert.equal(fogImageElement({}, [players], files), null);
  assert.equal(fogImageElement({ image: 'players' }, [{ ...players, isDeleted: true }], files), null);
  assert.equal(fogImageElement({ image: 'players' }, [players], {}), null);
  assert.equal(fogImageElement({ image: 'players' }, [{ ...players, type: 'rectangle' }], files), null);
});

test("the players' map lines up with the Warden's map it overlaps most and goes just under it (#519)", async () => {
  const { placeUnder } = await fogModule();
  const token = { id: 'token', type: 'ellipse', x: 10, y: 10, width: 5, height: 5, isDeleted: false };
  const small = image('small', 500, 500, 50, 50);
  const warden = image('warden', 0, 0, 400, 300, { angle: 0.5 });
  const players = image('players', 12, -8, 390, 310);
  const next = placeUnder([small, warden, token, players], 'players', () => 7);
  assert.deepEqual(
    next.map((element) => element.id),
    ['small', 'players', 'warden', 'token'],
  );
  const moved = next[1];
  assert.deepEqual([moved.x, moved.y, moved.width, moved.height, moved.angle], [0, 0, 400, 300, 0.5]);
  assert.equal(moved.version, 2);
  assert.equal(moved.versionNonce, 7);
  assert.equal(placeUnder([warden, image('apart', 900, 900, 10, 10)], 'apart'), null); // Overlaps nothing.
  assert.equal(placeUnder([warden, token], 'token'), null); // Not an image.
});

test("the players' map is drawn only where the fog covers, turned as on the board (#519)", async () => {
  const { paintFog } = await fogModule();
  const calls = [];
  const ctx = new Proxy(
    {},
    {
      get: (obj, key) => obj[key] || ((...args) => calls.push([key, ...args])),
      set(obj, key, value) {
        obj[key] = value;
        calls.push([key, value]);
        return true;
      },
    },
  );
  const picture = { naturalWidth: 400 };
  paintFog(
    ctx,
    400,
    200,
    { enabled: true, base: 'covered', strokes: [{ type: 'reveal', radius: 10, points: [[20, 30]] }] },
    { zoom: { value: 1 }, scrollX: 0, scrollY: 0 },
    1,
    '#000',
    null,
    { element: image('players', 10, 20, 400, 300), picture },
  );
  const modes = calls.filter((call) => call[0] === 'globalCompositeOperation').map((call) => call[1]);
  assert.deepEqual(modes, ['source-over', 'destination-out', 'source-atop', 'source-over']);
  assert.deepEqual(
    calls.find((call) => call[0] === 'translate'),
    ['translate', 210, 170],
  );
  assert.deepEqual(
    calls.find((call) => call[0] === 'drawImage'),
    ['drawImage', picture, -200, -150, 400, 300],
  );
});
