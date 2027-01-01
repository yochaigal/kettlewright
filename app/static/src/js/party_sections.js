// The party page's sections besides Characters. Each is only a place for it ([data-section]: where it comes from) until
// it is first opened; from then on it is in the page, and kept live like the rest.
import { connection } from './live_connection.js';

const SLOW = 400; // Milliseconds without an answer before saying that it is on its way.
const coming = new WeakMap();

/** The panel a link (#journal, #journal-entry-12, #travel) is to, whether or not what it names has come yet. */
export function panelWith(id, panels) {
  return panels.find(({ id: own, dataset }) => own === id || (dataset.holds && id.startsWith(dataset.holds)));
}

async function bring(place, renew) {
  const made = String(connection.revision);
  place.textContent = '';
  const slow = setTimeout(() => (place.textContent = place.dataset.loading), SLOW);
  try {
    const response = await fetch(place.dataset.section, { cache: 'no-store' });
    if (!response.ok || response.redirected) throw new Error('Section request failed');
    globalThis.htmx.swap(place, await response.text(), { swapStyle: 'outerHTML' });
    // What changed while it was on its way was told to a page without it.
    if (String(connection.revision) !== made) renew?.();
    return true;
  } catch (_) {
    place.textContent = place.dataset.error;
    return false;
  } finally {
    clearTimeout(slow);
    coming.delete(place);
  }
}

/** Ask for what a section shows, if it hasn't come yet. True when this brought it; after a failure, opening the
 * section again tries again. renew: how it is asked for again, if it can change under its reader. */
export function openSection(panel, renew) {
  const place = panel.querySelector('[data-section]');
  if (!place) return Promise.resolve(false);
  if (!coming.has(place)) coming.set(place, bring(place, renew));
  return coming.get(place);
}
