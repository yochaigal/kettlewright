// The Warden's articles beside the whiteboard: search the campaign (what the party hasn't been shown too), and keep
// several open in tabs, as papers on the table. The open tabs are remembered per party in this browser. A module of its
// own: it needs nothing of Excalidraw, so it works while the board loads or if it can't.
import { ask } from './board_ask.js';
import { hideablePanel } from './board_panels.js';
import { enhanceTables } from '../table_rolls.js';

export const MAX_TABS = 12;
const ARTICLE_TYPE = 'application/x-kettlewright-article'; // As in board_notes.js, which needs Excalidraw.
const SEARCH = 'search';

// ----- The tabs, as plain data: {open: [{id, title}], active: id or 'search'} -----

export function readTabs(text) {
  let saved = null;
  try {
    saved = JSON.parse(text || 'null');
  } catch {
    /* Start with none. */
  }
  const open = (Array.isArray(saved?.open) ? saved.open : [])
    .filter((tab) => Number.isInteger(tab?.id) && typeof tab.title === 'string')
    .slice(0, MAX_TABS)
    .map(({ id, title }) => ({ id, title }));
  return { open, active: open.some((tab) => tab.id === saved?.active) ? saved.active : SEARCH };
}

// Opens an article's tab, or goes to it if it is open. Past the limit the oldest one makes room.
export function openTab(state, { id, title }) {
  if (state.open.some((tab) => tab.id === id)) return { ...state, active: id };
  return { open: [...state.open, { id, title }].slice(-MAX_TABS), active: id };
}

// Closing the tab on show goes to its neighbour, or to the search after the last one.
export function closeTab(state, id) {
  const index = state.open.findIndex((tab) => tab.id === id);
  if (index < 0) return state;
  const open = state.open.filter((tab) => tab.id !== id);
  const next = open[Math.min(index, open.length - 1)]?.id ?? SEARCH;
  return { open, active: state.active === id ? next : state.active };
}

// The article a link in an article's text goes to: its page in the campaign's wiki. null for any other link.
export function linkedArticle(href, origin) {
  let url;
  try {
    url = new URL(href, origin);
  } catch {
    return null;
  }
  const match = url.origin === origin && /^\/campaigns\/\d+\/wiki\/(\d+)\/?$/.exec(url.pathname);
  return match ? Number(match[1]) : null;
}

// What the list shows: only what the party hasn't been shown, if asked; a section left with nothing goes.
export function filterSections(sections, hiddenOnly) {
  return sections
    .map((section) => ({ ...section, items: section.items.filter((item) => !hiddenOnly || !item.revealed) }))
    .filter((section) => section.items.length);
}

// ----- The panel -----

const make = (tag, className = '', text = '') => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
};
const icon = (name) => {
  const node = make('i', `fa-solid ${name}`);
  node.setAttribute('aria-hidden', 'true');
  return node;
};

export function setupBoardDocs(panel, config, { storage = () => globalThis.localStorage } = {}) {
  const { labels } = config;
  const tabList = panel.querySelector('#board-docs-tabs'),
    views = panel.querySelector('#board-docs-views'),
    searchView = panel.querySelector('#board-docs-search'),
    input = panel.querySelector('#board-docs-query'),
    hiddenOnly = panel.querySelector('#board-docs-hidden'),
    results = panel.querySelector('#board-docs-results'),
    status = panel.querySelector('#board-docs-status');
  const key = `kw-board-docs-${config.partyId}`;
  let sections = null; // What the list shows: the campaign's contents, or a search's results as one section.
  let listing = 0; // The latest list asked for: a slower, older answer is dropped.
  let timer;
  let state;
  try {
    state = readTabs(storage()?.getItem(key));
  } catch {
    state = readTabs('');
  }

  const articleView = (id) => views.querySelector(`[data-article="${id}"]`);
  const articleUrl = (id) => `${config.articlesUrl}/${id}`;

  function save() {
    try {
      storage()?.setItem(key, JSON.stringify(state));
    } catch {
      /* Optional. */
    }
  }

  // ----- Search -----

  function badge(item) {
    const node = make('span', `docs-badge${item.revealed ? ' is-revealed' : ''}`);
    node.append(icon(item.revealed ? 'fa-eye' : 'fa-eye-slash'));
    node.title = item.revealed ? labels.revealed : labels.notRevealed;
    node.append(make('span', 'sr-only', node.title));
    return node;
  }

  function resultButton(item) {
    const button = make('button', 'docs-result');
    button.type = 'button';
    button.dataset.open = item.id;
    button.draggable = true;
    button.title = labels.dragToBoard;
    button.style.setProperty('--depth', Math.min(item.depth || 0, 5));
    const title = make('span', 'docs-result-title', item.title);
    if (item.map) title.prepend(icon('fa-map'), ' ');
    button.append(title, make('span', 'docs-result-type', item.type), badge(item));
    if (item.snippet) button.append(make('span', 'docs-result-snippet', item.snippet));
    return button;
  }

  function showResults() {
    if (!sections) return;
    const shown = filterSections(sections, hiddenOnly.checked);
    results.replaceChildren(
      ...shown.map((section) => {
        const group = make('section', 'docs-section');
        if (section.title) group.append(make('h3', '', section.title));
        group.append(...section.items.map(resultButton));
        return group;
      }),
    );
    if (shown.length) status.textContent = '';
    else if (input.value.trim() || sections.some((section) => section.items.length)) status.textContent = labels.none;
    else status.textContent = labels.empty;
  }

  async function load() {
    const query = input.value.trim(),
      asked = ++listing;
    if (!sections) status.textContent = labels.loading;
    try {
      const response = await fetch(config.articlesUrl + (query ? `?q=${encodeURIComponent(query)}` : ''), {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) throw new Error(response.status);
      const data = await response.json();
      if (asked !== listing) return;
      sections = data.sections || [{ title: '', items: data.results }];
      showResults();
    } catch {
      if (asked === listing) status.textContent = labels.failed;
    }
  }

  // ----- An article -----

  function revealButton(article) {
    const button = make('button', 'docs-reveal');
    button.type = 'button';
    const draw = () => {
      button.replaceChildren(
        icon(article.revealed ? 'fa-eye-slash' : 'fa-eye'),
        ` ${article.revealed ? labels.hide : labels.reveal}`,
      );
    };
    draw();
    button.addEventListener('click', async () => {
      const revealed = !article.revealed;
      if (revealed && !(await ask(labels.confirmReveal.replace('{title}', article.title)))) return;
      button.disabled = true;
      try {
        const response = await fetch(`${articleUrl(article.id)}/reveal`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ revealed, csrf_token: config.csrfToken }),
        });
        if (!response.ok) throw new Error(response.status);
        article.revealed = revealed;
        const view = articleView(article.id);
        view?.querySelector('.docs-badge')?.replaceWith(badge(article));
        view?.querySelector('.docs-article-status')?.replaceChildren();
        draw();
        load(); // The list's badges.
      } catch {
        const line = articleView(article.id)?.querySelector('.docs-article-status');
        if (line) line.textContent = labels.revealFailed;
      } finally {
        button.disabled = false;
      }
    });
    return button;
  }

  // On the board as a note (board_notes.js, #664), as dragging the article there does.
  function boardButton(article) {
    const button = make('button', 'docs-to-board');
    button.type = 'button';
    button.title = labels.dragToBoard;
    button.append(icon('fa-note-sticky'), ` ${labels.toBoard}`);
    button.addEventListener('click', () => {
      const added = () => {
        // On a phone the panel covers the board: step aside to show the note.
        if (panel.offsetWidth >= document.documentElement.clientWidth) panel.querySelector('#board-docs-hide').click();
      };
      document.dispatchEvent(new CustomEvent('kw-board-note', { detail: { id: article.id, added } }));
    });
    return button;
  }

  function outside(href, name, text) {
    const link = make('a', 'docs-link');
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener';
    link.append(icon(name), ` ${text}`);
    return link;
  }

  function drawArticle(view, article) {
    const head = make('header', 'docs-article-head');
    head.dataset.drag = article.id;
    head.draggable = true;
    head.title = labels.dragToBoard;
    const meta = make('p', 'docs-article-meta');
    meta.append(badge(article), ` ${article.type}`);
    head.append(make('h2', '', article.title), meta);
    const actions = make('div', 'docs-article-actions');
    actions.append(
      boardButton(article),
      revealButton(article),
      outside(article.url, article.map ? 'fa-map' : 'fa-book-open', article.map ? labels.openMap : labels.open),
      outside(article.edit_url, 'fa-pen', labels.edit),
    );
    const line = make('p', 'docs-article-status');
    line.setAttribute('role', 'status');
    const body = make('div', 'rich-content');
    // eslint-disable-next-line no-unsanitized/property -- same-origin HTML the server rendered and sanitized
    body.innerHTML = article.html;
    if (!body.textContent.trim() && !body.querySelector('img'))
      body.replaceChildren(make('p', 'docs-empty', labels.noText));
    enhanceTables(body, { roll: labels.roll });
    view.replaceChildren(head, actions, line, body);
    if (article.inside.length) {
      const inside = make('section', 'docs-section docs-inside');
      inside.append(make('h3', '', labels.inside), ...article.inside.map(resultButton));
      view.append(inside);
    }
  }

  async function loadArticle(id) {
    let view = articleView(id);
    if (view) return;
    view = make('article', 'docs-view docs-article');
    view.dataset.article = id;
    view.id = `board-docs-article-${id}`;
    view.setAttribute('role', 'tabpanel');
    view.setAttribute('aria-labelledby', `board-docs-tab-${id}`);
    view.tabIndex = 0;
    view.append(make('p', 'docs-empty', labels.loading));
    views.append(view);
    try {
      const response = await fetch(articleUrl(id), { headers: { Accept: 'application/json' } });
      if (response.status === 404) {
        // Deleted since, or moved to another campaign: nothing to keep a tab for.
        view.replaceChildren(make('p', 'docs-empty', labels.gone));
        return;
      }
      if (!response.ok) throw new Error(response.status);
      const article = await response.json();
      drawArticle(view, article);
      // A link's tab opened under the link's words, and an article may have been renamed.
      const tab = state.open.find((item) => item.id === id);
      if (tab && tab.title !== article.title) {
        tab.title = article.title;
        save();
        drawTabs();
      }
    } catch {
      const retry = make('button', '', labels.retry);
      retry.type = 'button';
      retry.addEventListener('click', () => {
        view.remove();
        show();
      });
      view.replaceChildren(make('p', 'docs-empty', labels.failed), retry);
    }
  }

  // ----- Tabs -----

  function drawTabs() {
    const tab = (id, title) => {
      const button = make('button', 'docs-tab');
      button.type = 'button';
      button.id = `board-docs-tab-${id}`;
      button.dataset.tab = id;
      button.draggable = id !== SEARCH;
      button.title = title;
      button.setAttribute('role', 'tab');
      button.setAttribute('aria-selected', String(state.active === id));
      button.setAttribute('aria-controls', id === SEARCH ? 'board-docs-search' : `board-docs-article-${id}`);
      button.tabIndex = state.active === id ? 0 : -1;
      return button;
    };
    const search = tab(SEARCH, labels.search);
    search.append(icon('fa-magnifying-glass'), make('span', 'sr-only', labels.search));
    tabList.replaceChildren(
      search,
      ...state.open.map(({ id, title }) => {
        const holder = make('span', 'docs-tab-holder');
        holder.setAttribute('role', 'presentation');
        const button = tab(id, title);
        button.append(make('span', 'docs-tab-title', title));
        const close = make('button', 'docs-tab-close');
        close.type = 'button';
        close.dataset.close = id;
        close.tabIndex = -1; // Delete closes the tab from the keyboard.
        close.title = labels.close;
        close.setAttribute('aria-label', `${labels.close}: ${title}`);
        close.append(icon('fa-xmark'));
        holder.append(button, close);
        return holder;
      }),
    );
  }

  function show({ focus = false } = {}) {
    drawTabs();
    for (const view of views.querySelectorAll('[data-article]'))
      if (!state.open.some((tab) => tab.id === Number(view.dataset.article))) view.remove();
    if (state.active !== SEARCH) loadArticle(state.active);
    searchView.hidden = state.active !== SEARCH;
    for (const view of views.querySelectorAll('[data-article]'))
      view.hidden = Number(view.dataset.article) !== state.active;
    const current = tabList.querySelector('[aria-selected="true"]');
    current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    if (focus) current?.focus();
  }

  function change(next, options) {
    state = next;
    save();
    show(options);
  }

  const idOf = (value) => (value === SEARCH ? SEARCH : Number(value));
  tabList.addEventListener('click', (event) => {
    const close = event.target.closest('[data-close]'),
      tab = event.target.closest('[data-tab]');
    if (close) change(closeTab(state, Number(close.dataset.close)), { focus: true });
    else if (tab) change({ ...state, active: idOf(tab.dataset.tab) }, { focus: true });
  });
  tabList.addEventListener('auxclick', (event) => {
    const tab = event.target.closest('.docs-tab-holder')?.querySelector('[data-tab]');
    if (event.button === 1 && tab) change(closeTab(state, Number(tab.dataset.tab)));
  });
  tabList.addEventListener('keydown', (event) => {
    const order = [SEARCH, ...state.open.map((tab) => tab.id)],
      at = order.indexOf(state.active);
    const target = {
      ArrowRight: order[(at + 1) % order.length],
      ArrowLeft: order[(at + order.length - 1) % order.length],
      Home: order[0],
      End: order.at(-1),
    }[event.key];
    if (target !== undefined) change({ ...state, active: target }, { focus: true });
    else if (event.key === 'Delete' && state.active !== SEARCH) change(closeTab(state, state.active), { focus: true });
    else return;
    event.preventDefault();
  });

  // Drag an article onto the board (#664): from the list, its tab, its heading, or a link to it in another's text.
  panel.addEventListener('dragstart', (event) => {
    const source = event.target.closest?.('[data-open], [data-drag], [data-tab], .rich-content a[href]');
    if (!source) return;
    const { open, drag, tab } = source.dataset;
    const id = open || drag || tab ? Number(open || drag || tab) : linkedArticle(source.href, location.origin);
    if (!id) return;
    event.dataTransfer.clearData(); // A link's address, which Excalidraw would take.
    event.dataTransfer.setData(ARTICLE_TYPE, String(id));
    event.dataTransfer.effectAllowed = 'copy';
  });

  // Results, the articles inside one, and links in the text open as tabs. A modified click still opens the page.
  views.addEventListener('click', (event) => {
    const result = event.target.closest('[data-open]');
    if (result) {
      const title = result.querySelector('.docs-result-title').textContent.trim();
      change(openTab(state, { id: Number(result.dataset.open), title }));
      return;
    }
    const link = event.target.closest('.rich-content a[href]');
    if (!link) return;
    const id = linkedArticle(link.href, location.origin);
    if (id !== null && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
      event.preventDefault();
      change(openTab(state, { id, title: link.textContent.trim() || '…' }));
    } else if (!link.getAttribute('href').startsWith('#')) link.target = '_blank'; // Never leave the board.
  });

  input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(load, 200);
  });
  hiddenOnly.addEventListener('change', showResults);

  // Nothing is asked for until the panel is first shown.
  let started = false;
  function start() {
    if (started || panel.classList.contains('is-user-hidden')) return;
    started = true;
    show();
    load();
  }
  const toggle = document.getElementById('board-docs-toggle');
  hideablePanel({
    panel,
    hide: panel.querySelector('#board-docs-hide'),
    toggle,
    key: 'board-docs-hidden',
    hiddenByDefault: true,
    storage,
  });
  toggle.addEventListener('click', () => {
    start();
    if (!panel.classList.contains('is-user-hidden') && state.active === SEARCH) input.focus();
  });
  start();
}

const panel = globalThis.document?.getElementById('board-docs');
if (panel) setupBoardDocs(panel, JSON.parse(document.getElementById('board-docs-config').textContent));
