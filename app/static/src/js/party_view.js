import './monster_delete.js';
import utils from './utils.js';
import dice3d from './dice3d.js';
import notification from './notification.js';
import ownRolls from './own_rolls.js';
import { refreshJournal } from './party_journal.js';
import { applyConnectedFilter } from './party_members.js';
import { initializePartyPage, markBar } from './party_page.js';
import { refreshRollHistory } from './party_roll_history.js';
import { openSection, panelWith } from './party_sections.js';

window.KW_alert = utils.styledAlert;

// Dice on party storage items: a public roll in the party's history under the viewer's name, shown in 3D.
let itemRolling = false;
window.KW_rollDiceCallback = async (sides) => {
  const config = document.getElementById('party-item-roll');
  if (!config || itemRolling) return;
  itemRolling = true;
  try {
    const body = new URLSearchParams({
      dice: sides.map((side) => `d${side}`).join('+'),
      csrf_token: config.dataset.csrf,
      public_roll: 'on',
    });
    const result = await ownRolls.track(
      (async () => {
        const response = await fetch(config.dataset.url, { method: 'POST', body, cache: 'no-store' });
        if (!response.ok || response.redirected) throw new Error(config.dataset.error);
        return response.json();
      })(),
    );
    refreshRollHistory(party_id);
    // Once the dice settle, the result in words (the party's echo of this roll is not shown here).
    await dice3d.show(result);
    notification.showNotification(result.result);
  } catch (error) {
    notification.showNotification(error.message || config.dataset.error);
  } finally {
    itemRolling = false;
  }
};

// A double click must not roll twice.
document.addEventListener('submit', (event) => {
  const form = event.target.closest('form[data-submit-once]');
  if (!form) return;
  if (form.dataset.submitted) {
    event.preventDefault();
    return;
  }
  form.dataset.submitted = 'true';
  form.querySelectorAll('[type=submit]').forEach((button) => {
    button.disabled = true;
  });
});

// Storage dialogs open in the page flow; bring them fully into view, as on Edit party.
for (const name of ['item-edit', 'container-edit']) {
  document.body.addEventListener(name, () => {
    const card = document.getElementById('modal-card');
    if (card?.scrollIntoViewIfNeeded) card.scrollIntoViewIfNeeded();
    else card?.scrollIntoView({ block: 'nearest' });
  });
}

function updateWildernessAction(form) {
  const hasPC = Boolean(form.querySelector('input[name="participants"]:checked'));
  // Show the outcome of the current choices before anything is rolled or spent.
  const count = (name) => form.querySelectorAll(`input[name="${name}"]:checked`).length;
  const die = form.querySelector('[data-supply-die]');
  if (die) {
    const bonus = Math.min(4, Math.max(0, parseInt(form.elements.bonus.value, 10) || 0));
    die.textContent = hasPC ? 'd' + [4, 6, 8, 10, 12][Math.min(count('participants') - 1 + bonus, 4)] : '—';
  }
  const rations = form.querySelector('[data-camp-rations]');
  if (rations) rations.textContent = String(count('participants') + count('mounts'));
  const wrapper = form.querySelector('.wilderness-submit');
  wrapper.querySelector('button').disabled = !hasPC;
  if (hasPC) {
    wrapper.removeAttribute('title');
    wrapper.removeAttribute('aria-label');
    wrapper.removeAttribute('tabindex');
  } else {
    wrapper.title = wrapper.dataset.selectionHint;
    wrapper.setAttribute('aria-label', wrapper.dataset.selectionHint);
    wrapper.tabIndex = 0;
  }
  return hasPC;
}

// The actions' forms come with their section, when it is first opened.
for (const change of ['change', 'input']) {
  document.addEventListener(change, (event) => {
    const form = event.target.closest('.wilderness-form');
    if (form) updateWildernessAction(form);
  });
}
document.addEventListener('submit', (event) => {
  const form = event.target.closest('.wilderness-form');
  if (form && !updateWildernessAction(form)) event.preventDefault();
});

// Browsers may restore checkbox values when returning through history.
window.addEventListener('pageshow', () => {
  document.querySelectorAll('.wilderness-form').forEach(updateWildernessAction);
});

document.addEventListener('DOMContentLoaded', function () {
  initializePartyPage();
  const tabs = Array.from(document.querySelectorAll('#party-tabs [role="tab"]'));
  const panelOf = (tab) => document.getElementById(tab.getAttribute('aria-controls'));
  const live = { journal: refreshJournal, 'roll-history': refreshRollHistory };
  async function open(tab) {
    const panel = panelOf(tab);
    if (!(await openSection(panel, live[panel.id]))) return;
    applyConnectedFilter();
    panel.querySelectorAll('.wilderness-form').forEach(updateWildernessAction);
  }
  async function selectTab(tab) {
    tabs.forEach((item) => {
      const selected = item === tab;
      item.setAttribute('aria-selected', String(selected));
      item.tabIndex = selected ? 0 : -1;
      panelOf(item).hidden = !selected;
    });
    markBar(tab.id);
    await open(tab);
  }
  async function restoreTab() {
    // A link to a dialog (#travel, from a party map) shows the tab it is in; the dialog opens itself. A link to
    // something else in a tab (#journal-entry-12, from the calendar) shows its tab and scrolls to it.
    const id = location.hash.slice(1);
    const panel = panelWith(id, tabs.map(panelOf)) || document.getElementById(id)?.closest('.party-tab-panel');
    await selectTab(tabs.find((tab) => panelOf(tab) === panel) || tabs[0]);
    if (panel && id !== panel.id) document.getElementById(id)?.scrollIntoView({ block: 'start' });
  }
  if (tabs.length) {
    restoreTab();
    window.addEventListener('hashchange', restoreTab);
    // Asked for as the finger goes down, on its tab or on the phone's bar: often there by the time the click is done.
    document.addEventListener('pointerdown', ({ target }) => {
      const pressed = target.closest('[role="tab"], [data-party-tab]');
      const tab = pressed && tabs.find((item) => item === pressed || item.id === pressed.dataset.partyTab);
      if (tab) open(tab);
    });
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => {
        selectTab(tab);
        history.replaceState(null, '', '#' + tab.getAttribute('aria-controls'));
      });
      tab.addEventListener('keydown', (event) => {
        let target;
        if (event.key === 'ArrowRight' || event.key === 'ArrowDown') target = tabs[(index + 1) % tabs.length];
        if (event.key === 'ArrowLeft' || event.key === 'ArrowUp')
          target = tabs[(index + tabs.length - 1) % tabs.length];
        if (event.key === 'Home') target = tabs[0];
        if (event.key === 'End') target = tabs[tabs.length - 1];
        if (!target) return;
        event.preventDefault();
        target.click();
        target.focus();
      });
    });
  }

  // prepare join code button
  if (document.getElementById('join-code-button')) {
    document.getElementById('join-code-button').addEventListener('click', function () {
      navigator.clipboard.writeText(joinCode).then(
        function () {
          utils.styledAlert('Party join code', 'Party join code copied to clipboard', '#party-form');
        },
        function (err) {
          console.error('Could not copy text: ', err);
        },
      );
    });
  }
});
