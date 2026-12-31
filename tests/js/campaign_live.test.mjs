import test from 'node:test';
import assert from 'node:assert/strict';

test('party article refresh updates its embedded drawing and clears revoked content', async (t) => {
  const events = [],
    children = [];
  const host = { dataset: { partyContent: '1' } },
    container = {
      replaceChildren(...items) {
        children.splice(0, children.length, ...items);
      },
    };
  const graph = { nodes: [{ id: 1, title: 'Published landmark' }], edges: [] };
  const page = {
    getElementById: () => ({ childNodes: ['Updated article'] }),
    querySelector: () => ({ dataset: { graph: JSON.stringify(graph) } }),
  };
  for (const [key, value] of Object.entries({
    window: {
      addEventListener() {},
      dispatchEvent(event) {
        events.push(event);
      },
    },
    document: {
      querySelector: (selector) => (selector === '[data-party-content]' ? host : {}),
      getElementById: () => container,
    },
    location: { href: '/party/1/materials/4' },
    DOMParser: class {
      parseFromString() {
        return page;
      }
    },
  })) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
    t.after(() => (original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key]));
  }
  t.mock.method(globalThis, 'setInterval', () => 0);
  t.mock.method(globalThis, 'fetch', async () => ({ ok: true, redirected: false, text: async () => '' }));
  const { refreshPartyContent } = await import('../../app/static/src/js/campaign_live.js');
  await refreshPartyContent(2);
  assert.equal(events.length, 0);
  await refreshPartyContent(1);
  assert.deepEqual(children, ['Updated article']);
  assert.equal(events[0].type, 'campaign-refresh');
  assert.deepEqual(events[0].detail.graph, graph);
  // "On this page" stays as the reader left it (#665).
  const fresh = { open: false };
  container.querySelector = (selector) => (selector === '.wiki-toc-top' ? { open: true } : null);
  page.getElementById = () => ({
    childNodes: ['Updated article'],
    querySelector: (selector) => (selector === '.wiki-toc-top' ? fresh : null),
  });
  await refreshPartyContent(1);
  assert.equal(fresh.open, true);
  page.querySelector = () => null;
  await refreshPartyContent(1);
  assert.equal(events.at(-1).type, 'campaign-access-lost');
  host.dataset.contentUrl = '/party/1/materials/?preview=1';
  let requested;
  t.mock.method(globalThis, 'fetch', async (url) => {
    requested = url;
    return { ok: true, redirected: false, text: async () => '' };
  });
  await refreshPartyContent(1);
  assert.equal(requested, host.dataset.contentUrl);
  t.mock.method(globalThis, 'fetch', async () => ({ ok: false, status: 403 }));
  await refreshPartyContent(1);
  assert.deepEqual(children, []);
  assert.equal(events.at(-1).type, 'campaign-access-lost');
});

test('a connected page only checks its access, and reads everything again now and then', async (t) => {
  const events = [];
  const cleared = [];
  const listeners = {};
  const host = { dataset: { partyContent: '1', accessUrl: '/party/1/wiki/access', contentUrl: '/party/1/wiki/' } };
  for (const [key, value] of Object.entries({
    window: {
      addEventListener: (name, listener) => (listeners[name] = listener),
      dispatchEvent: (event) => events.push(event.type),
    },
    document: {
      querySelector: (selector) => (selector === '[data-party-content]' ? host : null),
      getElementById: () => ({ replaceChildren: (...items) => cleared.push(items.length) }),
    },
    DOMParser: class {
      parseFromString() {
        return { getElementById: () => null, querySelector: () => null };
      }
    },
  })) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
    t.after(() => (original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key]));
  }
  t.mock.method(globalThis, 'setInterval', () => 0);
  const asked = [];
  let answer = { ok: true, status: 204, redirected: false, text: async () => '' };
  t.mock.method(globalThis, 'fetch', async (url) => {
    asked.push(url);
    return answer;
  });
  const { checkPartyContent } = await import('../../app/static/src/js/campaign_live.js?checks');
  const { connection } = await import('../../app/static/src/js/live_connection.js');
  t.after(() => (connection.live = false));
  await checkPartyContent(); // No socket: the content itself, as nothing else would bring its changes.
  assert.deepEqual(asked.splice(0), ['/party/1/wiki/']);
  await listeners.focus();
  assert.deepEqual(asked.splice(0), ['/party/1/wiki/']);
  connection.live = true;
  await listeners.focus(); // Its changes are told.
  assert.deepEqual(asked, []);
  for (let check = 2; check <= 10; check += 1) await checkPartyContent();
  assert.deepEqual(asked.splice(0), [...Array(8).fill('/party/1/wiki/access'), '/party/1/wiki/']);
  assert.deepEqual(cleared, []);
  answer = { ok: false, status: 403, redirected: false };
  await checkPartyContent();
  assert.deepEqual(cleared, [0]);
  assert.deepEqual(events, ['campaign-access-lost']);
});
