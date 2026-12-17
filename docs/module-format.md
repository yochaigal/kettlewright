# Module format

A module is a package of **parts**: maps, articles, backgrounds, items, monsters and jobs today, and
more later (missions…). Each part has its own section on the module page, its own
folder in an archive and its own Markdown `type`. The parts are listed once, in
`MODULE_PARTS` (`app/lib/modules.py`).

Modules are exported and imported as **Markdown files only** (format 2). Upload one
`.md` file, or a ZIP/TAR of several. **Export** (on a module's card in the campaign
lobby) writes the same format, so an export imports again.

```text
module.md                    type: Module      the front page
maps/the-ashen-marches.md    type: Map         a drawing with its points and paths
articles/alderbridge.md      type: Settlement  any article type
articles/mara-the-ferryman.md type: NPC
backgrounds/tidewatcher.md   type: Background  character options
items/relics.md              type: Items       items to send the party
monsters/bestiary.md         type: Monsters    monsters to add to a party
jobs/missions.md             type: Jobs        jobs for the campaign's job board
```

The import page offers this example as a download (`/materials/import-example.zip`,
from `app/static/examples/module/`). The **format guide** (`/materials/format`, linked from
the lobby, the module page, the import page and each editor) shows how to write every part,
with these same files as its examples and the item tags of the game system. Each editor's own
help is the guide's list for its part (`campaigns/format_help.html`). The example background
is also what **New background** starts from (`BACKGROUND_TEMPLATE`; a test keeps them the same).

## Front matter

Every file starts with YAML front matter: `layout: default`, `title` and `type`.
Values are plain strings, except `links` (a list) and `references` (a mapping).
Folders keep the parts tidy; the `type` says what a file is.

| Key | Where | Meaning |
| --- | --- | --- |
| `id` | any | An id used only inside this module, to refer to the file. |
| `parent_id` | articles, maps | The parent, by id. Or `parent`: an exact, unique title. |
| `links` | articles | Related articles, by id. |
| `references` | articles | `[[link text]]: id`, keeping links right after renames. |
| `heart` | articles | `true` for the Heart settlement. |
| `image` | articles | The article's own picture: an `http(s)` image URL. |
| `path_type` | articles | `hidden` or `conditional` (paths). |
| `map_type` | maps | `realm`, `dungeon`, `forest` or `freeform`. |
| `article` | maps | The map belongs to this article (a dungeon point and its rooms). |
| `map` | maps | A drawing file to load, e.g. `maps/world.excalidraw`. |
| `format`, `version` | module.md | `kettlewright-module`, `2`. |

## The parts

**module.md** (`type: Module`) names the module. Its text is the module's front
page: it becomes the module's description, shown first when the module is read as
a wiki and editable in the module's settings. (Files added to a module that already
has a description keep their front page as an Overview article.)

**Maps** (`type: Map`) have no text of their own: a title, a type, and one fenced
`kettlewright-map` block with the drawing, the points (each an article, by id, with
its number and position) and the paths (each a Path article joining two points).
Kettlewright writes this block when exporting; write a map file without it for an
empty map to draw, or with `map:` to load a hand-drawn `.excalidraw` scene (see
`docs/examples/hand-drawn-module/`). A point that has a map of its own (a dungeon on a
realm) is an article; its map is a map file with `article: <its id>`.

**Articles** are any article type (NPC, Settlement, Dungeon, Lore, Note…). Without
front matter, the title comes from the first `# heading` (or the file name) and the
type is Note; the preview lets you fix both. Articles link to each other with
`[[Title]]`, `[[Title|label]]`, `[[Title#Heading]]` or relative Markdown links.

**Backgrounds** (`type: Background`) are character options; see
[Campaigns: module format](campaigns.md#module-format) for their Markdown. JSON
backgrounds are not imported.

**Items** (`type: Items`) are gear, relics and spellbooks the party can find. One file
holds several: each item is a `###` heading with its name and its tags in brackets,
its description (Markdown) below. Text before the first heading is an error.

```markdown
---
layout: default
title: Relics
type: Items
---
### The Eye of Vuk
A heavy iron medallion strung on a fine silver chain.
- A WIL save is required every time the amulet is put on.

### Fletcher's Ire [bulky, charges 3/3]
A heavy bar of tungsten, marked with symbols.
```

Tags are those of background gear: `petty`, `bulky`, `d6`, `1 Armor`, `bonus defense`,
`uses 3`, `charges 2/3`, `blast`, `armor inactive` (armor that counts once switched on); any
other word is a tag of its own. Names are unique in a module. There are no item
articles: a file of `type: Item`, `Relic`, `Spellbook` (or `Gear`, `Weapon`, `Armor`)
imports as a Note. Export writes every module's items to `items/items.md`.

**Monsters** (`type: Monsters`) are creatures the party can meet, like items: one file holds
several, each a `###` heading with its name, the game system's stat line below it, then its
notes (Markdown). The Warden adds copies to a party from its **Add monsters**, where each
module's monsters are listed beside the bestiary.

```markdown
---
layout: default
title: Bestiary
type: Monsters
---
### Blood Olm
8 HP, 14 STR, 11 DEX, 4 WIL, claws (d8+d8)
- Blind, carnivorous humanoids that hunt by heat signature.
- **Critical Damage**: A large chunk of flesh is bitten off (d6 STR damage).
```

In Cairn the stat line is numbers before `HP`, `Armor`, `STR`, `DEX` and `WIL`, then the attack;
only HP is required. Importing also finds the stat blocks written in a module's **articles** (a
heading with a stat line right below it, or a list item such as `- **Bandit Leader:** 6 HP, …`)
and adds each one the module doesn't already have. Export writes every module's monsters to
`monsters/monsters.md`. Names are unique in a module.

**Jobs** (`type: Jobs`) are West Marches missions for the campaign's **job board**. One
file holds several, each a `###` heading with its title, its fields as list items (each
optional), then its details (Markdown). The quest-giver and destination are articles, by
title: of the module, or else of the campaign it joins (one that matches neither is left
out, and the preview says so).

```markdown
---
layout: default
title: Missions
type: Jobs
---
### Raise the Abbey Bell
- **Pay**: 150 gp
- **Quest-giver**: [[Mara the Ferryman]]
- **Destination**: [[The Sunken Abbey]]
- **Travel**: A day along the Old Pilgrim Road, then by boat at low tide.

Mara swears the drowned bell still rings on moonless nights.
```

Imported jobs are drafts. The Warden posts them on the job board (the **Jobs** tab of the
campaign page's Contents), where every party of the campaign sees them on its **Jobs** tab;
a player takes one for their party, or the Warden assigns it. Taking a job shows the party its quest-giver and
destination. The Warden can release it, or mark it done (its pay goes to the party's
Stash) or failed. Export writes a module's jobs to `jobs/jobs.md`; their place on the
board stays in the campaign.

## Importing

Nothing is added until you review the preview and confirm. The preview lists the
module's parts apart: its maps (points, paths, drawing elements), its articles as a
tree, its backgrounds, its items, its monsters and its jobs. Everything becomes one module of a campaign (or is added
to an existing module with **Add files**), privately: nothing is revealed to a party.
Ids never refer to existing records.

**Older archives** still import: `campaign.md` (`type: Campaign`), `maps/*.json`
sidecars, `manifest.json`, and `map:` on a Realm, Dungeon, Forest or Freeform
article. In those, every such article is a map; in format 2, only map files are.

## Limits

50 MB archive, 500 files, 512 KB per Markdown file (16 MB for files in `maps/` and
for `.excalidraw`/JSON drawings), 100 MB unpacked, 64 KB of front matter, 50,000
description characters, 20 hierarchy levels. A map holds 200 points, 800 paths and a
12 MB drawing of 2000 elements. Image URLs stay as references and are not fetched.
Archive entries are read without extracting paths; links and special TAR members
are rejected. A preview expires after one hour.

## Adding a part

A new part (say, missions) needs: an entry in `MODULE_PARTS`; its storage; a section
on the module page (list, **New …**, edit); its Markdown type, read in
`campaign_import.preview_files` and written in `campaign_export.export_archive`
under its folder; and its count in `module_counts`/`preview_counts`.
