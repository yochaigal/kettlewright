import { localizeText } from './generator-locale.js';
import { generatorTerm, equipmentTerm } from './locale.js';
export { localizeText } from './generator-locale.js';
import {
  generateSettingArticle,
  settingTypes,
  article,
  prepareArticleDraft,
  addTerrainWater,
} from './setting_articles.js';
import { generateWorldbuilding } from './worldbuilding.js';
import { settingName } from './naming.js';

// All consumers retain this result object; saving never rolls the tables again.
export function generateResult(data, category, subcategory, random = Math.random, options = {}) {
  const pick = (values) => values[Math.floor(random() * values.length)];
  if (category === 'Worldbuilding') {
    return generateWorldbuilding(
      {
        Names: data.Names,
        Dungeon: data.Dungeon,
        Forest: data.Forest,
        Realm: data.Realm,
        Faction: data.FactionGenerator,
        'Faction Actions': data.FactionActions,
        NPC: data.NPCGenerator,
      },
      subcategory,
      random,
      options,
    );
  }
  if (category === 'Items') {
    const item = pick(data[subcategory]);
    return { title: item.name, category: subcategory === 'Relics' ? 'relic' : 'spellbook', fields: { ...item } };
  }
  if (category === 'Weather') {
    const type = pick(data.Weather.Types[subcategory]);
    return {
      title: 'Weather',
      category: 'weather',
      fields: { Season: subcategory, Type: type, ...data.Weather.Difficulty[type] },
    };
  }
  if (category === 'Events') {
    return { title: subcategory, category: 'note', fields: pick(data[subcategory]) };
  }
  if (subcategory === 'Reaction Roll') {
    const total = Math.floor(random() * 6) + Math.floor(random() * 6);
    return { title: 'Reaction Roll', category: 'note', fields: { Reaction: data[subcategory][total] } };
  }
  if (subcategory === 'Random Monster') {
    const monster = pick(data[subcategory]);
    return { title: monster.Name, category: 'bestiary', fields: monster };
  }
  const monster = data['Custom Monster'];
  return {
    title: 'Custom Monster',
    category: 'bestiary',
    fields: {
      Physique: pick(monster.MonsterAppearance.Physique),
      Feature: pick(monster.MonsterAppearance.Feature),
      Quirks: pick(monster.MonsterTraits.Quirks),
      Weakness: pick(monster.MonsterTraits.Weakness),
      Attack: pick(monster.MonsterAttacks.Type),
      'Critical Damage': pick(monster.MonsterAttacks.CriticalDamage),
      Ability: pick(monster.MonsterAbilities.Ability),
      Target: pick(monster.MonsterAbilities.Target),
    },
  };
}

// Generated text keeps English markers because graphFromResult and saved maps
// parse them; `t` translates them, and field labels, for display only.
export function resultText(result, t = generatorTerm) {
  const label = (key) => (t ? t(key) : key);
  const text = (value) => (t ? localizeText(value, t) : value);
  if (['Dungeon Events', 'Wilderness Events'].includes(result.title)) return text(result.fields.description);
  if (result.category === 'relic') {
    // Like a spellbook: no repeated name, the tags (say, d6) in italics, then what it does.
    const tags = (result.fields.tags || []).map((tag) => text(tag));
    return [tags.length ? `_${tags.join(', ')}_` : '', text(result.fields.description)].filter(Boolean).join(' — ');
  }
  if (result.category === 'spellbook') {
    return [result.fields.description, result.fields.personality ? `_${result.fields.personality}_` : '']
      .filter(Boolean)
      .join(' ');
  }
  if (result.category === 'item') {
    const fields = result.fields,
      tags = fields.tags || [];
    const traits = tags
      .filter((tag) => !['uses', 'bonus defense'].includes(tag))
      .map((tag) => (tags.includes('bonus defense') && /Armor/i.test(tag) ? `+${tag}` : tag));
    const shownTraits = traits.map((tag) => text(tag));
    if (fields.uses) shownTraits.push(`${fields.uses} ${label('uses')}`);
    return `${t === generatorTerm ? equipmentTerm(result.title) : text(result.title)}${shownTraits.length ? ` (${shownTraits.join(', ')})` : ''}. ${fields.cost}${label('gp') === 'gp' ? '' : ' '}${label('gp')}.`;
  }
  function render(value, level = 3) {
    const heading = (key) => {
      const name = label(key);
      return name.charAt(0).toUpperCase() + name.slice(1);
    };
    if (Array.isArray(value))
      return value.map((item) => `- ${typeof item === 'object' ? render(item, level) : text(item)}`).join('\n');
    if (value && typeof value === 'object')
      return Object.entries(value)
        .filter(([, item]) => !Array.isArray(item) || item.length)
        .map(([key, item]) =>
          item && typeof item === 'object'
            ? `${'#'.repeat(Math.min(level, 6))} ${heading(key)}\n\n${render(item, level + 1)}`
            : `**${heading(key)}:** ${text(item) ?? ''}`,
        )
        .join('\n\n');
    return String(text(value) ?? '');
  }
  return render(result.fields);
}

// A realm's locations scattered over the whole realm (#494), not packed into one corner of it.
// The area is where the server drops the terrains' seeds (populate_realm_map), so locations fall in
// different terrains. Each spot is the farthest of a few random candidates from those already placed:
// random, but never on top of each other.
export const REALM_AREA = { x: 350, y: 350, width: 1600, height: 1200 };
export function realmSpots(count, random = Math.random) {
  const spots = [];
  for (let i = 0; i < count; i++) {
    let best = null;
    for (let c = 0; c < 12; c++) {
      const spot = {
        x: REALM_AREA.x + Math.round(random() * REALM_AREA.width),
        y: REALM_AREA.y + Math.round(random() * REALM_AREA.height),
      };
      const room = Math.min(Infinity, ...spots.map((s) => Math.hypot(s.x - spot.x, s.y - spot.y)));
      if (!best || room > best.room) best = { ...spot, room };
    }
    spots.push({ x: best.x, y: best.y });
  }
  return spots;
}

const ROUTES = [
  { name: 'Road', watches: 0 },
  { name: 'Trail', watches: 1 },
  { name: 'Wilderness', watches: 2 },
];
const REACH_WATCHES = { Short: 1, Medium: 2, Long: 3 };
// Equal odds: a generator choice, not a rules table.
export const pathRoute = (random = Math.random) => ROUTES[Math.min(2, Math.floor(random() * 3))];

export function graphFromResult(result, random = Math.random, tables = null, options = {}) {
  if (!result.mapKind || !Array.isArray(result.fields.POIs)) throw new Error('This result has no locations.');
  const pois = options.generateChildren === false ? [] : result.fields.POIs;
  const columns = Math.ceil(Math.sqrt(pois.length));
  const spots = result.mapKind === 'realm' ? realmSpots(pois.length, random) : null;
  const nodes = pois.map((body, i) => ({
    id: `new-node-${i}`,
    number: i + 1,
    title: result.poiNames?.[i] || body.replace(/\s+/g, ' ').trim().slice(0, 200),
    body,
    poi_kind: result.poiKinds?.[i] || null,
    category:
      result.poiKinds?.[i] || (body.startsWith('Heart') ? 'settlement' : body.split(':')[0].trim().toLowerCase()),
    is_heart: result.mapKind === 'realm' && i === 0,
    x: spots ? spots[i].x : 100 + (i % columns) * 210 + Math.round(random() * 60),
    y: spots ? spots[i].y : 100 + Math.floor(i / columns) * 180 + Math.round(random() * 60),
    nested_map_id: null,
  }));
  const edges = [],
    connected = new Set(nodes.length ? [0] : []),
    pairs = new Set();
  const distance = (a, b) => (nodes[a].x - nodes[b].x) ** 2 + (nodes[a].y - nodes[b].y) ** 2;
  function add(a, b) {
    let trail = result.fields.trails?.[edges.length % result.fields.trails.length] || '';
    // The first path leaves location 1, where the party comes in (#650): a forest takes an ordinary trail for it when
    // one was rolled.
    if (!edges.length) trail = result.fields.trails?.find((text) => /^\s*standard\b/i.test(text)) || trail;
    if (!trail && tables?.Realm && result.mapKind === 'realm') {
      const fields = tables.Realm.Paths.PathFeatures;
      trail = Object.entries(fields)
        .map(([key, values]) => `${key}: ${values[Math.floor(random() * values.length)]}`)
        .join('. ');
    }
    // Fallback weights are generator choices, not a rules-table probability.
    let type = result.fields.trails?.length
      ? trail.split(',')[0].trim().toLowerCase()
      : ['standard', 'standard', 'standard', 'standard', 'hidden', 'conditional'][Math.floor(random() * 6)];
    // And it is always an ordinary path, so the way on from the entrance is never only a secret door or a locked
    // gate. The roll above still happens, so the rest of the map comes out as before.
    if (!edges.length && type !== 'standard') {
      type = 'standard';
      trail = trail.replace(/^\s*(hidden|conditional)\b/i, 'Standard');
    }
    // A realm's paths say how long they take (#612), as the Player's Guide counts a journey: a route (Road +0,
    // Trail +1, Wilderness +2) and a distance (Short 1, Medium 2, Long 3), from how far apart the points are drawn.
    // Terrain is added when the party travels (app/lib/journeys.py).
    if (result.mapKind === 'realm') {
      const route = pathRoute(random),
        length = Math.sqrt(distance(a, b));
      const reach = length < REALM_AREA.width * 0.28 ? 'Short' : length < REALM_AREA.width * 0.5 ? 'Medium' : 'Long';
      trail = `${trail ? trail.replace(/\.?\s*$/, '. ') : ''}Route: ${route.name}. Distance: ${reach}. Watches: ${route.watches + REACH_WATCHES[reach]}.`;
    }
    edges.push({
      id: `new-edge-${edges.length}`,
      source: nodes[a].id,
      target: nodes[b].id,
      title: `${a + 1} – ${b + 1}`,
      body: trail,
      path_type: ['hidden', 'conditional'].includes(type) ? type : 'standard',
    });
    pairs.add([a, b].sort((x, y) => x - y).join(':'));
  }
  // A nearest-neighbour spanning tree keeps every location reachable.
  while (connected.size < nodes.length) {
    let best = null;
    for (const a of connected)
      for (let b = 0; b < nodes.length; b++) {
        if (!connected.has(b) && (!best || distance(a, b) < best.distance)) best = { a, b, distance: distance(a, b) };
      }
    add(best.a, best.b);
    connected.add(best.b);
  }
  // Short extra connections create loops while preserving branches and dead ends.
  const candidates = [];
  for (let a = 0; a < nodes.length; a++)
    for (let b = a + 1; b < nodes.length; b++) {
      if (!pairs.has(`${a}:${b}`)) candidates.push({ a, b, distance: distance(a, b) });
    }
  candidates.sort((a, b) => a.distance - b.distance);
  candidates.slice(0, Math.max(1, Math.floor(nodes.length / 6))).forEach(({ a, b }) => add(a, b));
  if (options.generateChildren !== false && tables && result.mapKind === 'realm')
    for (const node of nodes) {
      const kind = node.poi_kind || suggestedMapKind(node);
      if (['dungeon', 'forest'].includes(kind)) node.nested_draft = nestedMapDraft(node, kind, tables, random);
    }
  const children = [];
  if (tables?.Realm && result.mapKind === 'realm' && options.generateChildren !== false) {
    const rolled = result.fields;
    children.push(article('people', 'People', { Culture: rolled.Culture, Resources: rolled.Resources }));
    const faction = rolled.Factions;
    children.push(
      article('faction', 'Factions', {}, [
        article('faction', settingName(tables, 'faction', faction, `Faction: ${faction.Type}`, random), faction),
      ]),
    );
    // The already rolled climate is shared by the terrains, not rolled again.
    const terrains = rolled.Terrain.map((description) => {
      const match = /^(.*?)\. Difficulty: (.*?)\. Landmark: (.*?)\./.exec(description);
      return generateSettingArticle(tables, 'terrain', random, {
        ...options,
        terrainDifficulty: match[2],
        terrainFields: { Terrain: match[1], Landmark: match[3] },
        weatherFields: rolled.Weather,
      });
    });
    if (terrains.length)
      addTerrainWater(
        terrains[Math.floor(random() * terrains.length)],
        generateSettingArticle(tables, 'water', random, options),
      );
    children.push(
      article('topography', 'Topography', {}, terrains),
      article('pois', 'POIs'),
      article('paths', 'Paths'),
    );
  }
  if (
    tables &&
    result.mapKind === 'forest' &&
    options.generateChildren !== false &&
    random() * 100 < Number(options.dungeonChance ?? 25)
  )
    children.push(generateSettingArticle(tables, 'dungeon', random, options));
  prepareArticleDraft({ body: '', children });
  const links = children
    .map((child) => `- [${child.title.replace(/[\\`*[\]<>_]/g, '\\$&')}](kw-generated/${child.draft_key})`)
    .join('\n');
  return {
    title: result.title,
    body: resultText(result) + (links ? `\n\n## Articles\n\n${links}` : ''),
    kind: result.mapKind,
    nodes,
    edges,
    children,
  };
}

// Older Tools results have no POI metadata; generated names include their type.
export function suggestedMapKind(node) {
  return (
    node.poi_kind ||
    (['forest', 'dungeon'].includes(node.category) ? node.category : null) ||
    (/\bforest\b/i.test(node.title) ? 'forest' : /\bdungeon\b/i.test(node.title) ? 'dungeon' : null)
  );
}

export function nestedMapDraft(node, kind, tables, random = Math.random) {
  if (!['dungeon', 'forest'].includes(kind)) throw new Error('Unsupported nested map type.');
  const result = generateResult(tables, 'Worldbuilding', kind === 'dungeon' ? 'Dungeon' : 'Forest', random);
  return { ...graphFromResult(result, random), title: node.title };
}

// Article categories reuse the same rules tables as Tools. No campaign is needed.
export function generateArticle(data, category, variant = '', random = Math.random, options = {}) {
  if (settingTypes.has(category)) return prepareArticleDraft(generateSettingArticle(data, category, random, options));
  const pick = (items) => items[Math.floor(random() * items.length)];
  let result;
  if (category === 'npc') result = generateResult(data, 'Worldbuilding', 'NPC', random);
  else if (category === 'bestiary') result = generateResult(data, 'Monsters', variant || 'Random Monster', random);
  else if (category === 'relic' || category === 'spellbook')
    result = generateResult(data, 'Items', category === 'relic' ? 'Relics' : 'Spellbooks', random);
  else if (category === 'item') {
    const group = variant || 'Gear',
      [name, fields] = pick(Object.entries(data.Equipment[group]));
    result = { title: name, category: 'item', fields: { Type: group, ...fields } };
  } else if (category === 'lore') {
    const lore = data.Dungeon.POIs.Lore;
    result = { title: 'Lore', fields: { 'Found in': pick(lore.RoomType), Clue: pick(lore.Clue) } };
  } else if (category === 'location') {
    const realm = generateResult(data, 'Worldbuilding', 'Realm', random);
    const poi = pick(realm.fields.POIs).replace(/\s+/g, ' ').trim();
    result = { title: poi.slice(0, 200), fields: { Description: poi } };
  } else if (category === 'overview') {
    result = generateResult(data, 'Worldbuilding', 'Realm', random);
    result = { title: result.title, fields: result.fields };
  } else if (category === 'note') result = generateResult(data, 'Events', variant || 'Wilderness Events', random);
  else if (category === 'map') result = generateResult(data, 'Worldbuilding', variant || 'Realm', random);
  else if (category === 'custom') return null;
  else throw new Error('Unknown article category');
  return { ...result, category, body: resultText(result) };
}
