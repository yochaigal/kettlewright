import diceModal from './dice_modal.js';
import notification from './notification.js';
import ownRolls from './own_rolls.js';
import { refreshRollHistory } from './party_roll_history.js';
import { saveDie } from '#kettlewright';

const panel = document.getElementById('warden-dice');
const form = document.getElementById('warden-dice-form');
const publicToggle = document.getElementById('warden-public-roll');
let rolling = false;
let monster = null,
  save = null;

// Public roll (#539): a monster's attack or save is combat, so public unless the Warden turned it off; the Warden's
// own dice are private unless turned on. Each remembers the Warden's last choice (this browser).
export const PUBLIC_DEFAULTS = { monster: true, warden: false };
const publicKey = (kind) => `warden-public-${kind}`;
export function publicPreference(kind, storage = globalThis.localStorage) {
  try {
    const saved = storage?.getItem(publicKey(kind));
    if (saved === 'true' || saved === 'false') return saved === 'true';
  } catch (_) {
    /* Optional preference. */
  }
  return PUBLIC_DEFAULTS[kind];
}
export function rememberPublic(kind, value, storage = globalThis.localStorage) {
  try {
    storage?.setItem(publicKey(kind), String(Boolean(value)));
  } catch (_) {
    /* Optional preference. */
  }
}
const rollKind = () => (monster ? 'monster' : 'warden');
function updatePublicToggle() {
  publicToggle.disabled = !form.elements.party_id.value;
  publicToggle.checked = !publicToggle.disabled && publicPreference(rollKind());
}
publicToggle.addEventListener('change', () => rememberPublic(rollKind(), publicToggle.checked));

// Callers show the result (diceModal.showResult animates it), so this only rolls and records.
export async function requestWardenRoll(kind, dice = '') {
  if (rolling) throw new Error(panel.dataset.error);
  rolling = true;
  const buttons = panel.querySelectorAll('button');
  buttons.forEach((button) => {
    button.disabled = true;
  });
  const body = new FormData(form);
  body.set('kind', kind);
  body.set('dice', dice);
  if (monster) body.set('companion_id', monster.dataset.monsterRoll);
  if (save) body.set('save', save);
  try {
    // The dice dialog shows the result: the party's echo of it is not shown again (own_rolls.js).
    const result = await ownRolls.track(
      (async () => {
        const response = await fetch(monster ? monster.dataset.rollUrl : panel.dataset.rollUrl, {
          method: 'POST',
          body,
          cache: 'no-store',
        });
        if (response.redirected) throw new Error(panel.dataset.error);
        const rolled = await response.json();
        if (!response.ok) throw new Error(rolled.error || panel.dataset.error);
        return rolled;
      })(),
    );
    if (body.get('party_id')) refreshRollHistory(body.get('party_id'));
    return result;
  } finally {
    rolling = false;
    save = null;
    buttons.forEach((button) => {
      button.disabled = false;
    });
  }
}

diceModal.initialize((dice) => requestWardenRoll('dice', dice));
diceModal.setMode('party');
document.getElementById('warden-dice-button')?.addEventListener('click', () => {
  monster = null;
  save = null;
  updatePublicToggle();
  diceModal.showDiceModal();
});
document.addEventListener('click', async (event) => {
  // A procedure's Warden roll on the party page (kettlewright: the system's procedures).
  const procedure = event.target.closest('[data-procedure-roll]');
  if (procedure?.dataset?.procedureRoll) {
    if (rolling) return;
    monster = null;
    save = null;
    updatePublicToggle();
    diceModal.showDiceModal();
    await wardenRoll(procedure, procedure.dataset.procedureRoll);
    return;
  }
  const button = event.target.closest('[data-monster-roll]');
  if (!button || rolling) return;
  monster = button;
  save = button.dataset.save || null;
  updatePublicToggle();
  diceModal.showDiceModal();
  if (button.dataset.dice || save) {
    const dice = save ? `d${saveDie()}` : button.dataset.dice;
    const label = button.textContent?.trim() || dice;
    diceModal.showRolling(label, dice);
    try {
      await diceModal.showResult(await requestWardenRoll('dice', dice), { label });
    } catch (error) {
      diceModal.showError(error.message);
      notification.showNotification(error.message);
    }
  }
});
// A Warden roll of the system's (the dice dialog's, or a procedure's on the party page, kettlewright): its dice
// (data-dice, e.g. 'd6+d6') animate while the server rolls.
async function wardenRoll(button, key) {
  const label = (button.querySelector?.('span') || button).textContent?.trim() || '';
  try {
    monster = null;
    save = null;
    diceModal.showRolling(label, button.dataset.dice || 'd6');
    await diceModal.showResult(await requestWardenRoll(key), { label });
  } catch (error) {
    diceModal.showError(error.message);
    notification.showNotification(error.message);
  }
}
panel.querySelectorAll('[data-warden-roll]').forEach((button) => {
  button.addEventListener('click', () => wardenRoll(button, button.dataset.wardenRoll));
});

// Remember the selected active party for the next Tools visit.
const select = document.getElementById('warden-roll-party');
if (select) {
  try {
    const active = localStorage.getItem('warden-roll-party');
    if ([...select.options].some((option) => option.value === active)) select.value = active;
  } catch (_) {
    /* Optional preference. */
  }
  select.addEventListener('change', () => {
    try {
      localStorage.setItem('warden-roll-party', select.value);
    } catch (_) {
      /* Optional preference. */
    }
    updatePublicToggle();
  });
} else {
  try {
    localStorage.setItem('warden-roll-party', form.elements.party_id.value);
  } catch (_) {
    /* Optional preference. */
  }
}
updatePublicToggle();
