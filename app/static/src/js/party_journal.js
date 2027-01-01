// The party journal (#655), on the party page's Journal tab: the composer opens in place above the entries and keeps
// its draft on this device; the entries refresh when anyone in the party changes the journal; long entries fold.
import { draftKey, hasWords, latestId, newCount, readDraft, seenKey, writeDraft } from './journal-draft.js';

const states = new WeakMap();

function storage() {
  try {
    return globalThis.localStorage;
  } catch (_) {
    return null;
  }
}

function load(key) {
  try {
    return JSON.parse(storage()?.getItem(key) || 'null');
  } catch (_) {
    return null;
  }
}

function save(key, value) {
  try {
    if (value === null) storage()?.removeItem(key);
    else storage()?.setItem(key, JSON.stringify(value));
  } catch (_) {
    // Private mode or a full store: the draft just isn't kept.
  }
}

function keys(panel) {
  return {
    draft: draftKey(panel.dataset.partyId, panel.dataset.userId),
    seen: seenKey(panel.dataset.partyId, panel.dataset.userId),
  };
}

// "Another day…" shows the calendar's own controls; any other day hides them.
function showOtherDay(select) {
  const other = select.closest('.journal-day-pick')?.querySelector('.journal-day-other');
  if (other) other.hidden = select.value !== 'other';
}

function openComposer(panel, focus = true) {
  const composer = panel.querySelector('.journal-composer');
  const form = composer?.querySelector('.journal-form');
  if (!form) return;
  form.hidden = false;
  composer.classList.add('is-open');
  composer.querySelector('.journal-compose-start').setAttribute('aria-expanded', 'true');
  form.querySelectorAll('.journal-day-select').forEach(showOtherDay);
  if (focus) form.querySelector('textarea')?.focus();
}

function closeComposer(panel) {
  const composer = panel.querySelector('.journal-composer');
  const form = composer?.querySelector('.journal-form');
  if (!form) return;
  form.hidden = true;
  composer.classList.remove('is-open');
  const start = composer.querySelector('.journal-compose-start');
  start.setAttribute('aria-expanded', 'false');
  start.focus();
}

// Long entries fold behind Read more, all but the newest. Measured once the tab shows (a hidden tab has no height).
// Kept in data attributes: htmx puts back the classes of elements with an id as it settles a swap.
function fold(panel) {
  const entries = [...panel.querySelectorAll('#journal-entries .journal-entry')];
  entries.forEach((entry, index) => {
    const text = entry.querySelector('.journal-entry-text');
    const more = entry.querySelector('.journal-more');
    if (!text || !more || entry.dataset.folded || !text.offsetHeight) return;
    entry.dataset.folded = 'true';
    const line = parseFloat(getComputedStyle(text).lineHeight) || 24;
    if (index === 0 || text.scrollHeight <= line * 13) return;
    entry.dataset.long = 'true';
    more.hidden = false;
  });
}

function localizeTimes(panel) {
  panel.querySelectorAll('#journal-entries time[datetime]').forEach((time) => {
    const when = new Date(time.dateTime);
    if (Number.isNaN(when.getTime())) return;
    time.textContent = when.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
    time.title = when.toLocaleString();
  });
}

function entryList(panel) {
  return [...panel.querySelectorAll('#journal-entries .journal-entry[data-id]')].map((entry) => ({
    id: Number(entry.dataset.id),
    mine: entry.hasAttribute('data-mine'),
  }));
}

function filtered(panel) {
  return Boolean(panel.querySelector('#journal-state [name="by"]')?.value);
}

// The tab (and the phone's bar) says how many entries are new since this reader last opened it (not their own);
// opening it clears that.
function markNew(panel, entries) {
  const badges = document.querySelectorAll('.journal-new');
  const tab = document.getElementById('journal-tab');
  if (!badges.length || !tab) return;
  const key = keys(panel).seen;
  const stored = load(key);
  const latest = latestId(entries);
  if (stored === null || tab.getAttribute('aria-selected') === 'true') {
    save(key, Math.max(latest, stored || 0));
    badges.forEach((badge) => (badge.hidden = true));
    return;
  }
  const count = newCount(entries, stored);
  badges.forEach((badge) => {
    badge.textContent = count > 19 ? '20+' : String(count);
    badge.hidden = count === 0;
  });
}

function decorate(panel) {
  localizeTimes(panel);
  fold(panel);
  if (!filtered(panel)) markNew(panel, entryList(panel));
}

// Until the tab is first opened, its panel only has the numbers of the newest entries by others (data-latest).
function markLatest(panel) {
  if (panel?.dataset.latest)
    markNew(
      panel,
      JSON.parse(panel.dataset.latest).map((id) => ({ id, mine: false })),
    );
}

let asked = 0;

async function refreshLatest(panel) {
  const turn = (asked += 1);
  const response = await fetch(panel.dataset.latestUrl, { cache: 'no-store' }).catch(() => null);
  if (!response?.ok || response.redirected) return;
  const { entries } = await response.json();
  if (turn !== asked || document.getElementById('party-journal')) return;
  panel.dataset.latest = JSON.stringify(entries);
  markLatest(panel);
}

function entriesUrl(panel) {
  const params = new URLSearchParams();
  panel.querySelectorAll('#journal-state input').forEach((input) => {
    if (input.value) params.set(input.name, input.value);
  });
  const query = params.toString();
  return panel.dataset.entriesUrl + (query ? `?${query}` : '');
}

export function refreshJournal(partyId = null) {
  const panel = document.getElementById('party-journal') || document.getElementById('journal');
  if (!panel?.dataset.partyId || (partyId !== null && String(partyId) !== panel.dataset.partyId)) return;
  if (panel.id === 'journal') {
    refreshLatest(panel);
    return;
  }
  if (!globalThis.htmx) return;
  const state = states.get(panel);
  // Never pull an entry out from under its writer: wait until they save or cancel.
  if (panel.querySelector('#journal-entries .journal-edit')) {
    if (state) state.pending = true;
    return;
  }
  globalThis.htmx
    .ajax('GET', entriesUrl(panel), { target: '#journal-entries', swap: 'innerHTML' })
    .catch(() => showError(panel, panel.dataset.loadError));
}

function showError(panel, message) {
  const error = panel.querySelector('.journal-error');
  if (!error) return;
  error.textContent = message;
  error.hidden = !message;
}

async function cancel(panel, form) {
  const draft = readDraft(form.elements);
  if (hasWords(draft)) {
    const { styledConfirm } = await import('./utils.js'); // Already loaded on the party page (party_view.js).
    const answer = await styledConfirm(
      panel.dataset.discardTitle,
      panel.dataset.discard,
      panel.dataset.discardTitle,
      panel.dataset.keep,
    );
    if (!answer.isConfirmed) return;
  }
  save(keys(panel).draft, null);
  form.reset();
  form.querySelectorAll('.journal-day-select').forEach(showOtherDay);
  closeComposer(panel);
}

export function initializeJournal() {
  const panel = document.getElementById('party-journal');
  if (!panel) markLatest(document.getElementById('journal'));
  if (!panel || states.has(panel)) return;
  const state = { pending: false };
  states.set(panel, state);
  const form = panel.querySelector('#journal-form');
  const { draft: key } = keys(panel);

  if (form) {
    const kept = load(key);
    if (kept) writeDraft(form.elements, kept);
    if (hasWords(kept) || panel.querySelector('.journal-composer[data-open]')) openComposer(panel, false);
    panel.querySelector('.journal-compose-start')?.addEventListener('click', () => openComposer(panel));
    form.querySelector('.journal-cancel')?.addEventListener('click', () => cancel(panel, form));
    form.addEventListener('input', () => save(key, readDraft(form.elements)));
    form.addEventListener('change', () => save(key, readDraft(form.elements)));
    form.addEventListener('htmx:afterRequest', (event) => {
      if (event.detail.elt !== form) return;
      if (!event.detail.successful) {
        showError(panel, panel.dataset.saveError);
        return;
      }
      showError(panel, '');
      save(key, null);
      form.reset();
      form.querySelectorAll('.journal-day-select').forEach(showOtherDay);
      closeComposer(panel);
    });
  }

  panel.addEventListener('change', (event) => {
    if (event.target.matches?.('.journal-day-select')) showOtherDay(event.target);
  });
  panel.addEventListener('click', (event) => {
    const more = event.target.closest?.('.journal-more');
    if (!more) return;
    const entry = more.closest('.journal-entry');
    const open = entry.toggleAttribute('data-expanded');
    more.setAttribute('aria-expanded', String(open));
    more.textContent = open ? more.dataset.less : more.dataset.more;
  });
  panel.addEventListener('htmx:afterSettle', (event) => {
    if (event.detail.target?.id !== 'journal-entries') return;
    panel.querySelectorAll('#journal-entries .journal-day-select').forEach(showOtherDay);
    decorate(panel);
    if (state.pending && !panel.querySelector('#journal-entries .journal-edit')) {
      state.pending = false;
      refreshJournal(panel.dataset.partyId);
    }
  });
  panel.addEventListener('htmx:responseError', () => showError(panel, panel.dataset.saveError));

  // Opening the tab clears its count of new entries, and gives long entries their height to measure.
  const tab = document.getElementById('journal-tab');
  if (tab) {
    new MutationObserver(() => decorate(panel)).observe(tab, { attributes: true, attributeFilter: ['aria-selected'] });
  }
  if (globalThis.ResizeObserver) {
    const sized = new ResizeObserver(() => fold(panel));
    sized.observe(panel);
  }
  decorate(panel);
}
