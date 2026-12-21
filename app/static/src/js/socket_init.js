// this script is called from base.html

import socketNotificationManager from './socket_notifications.js';
import { initializeRollHistory, refreshRollHistory } from './party_roll_history.js';
import { initializeJournal, refreshJournal } from './party_journal.js';
import { initializePartyMembers, refreshPartyMembers } from './party_members.js';
import { initializeCharacterStats, refreshCharacterStats } from './character_stats.js';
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
window.addEventListener('pageshow', refreshRollHistory.bind(null, null));
window.addEventListener('pageshow', (event) => event.persisted && refreshJournal());
window.addEventListener('pageshow', refreshPartyMembers.bind(null, null));
window.addEventListener('pageshow', refreshCharacterStats.bind(null, null));
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refreshRollHistory();
  if (!document.hidden) refreshJournal();
  if (!document.hidden) refreshPartyMembers();
  if (!document.hidden) refreshCharacterStats();
});

// A dialog's form did what it asked (Spend and Collect, #638: the server's HX-Trigger): it closes and says what was done.
document.addEventListener('kw-dialog-done', (event) => {
  event.target.closest?.('dialog')?.close();
  if (event.detail?.message) notification.showNotification(event.detail.message);
});
