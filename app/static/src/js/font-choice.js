// The reader's font (#580): chosen on the Account page, kept in this browser like dark mode. base.html applies it
// before each page is drawn (other open pages take it up when they next load); this module changes it on the
// Account page, at once.
export const FONT_KEY = 'kw-font';
export const FONTS = ['classic', 'book', 'plain', 'readable'];

/** A stored or chosen value as a known font; anything else is the default, Classic. */
export function fontChoice(value) {
  return FONTS.includes(value) ? value : 'classic';
}

/** Put the font on the page's root: data-font, or none for Classic. Returns the font applied. */
export function applyFont(root, value) {
  const font = fontChoice(value);
  if (font === 'classic') root.removeAttribute('data-font');
  else root.setAttribute('data-font', font);
  return font;
}

function stored() {
  try { return fontChoice(localStorage.getItem(FONT_KEY)); } catch { return 'classic'; }
}

function showChoice(font) {
  for (const input of document.querySelectorAll('input[name="kw-font"]')) input.checked = input.value === font;
}

if (typeof document !== 'undefined') {
  showChoice(stored());
  document.addEventListener('change', event => {
    if (event.target.name !== 'kw-font') return;
    const font = applyFont(document.documentElement, event.target.value);
    try {
      if (font === 'classic') localStorage.removeItem(FONT_KEY);
      else localStorage.setItem(FONT_KEY, font);
    } catch { /* The choice lasts for this page. */ }
  });
  // Changed on the Account page in another tab: follow it here too.
  window.addEventListener('storage', event => {
    if (event.key !== FONT_KEY) return;
    showChoice(applyFont(document.documentElement, event.newValue));
  });
}
