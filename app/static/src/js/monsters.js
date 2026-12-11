import { initMonsterBatchPicker, monsterPreview } from './monster-picker.js';
import { initMonsterPreviews } from './monster-previews.js';
const choices = document.querySelector('.monster-choices');
const preview = document.getElementById('monster-preview');
const previewContent = document.getElementById('monster-preview-content');
const artRadios = [...document.querySelectorAll('input[name="monster_art"]')];
let catalog = {};

// Token art (Kettlewright or Oozejar): the cards and previews show the art the new monsters will get.
function showArt(art) {
  for (const image of choices.querySelectorAll('.monster-choice img')) {
    const src = image.getAttribute('data-art-' + art);
    if (src) image.src = src;
  }
  for (const monster of Object.values(catalog)) monster.image_url = monster.art?.[art] || monster.image_url;
}
for (const radio of artRadios) {
  radio.addEventListener('change', () => {
    if (radio.checked) showArt(radio.value);
  });
}

function init() {
  catalog = JSON.parse(document.getElementById('monster-catalog').textContent);
  initMonsterBatchPicker({
    rows: [...choices.querySelectorAll('.monster-choice')],
    search: document.getElementById('monster-search'),
    selectedOnly: document.getElementById('monster-selected-only'),
    total: document.getElementById('monster-total'),
    summon: document.getElementById('summon-monster'),
    empty: document.getElementById('monster-no-results'),
  });
  initMonsterPreviews({
    triggers: [...choices.querySelectorAll('[data-preview]')],
    panel: preview,
    closeButton: document.getElementById('monster-close-preview'),
    render(key) {
      previewContent.replaceChildren(monsterPreview(catalog[key]));
    },
  });
  const art = artRadios.find((radio) => radio.checked);
  if (art) showArt(art.value);
}

// The party page leaves the monsters out (they are most of the page): they load when the dialog is about to open.
if (choices.dataset.src) {
  const summon = document.getElementById('summon-monster');
  summon.disabled = true;
  let loading = null;
  const load = () => {
    loading ??= fetch(choices.dataset.src, { headers: { Accept: 'text/html' } })
      .then((response) => {
        if (!response.ok) throw new Error(response.statusText);
        return response.text();
      })
      .then((html) => {
        // eslint-disable-next-line no-unsanitized/property -- same-origin HTML the server rendered and escaped
        choices.innerHTML = html;
        delete choices.dataset.src;
        init();
      })
      .catch(() => {
        loading = null; // the next try fetches again
      });
  };
  const trigger = document.querySelector('[aria-controls="monster-add-modal"]');
  for (const event of ['pointerenter', 'focus', 'click']) trigger?.addEventListener(event, load);
} else {
  init();
}
