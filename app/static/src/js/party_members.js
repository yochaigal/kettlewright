import { cardIn, isBusy, outdated, writeMember } from './live_card.js';
import { askServer, connection } from './live_connection.js';
import { initializeStatEditor, updateStatElement } from './quick_stats.js';

// Keep one authoritative snapshot, and preserve inputs while a player is editing.
const states = new WeakMap();
// What came for a member while one of its numbers was being edited: its card, or null when it has to be asked for.
const waiting = new WeakMap();

function stateFor(panel) {
  if (!states.has(panel)) states.set(panel, { loading: false, dirty: false });
  return states.get(panel);
}

const isHeld = (member) => [...member.querySelectorAll('form')].some(isBusy);

function updateMember(existing, incoming) {
  if (!isHeld(existing) && !existing.contains(document.activeElement)) {
    existing.replaceWith(incoming);
    return;
  }
  if (isHeld(existing)) waiting.set(existing, null);
  else waiting.delete(existing);
  existing.dataset.state = incoming.dataset.state;
  // Presence still updates while a stat is being edited.
  if (incoming.dataset.online !== undefined) existing.dataset.online = incoming.dataset.online;
  const oldStats = existing.querySelectorAll('.party-member-stat');
  incoming.querySelectorAll('.party-member-stat').forEach((stat, index) => {
    updateStatElement(oldStats[index], stat);
  });
  for (const selector of ['.party-member-identity', '.party-member-slots']) {
    const old = existing.querySelector(selector);
    if (!old.contains(document.activeElement)) old.replaceWith(incoming.querySelector(selector));
  }
}

/** Write a character's card in its place. False when the page has to ask for it. */
function showCard(panel, card) {
  const member = panel.querySelector(`[data-character-id="${card.id}"]`);
  if (!member || stateFor(panel).loading) return false;
  if (outdated(card)) {
    // A later save's came first: it is on show, or waits for an edit to end.
    if (!waiting.has(member)) return true;
    card = waiting.get(member);
  }
  if (!card || !writeMember(member, card, JSON.parse(panel.dataset.freeSlots))) return false;
  if (isHeld(member)) waiting.set(member, card);
  else waiting.delete(member);
  return true;
}

/** A party's characters changed: their cards came with the news (party_members_changed), or the page asks. */
export function updatePartyMembers({ party_id, cards }) {
  const panel = document.getElementById('party-members');
  if (!panel || String(party_id) !== panel.dataset.partyId) return undefined;
  const shown = cards?.map((card) => showCard(panel, card)) ?? [false];
  return shown.every(Boolean) ? undefined : refreshPartyMembers();
}

export async function refreshPartyMembers(partyId = null) {
  const panel = document.getElementById('party-members');
  if (!panel || (partyId !== null && String(partyId) !== panel.dataset.partyId)) return;
  const state = stateFor(panel);
  state.dirty = true;
  if (state.loading) return;
  state.loading = true;
  try {
    while (state.dirty && panel.isConnected) {
      state.dirty = false;
      const response = await fetch(panel.dataset.membersUrl, { cache: 'no-store' });
      if (!response.ok || response.redirected) {
        if (response.redirected || response.status === 404 || response.status === 403) {
          panel.querySelector('#party-members-content').replaceChildren();
        }
        throw new Error('Party refresh failed');
      }
      const template = document.createElement('template');
      // eslint-disable-next-line no-unsanitized/property -- same-origin HTML the server rendered and escaped
      template.innerHTML = await response.text();
      if (!panel.isConnected) return;
      const content = panel.querySelector('#party-members-content');
      const current = new Map(
        [...content.querySelectorAll('[data-character-id]')].map((member) => [member.dataset.characterId, member]),
      );
      // Reuse focused/unsaved rows; do not blur inputs on every socket event.
      const next = [...template.content.children];
      for (const incoming of next) {
        const existing = current.get(incoming.dataset.characterId);
        if (existing) {
          updateMember(existing, incoming);
          current.delete(incoming.dataset.characterId);
        } else {
          content.append(incoming);
        }
      }
      for (const removed of current.values()) removed.remove();
      // Remove an obsolete empty-state message when the first member joins.
      if (next.some((node) => node.dataset.characterId)) {
        content.querySelectorAll(':scope > p').forEach((node) => node.remove());
      } else {
        content.replaceChildren(...next);
      }
      applyConnectedFilter(panel);
    }
  } catch (_) {
    panel.querySelector('.party-members-status').textContent = panel.dataset.loadError;
  } finally {
    state.loading = false;
  }
}

// "Connected only" (#424): the Warden hides characters whose players do not have
// Kettlewright open. The members list marks each card data-online; the party
// actions' pickers follow it, so a hidden character is never ticked by default.
const connectedKey = (panel) => `party-connected-only-${panel.dataset.partyId}`;

function connectedOnly(panel) {
  return panel.querySelector('[data-connected-only]')?.getAttribute('aria-pressed') === 'true';
}

export function applyConnectedFilter(panel = document.getElementById('party-members')) {
  if (!panel) return;
  const enabled = connectedOnly(panel);
  panel.classList.toggle('party-connected-only', enabled);
  const offline = new Set(
    [...panel.querySelectorAll('[data-character-id][data-online="0"]')].map((member) => member.dataset.characterId),
  );
  const summary = panel.querySelector('.party-presence-summary');
  if (summary) {
    const total = panel.querySelectorAll('[data-character-id][data-online]').length;
    summary.hidden = !enabled;
    summary.textContent = summary.dataset.template
      .replace('%(connected)s', String(total - offline.size))
      .replace('%(hidden)s', String(offline.size));
  }
  document.querySelectorAll('.wilderness-choice input[name="participants"]').forEach((input) => {
    const hide = enabled && offline.has(input.value);
    const label = input.closest('.wilderness-choice');
    if (hide && !label.hidden) {
      input.dataset.wasChecked = String(input.checked);
      input.checked = false;
    } else if (!hide && label.hidden && input.dataset.wasChecked !== undefined) {
      input.checked = input.dataset.wasChecked === 'true';
    }
    label.hidden = hide;
    input.disabled = hide;
  });
}

/** Who has Kettlewright open (#424), which nobody is told of: the Warden's page asks, over its connection if it can. */
async function refreshPresence(panel) {
  const online = connection.live
    ? await askServer(connection.socket, 'online', Number(panel.dataset.partyId)).catch(() => null)
    : null;
  if (!online) {
    await refreshPartyMembers();
    return;
  }
  for (const member of panel.querySelectorAll('[data-online]')) {
    const isOnline = online.includes(Number(member.dataset.characterId));
    const mark = member.querySelector('.party-presence');
    member.dataset.online = isOnline ? '1' : '0';
    mark.classList.toggle('is-online', isOnline);
    mark.title = mark.firstElementChild.textContent = isOnline ? panel.dataset.connected : panel.dataset.notConnected;
  }
  applyConnectedFilter(panel);
}

/** The page is shown again and has missed no news: what nobody tells it of (data-recheck). */
export function recheckPartyMembers() {
  const panel = document.getElementById('party-members');
  if (panel?.dataset.recheck === undefined) return undefined;
  return panel.dataset.connected === undefined ? refreshPartyMembers() : refreshPresence(panel);
}

export function initializePartyMembers() {
  const panel = document.getElementById('party-members');
  if (!panel || panel.dataset.initialized) return;
  panel.dataset.initialized = 'true';
  const toggle = panel.querySelector('[data-connected-only]');
  if (toggle) {
    try {
      toggle.setAttribute('aria-pressed', String(localStorage.getItem(connectedKey(panel)) === 'on'));
    } catch (_) {
      /* Optional. */
    }
    toggle.addEventListener('click', () => {
      const enabled = !connectedOnly(panel);
      toggle.setAttribute('aria-pressed', String(enabled));
      try {
        localStorage.setItem(connectedKey(panel), enabled ? 'on' : 'off');
      } catch (_) {
        /* Optional. */
      }
      applyConnectedFilter(panel);
      if (enabled) refreshPresence(panel);
    });
    // Presence changes are not pushed: check again every 30 seconds while the page is visible.
    setInterval(() => {
      if (!document.hidden) refreshPresence(panel);
    }, 30000);
  }
  applyConnectedFilter(panel);

  initializeStatEditor(panel, {
    saved(form, response) {
      const card = cardIn(response, form.closest('.party-member').dataset.characterId);
      return card && showCard(panel, card) ? undefined : refreshPartyMembers();
    },
    left(form) {
      const member = form.closest('.party-member');
      const card = waiting.get(member);
      // A page that is told of every change has the rest already.
      if (connection.live && (!waiting.has(member) || (card && showCard(panel, card)))) return;
      refreshPartyMembers();
    },
  });
}
