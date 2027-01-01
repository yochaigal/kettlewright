import test from 'node:test';
import assert from 'node:assert/strict';
import { ask } from '../../app/static/src/js/maps/board_ask.js';

function page() {
  const buttons = ['', 'yes'].map((answer) => ({ dataset: { answer } }));
  const nodes = { 'board-ask-message': {}, 'close-ask': {} };
  let closed;
  nodes['board-ask'] = {
    open: false,
    returnValue: '',
    querySelectorAll: () => buttons,
    addEventListener: (_, run) => (closed = run),
    showModal() {
      this.open = true;
    },
    close(value) {
      if (value !== undefined) this.returnValue = value;
      this.open = false;
      closed();
    },
  };
  return { nodes, buttons, doc: { getElementById: (id) => nodes[id] ?? null } };
}

test('inside Discord the board asks in its own dialog, which shows no confirm() (#682)', async () => {
  const { nodes, buttons, doc } = page();
  const yes = ask('Cover all?', doc);
  assert.equal(nodes['board-ask-message'].textContent, 'Cover all?');
  assert.equal(await ask('Another?', doc), false); // One question at a time.
  buttons[1].onclick();
  assert.equal(await yes, true);
  // A yes is not remembered: Cancel, × and Escape (which closes with no value) all say no.
  for (const refuse of [
    () => buttons[0].onclick(),
    () => nodes['close-ask'].onclick(),
    () => nodes['board-ask'].close(),
  ]) {
    const no = ask('Again?', doc);
    refuse();
    assert.equal(await no, false);
  }
});

test('the website still asks with confirm()', async () => {
  globalThis.confirm = (message) => message === 'Yes?';
  const doc = { getElementById: () => null };
  assert.equal(await ask('Yes?', doc), true);
  assert.equal(await ask('No?', doc), false);
  delete globalThis.confirm;
});
