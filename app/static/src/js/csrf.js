// CSRF (app/__init__.py, CSRFProtect): every request that changes something carries the session's token.
// base.html puts it in <meta name="csrf-token">. Forms already send it as csrf_token; this adds it as the
// X-CSRFToken header to every HTMX request and every same-origin fetch that isn't a GET or HEAD.
// A classic script in <head>, so it is in place before any module sends a request.
(function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  if (!meta) return;
  const token = meta.content;
  const SAFE = ['GET', 'HEAD', 'OPTIONS'];

  document.addEventListener('htmx:configRequest', (event) => {
    if (!SAFE.includes(String(event.detail.verb).toUpperCase())) event.detail.headers['X-CSRFToken'] = token;
  });

  const sameOrigin = (url) => {
    try {
      return new URL(url, location.href).origin === location.origin;
    } catch {
      return false;
    }
  };
  const nativeFetch = window.fetch.bind(window);
  window.fetch = function (input, init = {}) {
    const request = input instanceof Request ? input : null;
    const method = String(init.method || (request && request.method) || 'GET').toUpperCase();
    const url = request ? request.url : String(input);
    if (SAFE.includes(method) || !sameOrigin(url)) return nativeFetch(input, init);
    const headers = new Headers(init.headers || (request && request.headers) || undefined);
    if (!headers.has('X-CSRFToken') && !headers.has('X-CSRF-Token')) headers.set('X-CSRFToken', token);
    return nativeFetch(input, { ...init, headers });
  };
})();
