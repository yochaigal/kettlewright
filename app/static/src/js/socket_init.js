// this script is called from base.html

import socketNotificationManager from './socket_notifications.js';
import { initializeRollHistory } from './party_roll_history.js';
import { initializeJournal } from './party_journal.js';
import { initializePartyMembers } from './party_members.js';
import { initializeCharacterStats, showAnswer } from './character_stats.js';
import notification from './notification.js';

document.addEventListener('DOMContentLoaded', function () {
  socketNotificationManager.init();
  window.socketNotificationManager = socketNotificationManager;
  initializeRollHistory();
  initializeJournal();
  initializePartyMembers();
  initializeCharacterStats();
});

document.addEventListener('htmx:afterSettle', initializeRollHistory);
document.addEventListener('htmx:afterSettle', initializeJournal);
document.addEventListener('htmx:afterSettle', initializePartyMembers);
document.addEventListener('htmx:afterSettle', initializeCharacterStats);
window.addEventListener('pageshow', (event) => event.persisted && socketNotificationManager.catchUp());
document.addEventListener('visibilitychange', () => document.hidden || socketNotificationManager.catchUp());

// What the answer to a change brought instead of telling the sheet to ask (app/lib/live_card.py).
document.addEventListener('character-cards', (event) => showAnswer(event.detail.value));

// A dialog's form did what it asked (Spend and Collect, #638: the server's HX-Trigger): it closes and says what was done.
document.addEventListener('kw-dialog-done', (event) => {
  event.target.closest?.('dialog')?.close();
  if (event.detail?.message) notification.showNotification(event.detail.message);
});
