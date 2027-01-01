import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { askServer, createRevision } from '../../app/static/src/js/live_connection.js';

function fakeSocket(answer) {
  const events = new EventEmitter();
  return {
    on: (name, listener) => events.on(name, listener),
    off: (name, listener) => events.off(name, listener),
    emit: (name, data, callback) => answer?.(name, data, callback),
    drop: () => events.emit('disconnect', 'transport close'),
    waiting: () => events.listenerCount('disconnect'),
  };
}

test('a page counts what it hears of from the number it was made at', () => {
  const page = createRevision('a1b2.7');
  assert.equal(String(page), 'a1b2.7');
  page.told();
  page.told();
  assert.equal(String(page), 'a1b2.9');
  page.set('c3d4.40'); // The server says where it goes on, after a restart under another mark.
  page.told();
  assert.equal(String(page), 'c3d4.41');
});

test('a page without a number is at none of the server’s', () => {
  for (const made of [undefined, '', null]) {
    const page = createRevision(made);
    page.told();
    assert.equal(String(page), '.1');
  }
});

test('an answer is given back, and nothing is left waiting', async () => {
  const asked = [];
  const socket = fakeSocket((name, data, callback) => {
    asked.push([name, data]);
    callback(true);
  });
  assert.equal(await askServer(socket, 'seen', 'a.1'), true);
  assert.deepEqual(asked, [['seen', 'a.1']]);
  assert.equal(socket.waiting(), 0);
});

test('no answer in time, or a connection that breaks first, is a refusal', async () => {
  const silent = fakeSocket();
  await assert.rejects(askServer(silent, 'seen', 'a.1', 5), /No answer/);
  assert.equal(silent.waiting(), 0);
  const asleep = fakeSocket();
  const answer = askServer(asleep, 'seen', 'a.1', 60000);
  asleep.drop(); // A phone that wakes up finds its connection gone: it needn't wait for the time to pass.
  await assert.rejects(answer, /No answer/);
  assert.equal(asleep.waiting(), 0);
});
