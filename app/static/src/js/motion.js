// Modals enter with an animation (src/scss/_motion.scss). When HTMX renders a modal again while it is open (the
// shared marketplace after each search or purchase, an inventory dialog after a save), the new copy must not
// play it again: it is marked .kw-no-enter instead.

const MODAL_PARTS = '.modal-card, .modal-background';

// Whether root (or something in it) shows a modal right now: a card that is laid out, not display: none.
export function showsModal(root) {
  if (!root || typeof root.querySelectorAll !== 'function') return false;
  const cards = [...(root.matches?.('.modal-card') ? [root] : []), ...root.querySelectorAll('.modal-card')];
  return cards.some((card) => card.getClientRects().length > 0);
}

// Mark root's modal parts (root included) so they appear without the entrance.
export function holdStill(root) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  if (root.matches?.(MODAL_PARTS)) root.classList.add('kw-no-enter');
  root.querySelectorAll(MODAL_PARTS).forEach((part) => part.classList.add('kw-no-enter'));
}

if (typeof document !== 'undefined') {
  let pending = null;
  document.addEventListener('htmx:beforeSwap', (event) => {
    const target = event.detail.target;
    // An outerHTML swap replaces the target itself: its parent is where the new copy lands.
    pending = event.detail.shouldSwap !== false && showsModal(target) ? { target, parent: target.parentElement } : null;
  });
  document.addEventListener('htmx:afterSwap', () => {
    if (!pending) return;
    holdStill(pending.target.isConnected ? pending.target : pending.parent);
    pending = null;
  });
}
