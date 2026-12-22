# Public API

Kettlewright has a small, read-only JSON API for the public **Tools**: random
characters, monsters and the random tables. Use it to build your own apps,
bots or sites on top of Kettlewright content.

- No account, login or key is needed. The API never reads or changes user data.
- Every endpoint is a `GET` and returns JSON.
- Any website may call it from the browser (CORS is open for `/api/v1/`).
- Add `?lang=` (`de`, `es`, `pl`, `pt_BR`, `ru`, `uk`) to get translated text.
  Without it, the response is in English (or in the language a browser
  already picked on the Kettlewright site).
- Everything is rolled on the server, so each request gives a new result.

The base URL is your Kettlewright site, for example
`https://kettlewright.com`. `GET /api/v1/` lists every endpoint.

## Random characters

`GET /api/v1/characters/random`

| Parameter | Meaning |
|---|---|
| `background` | Optional. A Cairn 2e background name (any case), such as `Mountebank`. Random if omitted. |
| | `barebones` rolls a Barebones character; `barebones:<package>` uses a gear package. |

The response is the same character the Tools page's Character tool makes: name,
background and its two table answers, attributes, HP, armor, gold, traits,
bonds, omens, `items`, `containers` and `pets`. `image_url` is a full URL.

```sh
curl "https://kettlewright.com/api/v1/characters/random?background=Mountebank"
```

`GET /api/v1/backgrounds` lists the background names (use them as
`background`), their descriptions and the Barebones gear packages.

## Monsters

- `GET /api/v1/monsters` lists the monster catalog: name, HP, armor, STR, DEX,
  WIL, attack, notes, source link and portrait.
- `GET /api/v1/monsters/<key>` returns one monster, for example
  `/api/v1/monsters/acolyte`. The `key` is in the list.

## Rolling on a table

`GET /api/v1/roll/<table>`

| Table | Result |
|---|---|
| `dungeon-events` | A Dungeon Event |
| `wilderness-events` | A Wilderness Event |
| `weather` | Weather; add `?season=Spring`, `Summer`, `Fall` or `Winter` (random if omitted) |
| `reaction` | A Reaction Roll (2d6) |
| `random-monster` | A monster from the random monster table |
| `custom-monster` | A made-up monster: physique, feature, quirks, weakness, attack, critical damage, ability |
| `realm` | A realm: its people, a faction, terrains, weather and points of interest |
| `dungeon` | A dungeon: its purpose, construction, ruination, faction and rooms |
| `forest` | A forest: its spirit, places and trails |
| `faction` | A faction: its type, agent, traits, advantages and agenda |
| `npc` | An NPC: name, background, virtue, vice, quirk and goal |
| `hex-map` | A hex map of a random realm (see below) |
| `relic` | A relic |
| `spellbook` | A spellbook |

Each result has the same shape as on the Tools page:

```json
{
  "title": "Weather",
  "category": "weather",
  "fields": {"Season": "Winter", "Type": "Unpleasant", "Effect": "…", "Examples": "…"}
}
```

### Hex maps

`GET /api/v1/roll/hex-map` rolls a realm and lays it out on a grid of hexes, like the Hex map tool.

| Parameter | Meaning |
|---|---|
| `cols`, `rows` | Optional. The grid's size, 6 to 40 each. 12 by 10 if omitted. |
| `orientation` | Optional. `flat` (the default) or `pointy` hexes. |

`fields` is the realm (people, resources, a faction, terrains, weather and points of interest). `map` is the map:

```json
{
  "orientation": "flat",
  "cols": 12,
  "rows": 10,
  "hexes": {
    "0101": {"terrain": "forest"},
    "0304": {"terrain": "mountains", "name": "Titan's Table"}
  },
  "points": [
    {"number": 1, "hex": "0506", "name": "The Ashen Keep", "kind": "settlement", "heart": true, "description": "…"}
  ]
}
```

- A hex is four digits: its column, then its row, from `01`. `flat` grids shift even columns (`02`, `04`…) down half a
  hex; `pointy` grids shift even rows right.
- `hexes` has every hex of the grid. `terrain` is one of `plains`, `forest`, `hills`, `mountains`, `swamp`, `water`,
  `desert` or `tundra`, in English in every language. `name` is the landmark there, if any.
- `points` are the points of interest. `kind` is `settlement`, `waypoint`, `curiosity`, `lair` or `dungeon`; the first
  is the realm's Heart.

```sh
curl "https://kettlewright.com/api/v1/roll/hex-map?cols=20&rows=15"
```

## All tables

`GET /api/v1/tables` returns every table the Tools page uses, including the
Realm, Dungeon, Forest, faction, NPC and naming tables, to roll on them in
your own code. The Tools page also draws a realm, a dungeon or a forest as a
map, in the browser; the API gives only their text. For a map, see `hex-map`.

## Errors

Errors use the HTTP status code and a JSON body:

```json
{"error": "Unknown background 'Nope'. See /api/v1/backgrounds.", "status": 404}
```

`404` means an unknown endpoint, table, monster, background or package; `400`
means a bad parameter value.

## Older endpoint

`GET /api/users/<username>/characters/<url_name>/` returns one saved character,
like its public sheet page. It predates `/api/v1`, is kept for existing users,
and may change in a later version.
