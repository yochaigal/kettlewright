import { refreshPartyContent } from './campaign_live.js';
import { askServer, connection, createRevision } from './live_connection.js';
import notification from './notification.js';
import ownRolls from './own_rolls.js';
import { refreshRollHistory } from './party_roll_history.js';
import { refreshJournal } from './party_journal.js';
import { refreshPartyMembers } from './party_members.js';
import { changesCharacter, refreshCharacterStats, refreshCompanionStats } from './character_stats.js';

// The news of a change, and what of it a page that shows it asks for again. The server counts the same (revisions.py).
export const NEWS = {
  roll_history_changed: ({ party_id }) => refreshRollHistory(party_id),
  journal_changed: ({ party_id }) => refreshJournal(party_id),
  campaign_content_changed: ({ party_id }) => refreshPartyContent(party_id),
  party_actors_changed: ({ party_id }) => refreshCompanionStats(party_id),
  party_members_changed(data) {
    // data.members: someone joined or left, which can change what the party's wiki shows; HP or items can't.
    if (data.members !== false) refreshPartyContent(data.party_id);
    refreshPartyMembers(data.party_id);
    if (changesCharacter(data)) refreshCharacterStats(data.party_id);
  },
};

function refreshAll() {
  refreshRollHistory();
  refreshJournal();
  refreshPartyMembers();
  refreshCharacterStats();
  refreshPartyContent();
}

// What nobody tells this page of (data-recheck): the sheet of someone at another table, or who has Kettlewright open.
const rechecks = (id) => document.getElementById(id)?.dataset.recheck !== undefined;

const REFUSALS = 5;

const socketNotificationManager = {
  socket: null,
  revision: createRevision(),
  refusals: 0,

  init() {
    this.revision.set(document.querySelector('meta[name="live-revision"]')?.content);
    this.connectSocket();
    // Presence heartbeat (#424): Wardens can see who has Kettlewright open.
    // The server counts a player as connected for a while after the last beat.
    setInterval(() => {
      if (this.socket?.connected) this.socket.emit('presence');
    }, 30000);
  },

  // One connection for as long as the page is open. When it breaks (the server restarts, the phone was asleep),
  // Socket.IO makes it again by itself, however long that takes.
  connectSocket() {
    this.socket = io({
      transports: ['websocket'],
      upgrade: false,
      forceNew: true,
      reconnectionDelay: 1000,
      reconnectionDelayMax: 10000,
      timeout: 10000,
      auth: (answer) => answer({ seen: String(this.revision) }),
    });
    this.initializeSocketListeners();
  },

  // The server said no (the session has ended, say), which Socket.IO takes as final: a few tries more, each on a new
  // connection.
  tryAgain() {
    if (this.refusals >= REFUSALS) {
      console.error('Max connection attempts reached. Please try again later.');
      return;
    }
    this.refusals += 1;
    this.socket.disconnect();
    setTimeout(() => this.socket.connect(), 5000);
  },

  initializeSocketListeners() {
    this.socket.on('connect', () => {
      console.log('Connected to Flask server');
      this.refusals = 0;
      connection.live = true;
      if (rechecks('character-quick-stats')) refreshCharacterStats();
    });

    // Something changed after the page was made, or while it wasn't connected.
    this.socket.on('missed', (revision) => {
      if (document.hidden) return; // It asks when it is shown (catchUp).
      this.revision.set(revision);
      refreshAll();
    });

    // A tab nobody is looking at leaves its news uncounted: when it is shown, it has missed something and asks once.
    for (const [event, refresh] of Object.entries(NEWS)) {
      this.socket.on(event, (data) => {
        if (document.hidden) return;
        this.revision.told();
        refresh(data);
      });
    }

    this.socket.on('connect_error', (error) => {
      console.error('Connection error:', error);
      if (this.socket.io.engine?.readyState === 'open') this.tryAgain(); // It is there, and refused.
    });

    this.socket.on('disconnect', (reason) => {
      console.log('Disconnected from Flask server:', reason);
      connection.live = false;
      if (reason === 'io server disconnect') this.tryAgain();
    });

    this.socket.on('rate_limited', (data) => {
      notification.showNotification(data.message);
    });

    this.socket.on('dice_rolled', (data) => {
      // Everyone's public rolls; this tab's own roll was already shown its own way (own_rolls.js).
      ownRolls.receive(data, (message) => notification.showNotification(message));
    });
  },

  // The tab is shown again: the server says whether it has missed anything. Without a connection it asks for everything.
  async catchUp() {
    if (this.socket?.connected) {
      const now = await askServer(this.socket, 'seen', String(this.revision), 3000).catch(() => '');
      if (now === true) {
        if (rechecks('party-members')) refreshPartyMembers();
        if (rechecks('character-quick-stats')) refreshCharacterStats();
        return;
      }
      this.revision.set(now);
    }
    refreshAll();
  },

  rollDice(dice, partyId, characterId, companionId = null, save = null) {
    return new Promise((resolve, reject) => {
      if (!this.socket?.connected) {
        reject(new Error('Unable to roll dice. Please check your connection.'));
        return;
      }
      const timer = setTimeout(() => {
        reject(new Error('No response received. Check the party roll history before rolling again.'));
      }, 5000);
      this.socket.emit(
        'roll_dice',
        {
          dice,
          party_id: partyId,
          character_id: characterId,
          companion_id: companionId,
          ...(save ? { save } : {}),
        },
        (response) => {
          clearTimeout(timer);
          if (!response || response.error) {
            reject(new Error(response?.error || 'Unable to roll dice. Please try again.'));
          } else {
            resolve(response);
          }
        },
      );
    });
  },
};

export default socketNotificationManager;
