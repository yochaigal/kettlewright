import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

// csrf.js is a classic script: run it against a stand-in page and check what reaches fetch and HTMX.
function load() {
  const sent = [];
  const listeners = {};
  const window = {
    fetch: async (input, init = {}) => {
      sent.push({ input, init });
      return { ok: true };
    },
  };
  const context = {
    window,
    Headers,
    Request,
    URL,
    String,
    location: { href: 'https://kw.example/users/ann/', origin: 'https://kw.example' },
    document: {
      querySelector: () => ({ content: 'tok' }),
      addEventListener: (name, listener) => {
        listeners[name] = listener;
      },
    },
  };
  vm.runInNewContext(readFileSync(new URL('../../app/static/src/js/csrf.js', import.meta.url), 'utf8'), context);
  return { fetch: window.fetch, sent, listeners };
}

test('a same-origin fetch that changes something carries the token; GETs and other sites do not', async () => {
  const { fetch, sent } = load();
  await fetch('/charedit/rest/ann/ada', { method: 'POST', body: 'x' });
  await fetch('/charedit/ann/ada/stats');
  await fetch('https://other.example/post', { method: 'POST' });
  await fetch('/board', { method: 'POST', headers: { 'X-CSRF-Token': 'own' } });
  assert.equal(sent[0].init.headers.get('X-CSRFToken'), 'tok');
  assert.equal(sent[0].init.body, 'x');
  assert.equal(sent[1].init.headers, undefined);
  assert.equal(sent[2].init.headers, undefined);
  assert.equal(sent[3].init.headers.get('X-CSRFToken'), null); // The page's own token stays.
});

test('HTMX requests that change something get the header', () => {
  const { listeners } = load();
  const post = { detail: { verb: 'post', headers: {} } };
  const get = { detail: { verb: 'get', headers: {} } };
  listeners['htmx:configRequest'](post);
  listeners['htmx:configRequest'](get);
  assert.equal(post.detail.headers['X-CSRFToken'], 'tok');
  assert.deepEqual(get.detail.headers, {});
});
