// A character's card: its numbers, as they come with the news that it changed or with the answer to whoever changed it
// (app/lib/live_card.py). They are written where the page shows them, and the page needn't ask. What it says in words
// (a condition, a full inventory) is the server's to write: when a card's state is another, these don't, and it asks.

// HP as a share of its maximum, as the server writes it (partial/hp_share.html); null without a maximum.
export function hpShare(now, maximum) {
  const most = Number(maximum);
  if (!(most > 0)) return null;
  return `${Math.round((100 * Math.min(Math.max(Number(now) || 0, 0), most)) / most)}%`;
}

const newest = new Map();

/** Whether the card of a later save has come already: an answer and the news, or the news of two workers, can come in
 * the other order. */
export function outdated({ id, at: [server, time] }) {
  const last = newest.get(id);
  if (last?.server === server && last.time > time) return true;
  newest.set(id, { server, time });
  return false;
}

/** The card of this character that an answer brought, if it did. */
export function cardIn(response, characterId) {
  try {
    const { 'character-cards': cards } = JSON.parse(response.headers.get('HX-Trigger'));
    return cards.find(({ id }) => String(id) === String(characterId)) ?? null;
  } catch {
    return null;
  }
}

export const isBusy = (form) => Boolean(form.dataset.edited || form.dataset.saving);

/** A number being edited stays as it is, but for its limit. */
function writeInput(input, value, most) {
  if (!isBusy(input.form)) input.value = input.defaultValue = value;
  if (most != null) input.max = most;
}

/** A character on the party page. freeSlots: what the page says of 0, 1, 2... free slots. */
export function writeMember(member, card, freeSlots) {
  const free = freeSlots[card.free];
  if (member.dataset.state !== card.state || free === undefined) return false;
  for (const stat of member.querySelectorAll('[data-stat]')) {
    const key = stat.dataset.stat;
    const form = stat.querySelector('form');
    if (!card.stats[key]) {
      stat.lastElementChild.textContent = card[key]; // Armor and gold.
      continue;
    }
    const [value, most, text] = card.stats[key];
    if (form) {
      writeInput(form.elements.value, value, most);
      if (most !== null) form.querySelector('.quick-stat-value span').textContent = `/${most}`;
    } else stat.querySelector('.quick-stat-value').textContent = text;
    if (key === 'hp' && !(form && isBusy(form))) stat.style.setProperty('--hp', hpShare(card.hp, most));
  }
  member.querySelector('.party-member-slots').textContent = free;
  return true;
}

/** The stats on a character's sheet, to edit or only to read. */
export function writeSheet(panel, card) {
  if (panel.dataset.state !== card.state) return false;
  const input = (key) => panel.querySelector(`#character-quick-${key}`);
  for (const [key, [value, most]] of Object.entries(card.stats)) {
    if (input(key)) {
      writeInput(input(key), value, most);
      if (most !== null) writeInput(input(`${key}_max`), most);
      continue;
    }
    const text = panel.querySelector(`#${key}-view-text`);
    text.firstChild.data = `${key === 'hp' ? card.hp : value} `;
    if (most !== null) text.querySelector('span').textContent = `/ ${most}`;
  }
  panel.querySelector('#armor-counter').lastChild.data = ` ${card.armor}`;
  if (input('gold')) writeInput(input('gold'), card.gold);
  else panel.querySelector('#gold-view-text').textContent = card.gold;
  return true;
}

/** What the whiteboard knows of its tokens (maps/actor_updates.js) with these cards in it; null when it has to ask. */
export function withCards(known, cards) {
  if (!known || !cards) return null;
  const news = new Map(cards.filter((card) => !outdated(card)).map((card) => [String(card.id), card]));
  const states = new Map(known.stats.map(({ id, state }) => [id, state]));
  if ([...news].some(([id, { state }]) => states.get(id) !== state)) return null;
  const written = (key) =>
    known[key].map((actor) => (news.has(actor.id) ? { ...actor, ...news.get(actor.id).board[key] } : actor));
  return { ...known, stats: written('stats'), rollActors: written('rollActors') };
}
