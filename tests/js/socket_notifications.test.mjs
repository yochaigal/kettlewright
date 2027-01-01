// The connection of every signed-in page: what it asks again for, and when.
import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';

const SHEET = { characterId: '7', partyId: '1', statsUrl: '/stats' };

/** A page with this sheet and this members panel, its connection, and what it asked the server for. */
async function openPage(t, { sheet = SHEET, members, made = 'a.3' } = {}) {
  const asked = [];
  const sockets = [];
  const panel = (dataset, extra = {}) =>
    dataset && { dataset: { ...dataset }, isConnected: true, querySelector: () => ({}), ...extra };
  const panels = {
    'character-quick-stats': panel(sheet),
    'party-members': panel(members && { partyId: '1', membersUrl: '/members', ...members }),
  };
  const page = { hidden: false };
  const globals = {
    window: { addEventListener() {}, dispatchEvent() {} },
    document: {
      get hidden() {
        return page.hidden;
      },
      getElementById: (id) => panels[id] ?? null,
      querySelector: (selector) => (selector === 'meta[name="live-revision"]' ? { content: made } : null),
      querySelectorAll: () => [],
      addEventListener() {},
    },
    io(options) {
      const events = new EventEmitter();
      const socket = {
        connected: false,
        io: { engine: { readyState: 'opening' } },
        options,
        sent: [],
        connects: 0,
        answer: () => {},
        on: (name, listener) => events.on(name, listener),
        off: (name, listener) => events.off(name, listener),
        emit(name, data, callback) {
          socket.sent.push(name);
          socket.answer(name, data, callback);
        },
        connect: () => (socket.connects += 1),
        disconnect() {},
        hears: (name, data) => events.emit(name, data),
        said: () => {
          let auth;
          options.auth((value) => (auth = value));
          return auth;
        },
      };
      sockets.push(socket);
      return socket;
    },
  };
  for (const [key, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
    t.after(() => (original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key]));
  }
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  t.mock.method(console, 'log', () => {});
  t.mock.method(console, 'error', () => {});
  t.mock.method(globalThis, 'fetch', async (url) => {
    asked.push(url);
    return { ok: false, status: 500 };
  });
  const { default: manager } = await import('../../app/static/src/js/socket_notifications.js');
  const { connection } = await import('../../app/static/src/js/live_connection.js');
  manager.refusals = 0;
  connection.live = false;
  manager.init();
  const [socket] = sockets;
  const connects = () => {
    socket.connected = true;
    socket.io.engine.readyState = 'open';
    socket.hears('connect');
  };
  return { asked, connects, connection, manager, page, panels, socket, sockets };
}

const settled = () => new Promise((resolve) => setImmediate(resolve));

test('a page that has missed nothing asks for nothing when it connects', async (t) => {
  const { asked, connects, connection, socket } = await openPage(t);
  assert.deepEqual(socket.said(), { seen: 'a.3' });
  connects();
  await settled();
  assert.equal(connection.live, true);
  assert.deepEqual(asked, []);
});

test('news makes a page ask only for what it shows, and counts once', async (t) => {
  const { asked, connects, socket } = await openPage(t);
  connects();
  socket.hears('party_members_changed', { party_id: 1, characters: [7], members: false });
  await settled();
  assert.deepEqual(asked.splice(0), ['/stats']);
  socket.hears('party_members_changed', { party_id: 1, characters: [8], members: false, cards: [{ id: 8 }] }); // Someone else's HP.
  socket.hears('roll_history_changed', { party_id: 1 });
  await settled();
  assert.deepEqual(asked, []);
  assert.deepEqual(socket.said(), { seen: 'a.6' });
});

test('a page that missed something while it was away asks for everything it shows, once', async (t) => {
  const { asked, connects, socket } = await openPage(t, { members: {} });
  connects();
  socket.hears('missed', 'b.9');
  await settled();
  assert.deepEqual(asked.splice(0).sort(), ['/members', '/stats']);
  assert.deepEqual(socket.said(), { seen: 'b.9' });
});

test('a tab nobody is looking at asks when it is shown, however much changed', async (t) => {
  const { asked, connects, manager, page, socket } = await openPage(t);
  connects();
  page.hidden = true;
  for (let hp = 0; hp < 5; hp += 1)
    socket.hears('party_members_changed', { party_id: 1, characters: [7], members: false });
  socket.hears('missed', 'b.2');
  await settled();
  assert.deepEqual(asked, []);
  page.hidden = false;
  const heard = [];
  socket.answer = (name, data, callback) => {
    heard.push([name, data]);
    callback('a.8');
  };
  await manager.catchUp();
  await settled();
  assert.deepEqual(heard, [['seen', 'a.3']]);
  assert.deepEqual(asked.splice(0), ['/stats']);
  assert.deepEqual(socket.said(), { seen: 'a.8' });
  socket.answer = (name, data, callback) => callback(true); // Shown again with nothing new.
  await manager.catchUp();
  await settled();
  assert.deepEqual(asked, []);
});

test('without a connection, or an answer, a tab that is shown asks for everything', async (t) => {
  const { asked, connects, manager, socket } = await openPage(t);
  await manager.catchUp();
  await settled();
  assert.deepEqual(asked.splice(0), ['/stats']);
  connects();
  const shown = manager.catchUp(); // The server doesn't answer.
  t.mock.timers.tick(3000);
  await shown;
  await settled();
  assert.deepEqual(asked, ['/stats']);
  assert.deepEqual(socket.said(), { seen: '.0' }); // At none of the server's: it asks again next time.
});

test('what nobody tells a page of is asked for each time it is shown', async (t) => {
  const { asked, connects, manager, socket } = await openPage(t, {
    sheet: { ...SHEET, recheck: '' }, // Someone else's, from another table.
    members: { recheck: '' }, // The Warden's: who has Kettlewright open.
  });
  connects();
  await settled();
  assert.deepEqual(asked.splice(0), ['/stats']); // The members came with the page just now.
  socket.answer = (name, data, callback) => callback(true);
  await manager.catchUp();
  await settled();
  assert.deepEqual(asked.sort(), ['/members', '/stats']);
});

test('the Warden’s page asks over its connection who has Kettlewright open', async (t) => {
  const { asked, connects, manager, socket, panels } = await openPage(t, {
    sheet: null,
    members: { recheck: '', connected: 'Connected', notConnected: 'Not connected' },
  });
  const member = (characterId) => {
    const mark = { firstElementChild: {}, classList: { toggle: (_, on) => (mark.on = on) } };
    return { dataset: { characterId, online: '0' }, querySelector: () => mark, mark };
  };
  const members = [member('7'), member('8')];
  panels['party-members'].querySelectorAll = (selector) => (selector === '[data-online]' ? members : []);
  panels['party-members'].classList = { toggle() {} };
  panels['party-members'].querySelector = () => null;
  connects();
  let online = [8];
  socket.answer = (name, data, callback) => callback(name === 'online' ? online : true);
  await manager.catchUp();
  await settled();
  assert.deepEqual(asked, []);
  assert.deepEqual(
    members.map(({ dataset, mark }) => [dataset.online, mark.on, mark.title, mark.firstElementChild.textContent]),
    [
      ['0', false, 'Not connected', 'Not connected'],
      ['1', true, 'Connected', 'Connected'],
    ],
  );
  online = undefined; // The server doesn't say.
  panels['party-members'].querySelector = () => ({});
  await manager.catchUp();
  await settled();
  assert.deepEqual(asked, ['/members']);
});

test('a pet’s sheet asks when its party’s companions change', async (t) => {
  const { asked, connects, socket } = await openPage(t, { sheet: { partyId: '1', statsUrl: '/pet' } });
  connects();
  socket.hears('party_members_changed', { party_id: 1, characters: [7], members: false });
  await settled();
  assert.deepEqual(asked, []);
  socket.hears('party_actors_changed', { party_id: 1 });
  await settled();
  assert.deepEqual(asked.splice(0), ['/pet']);
  socket.hears('party_actors_changed', { party_id: 2 });
  await settled();
  assert.deepEqual(asked, []);
});

test('a page keeps one connection, whatever happens to the server', async (t) => {
  const { connects, manager, socket, sockets } = await openPage(t);
  connects();
  for (let restart = 0; restart < 3; restart += 1) {
    socket.connected = false;
    socket.io.engine.readyState = 'closed';
    socket.hears('disconnect', 'transport close');
    for (let attempt = 0; attempt < 8; attempt += 1) {
      socket.hears('connect_error', new Error('websocket error')); // Socket.IO goes on trying by itself.
      t.mock.timers.tick(10000);
    }
    connects();
  }
  assert.equal(sockets.length, 1);
  assert.equal(socket.connects, 0);
  assert.equal(manager.refusals, 0);
});

test('a server that refuses is asked a few times more, then left alone', async (t) => {
  const { socket, sockets } = await openPage(t);
  socket.io.engine.readyState = 'open'; // It answered.
  for (let attempt = 0; attempt < 9; attempt += 1) {
    socket.hears('connect_error', new Error('Connection rejected by server'));
    t.mock.timers.tick(5000);
  }
  assert.equal(sockets.length, 1);
  assert.equal(socket.connects, 5);
});
