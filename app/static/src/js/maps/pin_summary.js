// A pin's summary on the map (#611): the first paragraph of its article, cut short, and whether there is more.
// A long article (a whole settlement, with its places and people) was shown in full beside the map.
const SKIP = /^(#{1,6}\s|!\[|<!--|---+\s*$|\|)/;

export function pinSummary(body, limit = 280) {
  const lines = String(body || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  const paragraph = [];
  let index = 0;
  for (; index < lines.length; index++) {
    const line = lines[index].trim();
    if (!line) {
      if (paragraph.length) break;
      continue;
    }
    if (SKIP.test(line)) {
      if (paragraph.length) break;
      continue;
    }
    paragraph.push(line);
  }
  let text = paragraph.join(' ');
  let more = lines.slice(index).some((line) => line.trim());
  if (text.length > limit) {
    const cut = text.slice(0, limit + 1);
    const space = cut.lastIndexOf(' ');
    text = (space > limit / 2 ? cut.slice(0, space) : cut.slice(0, limit)).replace(/[\s,;:.–—-]+$/, '') + '…';
    more = true;
  }
  return { text, more };
}
