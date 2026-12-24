// The party page's frame: Manage party, where the party is (which actions show), the bar at the bottom on phones, and
// the HP bars while a number is edited. Its sections and tabs are in party_view.js.

// HP as a share of its maximum, as the server writes it (partial/hp_share.html); null without a maximum.
export function hpShare(now, maximum) {
  const most = Number(maximum);
  if (!(most > 0)) return null;
  return `${Math.round((100 * Math.min(Math.max(Number(now) || 0, 0), most)) / most)}%`;
}

// Which actions to show: a link to a dialog (#travel, from a party map) wins over where the party was last.
export function placeToShow(linked, remembered, places) {
  return [linked, remembered].find((place) => places.includes(place)) || places[0];
}

// When a roll was made, briefly: today's by the time, older ones by the date.
export function rollTime(at, now = new Date(), locale = undefined) {
  return at.toDateString() === now.toDateString()
    ? at.toLocaleTimeString(locale, { hour: 'numeric', minute: '2-digit' })
    : at.toLocaleDateString(locale);
}

function initializePlace(root) {
  const radios = [...root.querySelectorAll('[name="party-place"]')];
  if (!radios.length) return;
  const key = `party-place-${document.getElementById('party-members').dataset.partyId}`;
  let remembered = null;
  try {
    remembered = localStorage.getItem(key);
  } catch {
    /* Storage is optional. */
  }
  const id = location.hash.slice(1);
  const actions = id && root.querySelector(`[data-open-on="${CSS.escape(id)}"]`)?.closest('.wilderness-actions');
  const linked = actions ? (actions.matches('.dungeon-actions') ? 'dungeon' : 'wilderness') : null;
  const show = placeToShow(
    linked,
    remembered,
    radios.map((radio) => radio.value),
  );
  radios.forEach((radio) => {
    radio.checked = radio.value === show;
    radio.addEventListener('change', () => {
      try {
        localStorage.setItem(key, radio.value);
      } catch {
        /* Optional. */
      }
    });
  });
}

// Manage party closes on a choice, Escape or a click elsewhere.
function initializeManage(root) {
  const manage = root.querySelector('.party-manage');
  if (!manage) return;
  document.addEventListener('click', (event) => {
    if (manage.open && !event.target.closest('.party-manage > summary')) manage.open = false;
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !manage.open) return;
    manage.open = false;
    manage.querySelector('summary').focus();
  });
}

// Phones: the bar's buttons drive the tabs; More opens the sidebar's list.
function initializeBar(root) {
  const more = root.querySelector('#party-more');
  const nav = root.querySelector('#party-nav');
  if (!more || !nav) return;
  const setOpen = (open) => {
    nav.classList.toggle('is-open', open);
    more.setAttribute('aria-expanded', String(open));
  };
  more.addEventListener('click', () => setOpen(!nav.classList.contains('is-open')));
  document.addEventListener('click', (event) => {
    if (event.target.closest('#party-more, .party-manage > summary')) return;
    if (event.target.closest('.party-nav-item') || !event.target.closest('#party-nav')) setOpen(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') setOpen(false);
  });
  root.querySelectorAll('[data-party-tab]').forEach((button) => {
    button.addEventListener('click', () => {
      document.getElementById(button.dataset.partyTab).click();
      // On the whiteboard's Party panel <body> scrolls (modals.scss).
      const embedded = document.documentElement.classList.contains('board-embedded');
      (embedded ? document.body : window).scrollTo({ top: 0 });
    });
  });
}

// The bar marks the section on show, or More for one that is only in its list.
export function markBar(tabId, root = document) {
  const more = root.querySelector('#party-more');
  if (!more) return;
  const buttons = [...root.querySelectorAll('[data-party-tab]')];
  const current = buttons.find((button) => button.dataset.partyTab === tabId) || more;
  [...buttons, more].forEach((button) => {
    if (button === current) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  });
}

function moveHpBar(event) {
  const stat = event.target.closest?.('.is-hp');
  if (!stat || event.target.type !== 'number') return;
  const share = hpShare(event.target.value, event.target.max);
  if (share) stat.style.setProperty('--hp', share);
}

export function initializePartyPage(root = document.querySelector('.party-page')) {
  if (!root) return;
  initializePlace(root);
  initializeManage(root);
  initializeBar(root);
  // focusout too: Escape puts the saved number back without an input event.
  root.addEventListener('input', moveHpBar);
  root.addEventListener('focusout', moveHpBar);
}
