import { connection, refreshPartyContent } from './campaign_live.js';
import notification from './notification.js';
import ownRolls from './own_rolls.js';
import { refreshRollHistory } from './party_roll_history.js';
import { refreshJournal } from './party_journal.js';
import { refreshPartyMembers } from './party_members.js';
import { changesCharacter, refreshCharacterStats } from './character_stats.js';

const socketNotificationManager = {
  socket: null,
  notifications: [],
  connectionAttempts: 0,
  maxConnectionAttempts: 5,

  init() {
    this.connectSocket();
    // Presence heartbeat (#424): Wardens can see who has Kettlewright open.
    // The server counts a player as connected for a while after the last beat.
    setInterval(() => {
      if (this.socket?.connected) this.socket.emit('presence');
    }, 30000);
  },

  connectSocket() {
    if (this.connectionAttempts >= this.maxConnectionAttempts) {
      console.error('Max connection attempts reached. Please try again later.');
      return;
    }

    this.socket = io({
      transports: ['websocket'],
      upgrade: false,
      forceNew: true,
      reconnection: true,
      reconnectionAttempts: 3,
      timeout: 10000,
    });

    this.initializeSocketListeners();
    this.connectionAttempts++;
  },

  initializeSocketListeners() {
    this.socket.on('connect', () => {
      console.log('Connected to Flask server');
      this.connectionAttempts = 0;
      connection.live = true;
      this.registerUser();
      refreshRollHistory();
      refreshPartyMembers();
      refreshCharacterStats();
      refreshPartyContent();
    });

    this.socket.on('connect_error', (error) => {
      console.error('Connection error:', error);
      setTimeout(() => this.connectSocket(), 5000);
    });

    this.socket.on('disconnect', (reason) => {
      console.log('Disconnected from Flask server:', reason);
      connection.live = false;
      if (reason === 'io server disconnect') {
        // the disconnection was initiated by the server, reconnect manually
        setTimeout(() => this.connectSocket(), 5000);
      }
    });

    this.socket.on('rate_limited', (data) => {
      notification.showNotification(data.message);
    });

    this.socket.on('dice_rolled', (data) => {
      // Everyone's public rolls; this tab's own roll was already shown its own way (own_rolls.js).
      ownRolls.receive(data, (message) => notification.showNotification(message));
    });
    this.socket.on('campaign_content_changed', (data) => {
      refreshPartyContent(data.party_id);
    });
    this.socket.on('roll_history_changed', (data) => {
      refreshRollHistory(data.party_id);
    });
    this.socket.on('journal_changed', (data) => {
      refreshJournal(data.party_id);
    });
    this.socket.on('party_members_changed', (data) => {
      // data.members: someone joined or left, which can change what the party's wiki shows; HP or items can't.
      if (data.members !== false) refreshPartyContent(data.party_id);
      refreshPartyMembers(data.party_id);
      if (changesCharacter(data)) refreshCharacterStats(data.party_id);
    });
  },

  registerUser() {
    this.socket.emit('register');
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
