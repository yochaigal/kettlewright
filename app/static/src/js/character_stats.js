import { conditionsWith, gameSystem, ZERO_HP } from '#kettlewright';
import { cardIn, outdated, writeSheet } from './live_card.js';
const states = new WeakMap();
const valueOf = (input) => (input.type === 'checkbox' ? String(Number(input.checked)) : input.value);
const savedValueOf = (input) => (input.type === 'checkbox' ? String(Number(input.defaultChecked)) : input.defaultValue);
const stateFor = (panel) => {
  if (!states.has(panel))
    states.set(panel, { loading: false, dirty: false, saving: false, revision: 0, card: null, queue: new Map() });
  return states.get(panel);
};

function updateButtons(panel) {
  panel.querySelectorAll('.stat-stepper').forEach((stepper) => {
    const input = stepper.querySelector('input');
    stepper.querySelectorAll('[data-step]').forEach((button) => {
      button.disabled =
        Number(button.dataset.step) < 0
          ? Number(input.value) <= Number(input.min)
          : Number(input.value) >= Number(input.max);
    });
  });
}

/** Whether a party's change (party_members_changed) may be about the sheet on this page: it names the characters. */
export function changesCharacter(data, panel = document.getElementById('character-quick-stats')) {
  if (!panel) return false;
  const id = panel.dataset.characterId;
  // A pet's or hireling's sheet has none: what changes in it is told apart (party_actors_changed), but not who left.
  return id ? !data.characters || data.characters.map(String).includes(id) : data.members !== false;
}

/** Write the character's card in the sheet. False when the sheet has to ask. */
function showCard(panel, cards) {
  const card = cards?.find(({ id }) => String(id) === panel.dataset.characterId);
  const state = stateFor(panel);
  if (!card || state.loading) return false;
  if (outdated(card)) return true;
  if (state.saving) {
    state.card = card; // Written when the sheet's own changes are saved.
    return true;
  }
  if (!writeSheet(panel, card)) return false;
  updateButtons(panel);
  return true;
}

/** A party's characters changed (party_members_changed), maybe this sheet's: its card came with the news, or it asks. */
export function updateCharacterStats(data) {
  const panel = document.getElementById('character-quick-stats');
  if (!changesCharacter(data, panel) || showCard(panel, data.cards)) return undefined;
  return refreshCharacterStats(data.party_id);
}

/** The cards that came with the answer to an htmx request, which would otherwise have told the sheet to ask. */
export function showAnswer(cards) {
  const panel = document.getElementById('character-quick-stats');
  if (!panel || !showCard(panel, cards)) window.htmx.trigger(document.body, 'refresh-stats');
}

export async function refreshCharacterStats(partyId = null) {
  const panel = document.getElementById('character-quick-stats');
  if (
    !panel ||
    panel.dataset.generatedPreview === 'true' ||
    (partyId !== null && String(partyId) !== panel.dataset.partyId)
  )
    return;
  const state = stateFor(panel);
  state.dirty = true;
  if (state.loading || state.saving) return;
  state.loading = true;
  try {
    while (state.dirty && panel.isConnected && !state.saving) {
      state.dirty = false;
      const revision = state.revision;
      const response = await fetch(panel.dataset.statsUrl, { cache: 'no-store' });
      if (!response.ok || response.redirected) throw new Error('Stats refresh failed');
      const template = document.createElement('template');
      // eslint-disable-next-line no-unsanitized/property -- same-origin HTML the server rendered and escaped
      template.innerHTML = await response.text();
      if (!panel.isConnected) return;
      // A snapshot requested before a write must never overwrite its result.
      if (revision !== state.revision || state.saving) {
        state.dirty = true;
        continue;
      }
      const incoming = template.content.querySelector('#character-quick-stats');
      panel.dataset.partyId = incoming.dataset.partyId;
      if (incoming.dataset.state !== undefined) panel.dataset.state = incoming.dataset.state;
      incoming.querySelectorAll('.stats-stats-container > [id], .character-stat-toolbar > [id]').forEach((stat) => {
        const existing = panel.querySelector(`#${stat.id}`);
        if (!existing) return;
        if (existing.querySelector('.sheet-stat-form')) {
          stat.querySelectorAll('.sheet-stat-form').forEach((nextForm) => {
            const field = nextForm.elements.stat.value;
            const form = [...existing.querySelectorAll('.sheet-stat-form')].find(
              (item) => item.elements.stat.value === field,
            );
            const input = form.elements.value;
            const next = nextForm.elements.value;
            if (!form.dataset.edited) {
              if (input.type === 'checkbox') input.checked = input.defaultChecked = next.checked;
              else input.value = input.defaultValue = next.value;
            }
            if (input.type !== 'checkbox') input.max = next.max;
          });
          const warning = existing.querySelector('.stat-warning');
          if (warning) warning.replaceChildren(...stat.querySelector('.stat-warning').childNodes);
        } else if (stat.id === 'character-rest-container') {
          // Preserve the request source while an HTMX confirmation is open.
          const button = existing.querySelector('button');
          if (button) button.disabled = stat.querySelector('button').disabled;
        } else existing.replaceWith(stat);
      });
      const badge = document.getElementById('character-dead-badge');
      if (badge) badge.replaceChildren(incoming.querySelector('[data-dead-badge]').content.cloneNode(true));
      updateButtons(panel);
    }
  } catch (_) {
    panel.querySelector('.quick-stats-status').textContent = panel.dataset.loadError;
  } finally {
    state.loading = false;
  }
}

/** A pet's, hireling's or monster's sheet, when those of its party change (party_actors_changed). */
export function refreshCompanionStats(partyId) {
  const panel = document.getElementById('character-quick-stats');
  if (!panel || panel.dataset.characterId) return undefined;
  return refreshCharacterStats(panel.dataset.partyId === 'None' ? null : partyId); // A hireling's pet doesn't say its party.
}

export function initializeCharacterStats() {
  const panel = document.getElementById('character-quick-stats');
  if (!panel || panel.dataset.generatedPreview === 'true' || panel.dataset.initialized) return;
  panel.dataset.initialized = 'true';
  const state = stateFor(panel);
  const status = panel.querySelector('.quick-stats-status');
  function markEdited(form) {
    const input = form.elements.value;
    if (valueOf(input) === savedValueOf(input)) delete form.dataset.edited;
    else form.dataset.edited = 'true';
    updateButtons(panel);
  }
  async function save(form) {
    if (!form.reportValidity()) return;
    const field = form.elements.stat.value;
    const input = form.elements.value;
    // Queue even a return to the original value if an earlier write is pending.
    if (!form.dataset.edited && !state.saving) return;
    state.queue.set(field, { form, value: valueOf(input) });
    state.revision++;
    if (state.saving) return;
    state.saving = true;
    const rest = panel.querySelector('#character-rest-container button');
    const couldRest = rest && !rest.disabled;
    if (rest) rest.disabled = true;
    let conditionsChanged = false;
    let goldChanged = false;
    while (state.queue.size && panel.isConnected) {
      const [field, change] = state.queue.entries().next().value;
      state.queue.delete(field);
      const body = new FormData(change.form);
      body.set('value', change.value);
      try {
        const response = await fetch(change.form.action, { method: 'POST', body });
        if (!response.ok || response.redirected) {
          const error = await response.json().catch(() => ({}));
          throw new Error(error.error || panel.dataset.saveError);
        }
        const input = change.form.elements.value;
        if (input.type === 'checkbox') input.defaultChecked = change.value === '1';
        else input.defaultValue = change.value;
        // A maximum decrease also clamps current, atomically on the server.
        if (field.endsWith('_max')) {
          const current = panel.querySelector(`#character-quick-${field.slice(0, -4)}`);
          current.max = change.value;
          if (!current.form.dataset.edited && Number(current.value) > Number(change.value)) {
            current.value = current.defaultValue = change.value;
          }
        }
        markEdited(change.form);
        const card = cardIn(response, panel.dataset.characterId);
        if (card && !outdated(card)) state.card = card;
        conditionsChanged ||= conditionsWith(ZERO_HP).includes(field); // Panicked in Cairn (kettlewright).
        // Coins can take a slot (#507), and a capacity can come from a stat (Strength + 8, kettlewright).
        goldChanged ||= field === 'gold' || field === gameSystem().inventory.capacity_from?.[0];
        status.textContent = '';
      } catch (error) {
        status.textContent = error.message || panel.dataset.saveError;
        change.form.dataset.edited = 'true';
        // Keep drafts visible; a later change or Enter retries the field.
        state.queue.clear();
        state.dirty = true;
        break;
      }
    }
    state.saving = false;
    const { card } = state;
    state.card = null;
    if (!state.dirty && card && writeSheet(panel, card)) {
      if (rest) rest.disabled = !couldRest;
      updateButtons(panel);
    } else await refreshCharacterStats();
    // 100gp or more takes a slot in the main inventory (#507).
    if (goldChanged) window.htmx?.trigger(document.body, 'refresh-inventory');
    if (conditionsChanged)
      document.dispatchEvent(
        new CustomEvent('character-section-saved', {
          detail: { section: 'stats', partyId: panel.dataset.partyId === 'None' ? null : panel.dataset.partyId },
        }),
      );
  }
  panel.addEventListener('input', (event) => {
    const form = event.target.closest('.sheet-stat-form');
    if (form) markEdited(form);
  });
  panel.addEventListener('change', (event) => {
    const form = event.target.closest('.sheet-stat-form');
    if (form) {
      markEdited(form);
      save(form);
    }
  });
  panel.addEventListener('click', (event) => {
    const button = event.target.closest('[data-step]');
    if (!button) return;
    const form = button.closest('form');
    const input = form.elements.value;
    if (!input.validity.valid) {
      input.reportValidity();
      return;
    }
    input.stepUp(Number(button.dataset.step));
    markEdited(form);
    save(form);
  });
  panel.addEventListener('submit', (event) => {
    if (!event.target.matches('.sheet-stat-form')) return;
    event.preventDefault();
    save(event.target);
  });
  panel.addEventListener('keydown', (event) => {
    const form = event.target.closest('.sheet-stat-form');
    if (event.key !== 'Escape' || !form || state.saving) return;
    const input = form.elements.value;
    if (input.type === 'checkbox') input.checked = input.defaultChecked;
    else input.value = input.defaultValue;
    markEdited(form);
    input.blur();
    refreshCharacterStats();
  });
  updateButtons(panel);
}
