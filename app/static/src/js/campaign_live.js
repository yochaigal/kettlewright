let refreshing = false;
let pending = false;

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
        if ([403, 404].includes(response.status) || response.redirected) {
          document.getElementById('party-content-results')?.replaceChildren();
          window.dispatchEvent(new CustomEvent('campaign-access-lost'));
        }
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
window.addEventListener('focus', () => refreshPartyContent());
// Reauthorize open tabs even when a former member no longer receives events.
setInterval(() => {
  if (!document.hidden) refreshPartyContent();
}, 30000);
