import test from 'node:test';
import assert from 'node:assert/strict';
import { fittedViewport, imageViewport, clampToImage, imageAspect } from '../../app/static/src/js/maps/viewport.js';

test('large maps fill the viewport without rounding zoom down to 10% steps', () => {
  const bounds = [420, -200, 2230, 1800];
  for (const [width, height] of [
    [1400, 640],
    [390, 520],
  ]) {
    const view = fittedViewport(bounds, width, height),
      zoom = view.zoom.value;
    const x = (bounds[0] + view.scrollX) * zoom,
      y = (bounds[1] + view.scrollY) * zoom;
    const sceneWidth = (bounds[2] - bounds[0]) * zoom,
      sceneHeight = (bounds[3] - bounds[1]) * zoom;
    assert(Math.abs(Math.max(sceneWidth / width, sceneHeight / height) - 0.9) < 1e-10);
    assert(Math.abs(x - (width - sceneWidth) / 2) < 1e-10);
    assert(Math.abs(y - (height - sceneHeight) / 2) < 1e-10);
  }
});

test('small drawings stay at 100% (a lone pin is not blown up) and degenerate bounds remain finite', () => {
  assert.equal(fittedViewport([0, 0, 100, 100], 800, 640).zoom.value, 1);
  const point = fittedViewport([5, 5, 5, 5], 800, 640);
  assert.equal(point.zoom.value, 1);
  assert(Number.isFinite(point.scrollX) && Number.isFinite(point.scrollY));
});

// Image maps (#506): the picture fills the frame, and readers zoom and pan inside it only.
const picture = [0, 0, 1600, 1000];
const onScreen = (bounds, { zoom, scrollX, scrollY }) => [
  (bounds[0] + scrollX) * zoom.value,
  (bounds[1] + scrollY) * zoom.value,
  (bounds[2] + scrollX) * zoom.value,
  (bounds[3] + scrollY) * zoom.value,
];

test('an image map fills its frame with no margin and may zoom past 100%', () => {
  const view = imageViewport(picture, 3200, 2000);
  assert.equal(view.zoom.value, 2);
  assert.deepEqual(onScreen(picture, view), [0, 0, 3200, 2000]);
  const tall = imageViewport(picture, 800, 1000); // A narrower frame: the picture is centred top to bottom.
  const [left, top, right, bottom] = onScreen(picture, tall);
  assert.equal(left, 0);
  assert.equal(right, 800);
  assert(Math.abs(top - (1000 - bottom)) < 1e-9);
});

test('readers cannot zoom out past the picture or pan beyond its edges', () => {
  const frame = { width: 800, height: 500 };
  assert.equal(clampToImage(picture, { ...frame, ...imageViewport(picture, 800, 500) }), null); // Already inside.
  const zoomedOut = clampToImage(picture, { ...frame, zoom: { value: 0.1 }, scrollX: 0, scrollY: 0 });
  assert.equal(zoomedOut.zoom.value, 0.5);
  assert.deepEqual(onScreen(picture, zoomedOut), [0, 0, 800, 500]);
  // Zoomed in and dragged far to the top left, then far to the bottom right: the edges stop it.
  const topLeft = clampToImage(picture, { ...frame, zoom: { value: 2 }, scrollX: 900, scrollY: 900 });
  assert.deepEqual(onScreen(picture, topLeft).slice(0, 2), [0, 0]);
  const bottomRight = clampToImage(picture, { ...frame, zoom: { value: 2 }, scrollX: -5000, scrollY: -5000 });
  const [, , right, bottom] = onScreen(picture, bottomRight);
  assert.equal(right, 800);
  assert.equal(bottom, 500);
});

test("the frame takes the picture's shape", () => {
  assert.equal(imageAspect({ elements: [{ type: 'text' }, { type: 'image', width: 1600, height: 1000 }] }), 1.6);
  assert.equal(imageAspect({ elements: [{ type: 'image', width: 1600, height: 1000, isDeleted: true }] }), null);
  assert.equal(imageAspect(null), null);
});

test('over an image map being read, the wheel scrolls the page unless the picture is zoomed in (#533)', async () => {
  const { wheelScrollsPage } = await import('../../app/static/src/js/maps/viewport.js');
  const reading = { editing: false, imageMap: true, zoom: 0.5, fitZoom: 0.5, ctrlKey: false, metaKey: false };
  assert.equal(wheelScrollsPage(reading), true);
  assert.equal(wheelScrollsPage({ ...reading, zoom: 0.8 }), false); // Zoomed in: the wheel pans inside the picture.
  assert.equal(wheelScrollsPage({ ...reading, ctrlKey: true }), false); // Ctrl/⌘ + wheel zooms.
  assert.equal(wheelScrollsPage({ ...reading, metaKey: true }), false);
  assert.equal(wheelScrollsPage({ ...reading, editing: true }), false); // Drawing a map: the editor's own wheel.
  assert.equal(wheelScrollsPage({ ...reading, imageMap: false }), false); // A drawn map pans as before.
});

// An image map's players' version (#519).
test("an image map's players' version is not its picture, and the frame keeps the picture's shape", async () => {
  const { PLAYERS_MAP_ID, imageAspect, isMapPicture, playersMap } =
    await import('../../app/static/src/js/maps/viewport.js');
  const players = { id: PLAYERS_MAP_ID, type: 'image', fileId: 'b', width: 300, height: 300, isDeleted: false };
  const picture = { id: 'map-image', type: 'image', fileId: 'a', width: 400, height: 200, isDeleted: false };
  assert.equal(isMapPicture(players), false);
  assert.equal(isMapPicture(picture), true);
  assert.equal(imageAspect({ elements: [players, picture] }), 2); // The players' version is first, under the picture.
  assert.equal(playersMap([players, picture]), players);
  assert.equal(playersMap([{ ...players, isDeleted: true }, picture]), null);
  assert.equal(playersMap([picture]), null);
});

test("the players' version gets the room the map's picture leaves in the drawing", async () => {
  const { DRAWING_LIMIT, PLAYERS_MAP_ID, playersMapLimit } = await import('../../app/static/src/js/maps/viewport.js');
  const big = 'x'.repeat(5 * 1024 * 1024);
  const drawing = {
    elements: [
      { id: PLAYERS_MAP_ID, type: 'image', fileId: 'old' },
      { id: 'map-image', type: 'image', fileId: 'a' },
    ],
    files: { a: { dataURL: big }, old: { dataURL: big } },
  };
  const room = playersMapLimit(drawing);
  assert.ok(room < DRAWING_LIMIT - big.length && room > DRAWING_LIMIT - big.length - 300 * 1024); // The old version doesn't count.
  // A picture the server keeps counts as much as one written into the drawing.
  drawing.files.a = { dataURL: '/drawing-images/a.webp', size: (big.length * 3) / 4 };
  assert.ok(Math.abs(playersMapLimit(drawing) - room) < 100);
  assert.equal(
    playersMapLimit({
      elements: [{ id: 'map-image', type: 'image', fileId: 'a' }],
      files: { a: { dataURL: 'y'.repeat(DRAWING_LIMIT) } },
    }),
    0,
  );
});
