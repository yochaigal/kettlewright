// Excalidraw's scrollToContent rounds down to 10% zoom steps. Large realm
// drawings need a continuous fit to avoid losing much of the available space.
export function fittedViewport([left, top, right, bottom], width, height) {
  // Never zoom in past 100%: a lone pin or a small sketch stays readable, not huge.
  const value = Math.max(
    0.1,
    Math.min(1, (width * 0.9) / Math.max(1, right - left), (height * 0.9) / Math.max(1, bottom - top)),
  );
  return {
    zoom: { value },
    scrollX: width / (2 * value) - (left + right) / 2,
    scrollY: height / (2 * value) - (top + bottom) / 2,
  };
}

// An image map (#506): the picture fills the frame (contain), with no margin and no 100% cap.
export function imageViewport([left, top, right, bottom], width, height) {
  const value = Math.max(0.01, Math.min(width / Math.max(1, right - left), height / Math.max(1, bottom - top)));
  return {
    zoom: { value },
    scrollX: width / (2 * value) - (left + right) / 2,
    scrollY: height / (2 * value) - (top + bottom) / 2,
  };
}

// Keeps an image map's view inside the picture: never smaller than it fits, never panned past its edges.
// Returns the corrected {zoom, scrollX, scrollY}, or null when the view is already inside.
export function clampToImage([left, top, right, bottom], { width, height, zoom, scrollX, scrollY }) {
  const fit = imageViewport([left, top, right, bottom], width, height);
  const value = Math.max(zoom.value, fit.zoom.value);
  const axis = (scroll, size, low, high) => {
    const span = size / value;
    if (high - low <= span) return span / 2 - (low + high) / 2; // Smaller than the frame: centred.
    return Math.min(-low, Math.max(span - high, scroll));
  };
  const next = {
    zoom: { value },
    scrollX: axis(scrollX, width, left, right),
    scrollY: axis(scrollY, height, top, bottom),
  };
  const same =
    Math.abs(value - zoom.value) < 1e-6 &&
    Math.abs(next.scrollX - scrollX) < 0.5 &&
    Math.abs(next.scrollY - scrollY) < 0.5;
  return same ? null : next;
}

// An image map's players' version (#519): a second picture in its drawing, the lowest element, the size of the map's
// own. The board shows the map; a party's fog shows the players' version where it covers.
export const PLAYERS_MAP_ID = 'players-map';
export const isMapPicture = (element) =>
  element?.type === 'image' && !element.isDeleted && element.id !== PLAYERS_MAP_ID;
export const playersMap = (elements) =>
  elements?.find((element) => element.id === PLAYERS_MAP_ID && element.type === 'image' && !element.isDeleted) || null;

// The players' version of an image map (#519): what the drawing has room for besides everything else in it (its
// picture, pins' shapes), with a margin; a players' version it replaces doesn't count.
export const DRAWING_LIMIT = 12 * 1024 * 1024;
export function playersMapLimit(drawing) {
  const elements = (drawing?.elements || []).filter((element) => element.id !== PLAYERS_MAP_ID);
  const used = new Set(elements.filter((element) => element.type === 'image').map((element) => element.fileId));
  const files = Object.fromEntries(Object.entries(drawing?.files || {}).filter(([id]) => used.has(id)));
  // A kept picture is an address here, and counts as much as written in (app/lib/map_drawing.py).
  const kept = Object.values(files).reduce((sum, file) => sum + ((file.size || 0) * 4) / 3, 0);
  return Math.max(0, DRAWING_LIMIT - JSON.stringify({ elements, files }).length - kept - 256 * 1024);
}

// An image map's picture size, for a frame of the same shape (#506); null when there is no picture.
export function imageAspect(drawing) {
  const image = drawing?.elements?.find(isMapPicture);
  return image && image.width > 0 && image.height > 0 ? image.width / image.height : null;
}

// An image map being read (#533): the wheel scrolls the page, as over any picture, unless the picture is zoomed in
// past the frame (then it pans inside it). Ctrl or ⌘ with the wheel still zooms.
export function wheelScrollsPage({ editing, imageMap, zoom, fitZoom, ctrlKey, metaKey }) {
  return !editing && imageMap && !ctrlKey && !metaKey && zoom <= fitZoom * 1.001;
}
