let refreshing = false;
let pending = false;

// Set by socket_notifications.js: while the socket is connected, changes to the content arrive as events.
export const connection = { live: false };

function lost(response) {
  return [403, 404].includes(response.status) || response.redirected;
}

function loseAccess() {
  document.getElementById('party-content-results')?.replaceChildren();
  window.dispatchEvent(new CustomEvent('campaign-access-lost'));
}

export async function refreshPartyContent(partyId = null) {
  const host = document.querySelector('[data-party-content]');
  if (!host || (partyId !== null && String(partyId) !== host.dataset.partyContent)) return;
  pending = true;
  if (refreshing) return;
  refreshing = true;
  try {
    while (pending) {
      pending = false;
      const response = await fetch(host.dataset.mapUrl || host.dataset.contentUrl || location.href, {
        cache: 'no-store',
      });
      if (!response.ok || response.redirected) {
        if (lost(response)) loseAccess();
        return;
      }
      if (host.dataset.mapUrl) {
        window.dispatchEvent(new CustomEvent('campaign-refresh', { detail: { graph: await response.json() } }));
      } else {
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        const container = document.getElementById('party-content-results'),
          updated = page.getElementById('party-content-results');
        if (container && updated) {
          // "On this page" above the text (#665) stays as the reader left it.
          const contents = container.querySelector?.('.wiki-toc-top'),
            newContents = updated.querySelector?.('.wiki-toc-top');
          if (contents && newContents) newContents.open = contents.open;
          container.replaceChildren(...updated.childNodes);
          // A new cover gets the same portrait framing as on page load.
          const covers = container.querySelectorAll?.('img[data-cover]') ?? [];
          if (covers.length) {
            const { fitCover } = await import('./campaign-covers.js');
            for (const img of covers) {
              if (img.complete) fitCover(img);
              else img.addEventListener('load', () => fitCover(img), { once: true });
            }
          }
        }
        const drawing = page.querySelector('[data-graph]');
        if (drawing)
          window.dispatchEvent(
            new CustomEvent('campaign-refresh', { detail: { graph: JSON.parse(drawing.dataset.graph) } }),
          );
        else if (document.querySelector('[data-graph]')) window.dispatchEvent(new CustomEvent('campaign-access-lost'));
      }
    }
  } catch {
    /* Retain the last view during transient connection failures. */
  } finally {
    refreshing = false;
  }
}

// Reauthorize open tabs even when a former member no longer receives events. With the socket connected that is all a
// check asks; every tenth reads the content again, in case an event was missed. Without it, every one does.
const FULL_CHECK = 10;
let checks = 0;
export async function checkPartyContent() {
  const accessUrl = document.querySelector('[data-party-content]')?.dataset.accessUrl;
  checks += 1;
  if (!connection.live || !accessUrl || checks % FULL_CHECK === 0) return refreshPartyContent();
  try {
    const response = await fetch(accessUrl, { cache: 'no-store' });
    if (lost(response)) loseAccess();
  } catch {
    /* Checked again next time. */
  }
}

window.addEventListener('focus', () => refreshPartyContent());
setInterval(() => {
  if (!document.hidden) checkPartyContent();
}, 30000);
