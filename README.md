# Zenial Gear Data

A compact gear database for the game "WoW Forever" (Classic-style, level 1-60, client 1.60.1, wago product `wowf`).
A small pipeline builds it every day from open sources and publishes two files:

- `data/manifest.json` - revision, hash, size, counts and the source versions
- `data/gear.json` - items, where they come from, and the NPCs, objects, quests and zones they reference

Both files are loaded over HTTPS by the ZENIAL Companion. They contain no timestamps, so unchanged data never creates a commit.

This project is not affiliated with or endorsed by Blizzard Entertainment. World of Warcraft is a trademark of Blizzard Entertainment, Inc.

## Sources

| Source | Used for | License |
|---|---|---|
| [wago.tools](https://wago.tools/db2) game tables (build of product `wowf`) | item budget, weapon damage, armor, spell effects, names (en/de), zones, maps, professions, factions | game data, fetched politely and cached per build |
| [wago.tools hotfixes](https://wago.tools/hotfixes) (product `wowf`, table `ItemSparse`) | items that reach the game only as hotfixes (new items, changed values); they replace the rows of the game tables | game data, read 25 rows per page with 1 s between pages; after the first run of a build only the new rows |
| [Questie/QuestieDB](https://github.com/Questie/QuestieDB) `data/Forever/*.lua` | Forever quests, NPC/object spawns and levels, vendor and drop hints | the Questie team allows copies under GPL-3.0 terms, see its [LICENSE.md](https://github.com/Questie/QuestieDB/blob/master/LICENSE.md) |
| [vmangos/core](https://github.com/vmangos/core/releases/tag/db_latest) release `db_latest`, asset `db-sqlite-*.zip` | loot tables with chances, vendors, quest rewards, German NPC/quest names, Classic item templates for items missing in the game tables | GPL-2.0-or-later |

This repository is licensed under GPL-3.0 (see `LICENSE`).

Downloaded files are treated as untrusted data: they are cached in `.cache/`, never executed (Lua tables are read by a small own parser, SQLite is opened read-only, only the one expected file is taken out of the ZIP, downloads have size limits).

## Data format

`data/gear.json` is UTF-8 with LF line endings and valid JSON. Each record sits on its own line and records are sorted by id.

```
{"schema":1,"game":"1.60.1.71346",
"classes":{"WARRIOR":{...}},
"npcs":{"<id>":{...}}, "objects":{...}, "quests":{...}, "zones":{...}, "instances":{...},
"factions":{...}, "skills":{...}, "sets":{...}, "items":{"<id>":{...}}}
```

Only referenced npcs, objects, quests, zones, instances, factions, skills and sets are written. German texts (`de`) are left out when missing; fall back to the English `n`.

### items

| key | meaning |
|---|---|
| `n`, `de` | name (English, German) |
| `ic` | file id of the icon in the game files |
| `q` | quality 1-5 |
| `il`, `rl` | item level, required level |
| `s` | inventory type (1 head, 2 neck, 3 shoulder, 5 chest, 6 waist, 7 legs, 8 feet, 9 wrist, 10 hands, 11 finger, 12 trinket, 13 one-hand, 14 shield, 15 ranged, 16 back, 17 two-hand, 20 robe, 21 main hand, 22 off hand, 23 held in off-hand, 25 thrown, 26 ranged right, 28 relic) |
| `c`, `k` | item class (2 weapon, 4 armor) and subclass |
| `cl` | class mask, only if restricted |
| `ra` | race mask (bit raceId-1, low 32 bits), only if restricted |
| `b` | bonding (1 on pickup, 2 on equip, 3 on use) |
| `u` | 1 if unique |
| `set` | item set id |
| `ar` | base armor |
| `d` | weapon `[min, max, speed, dps]`; dps is derived from the rounded damage range, like the tooltip |
| `st` | stats, see below |
| `fx` | effect texts `[{t:"equip"/"use"/"proc", de, en}]` for effects that are not stats |
| `e` | `1` = estimated: the item is missing in the game tables and their hotfixes, values come from the Classic item template (vmangos). Forever may have changed such items. |
| `src` | where to get it, best first |

Stats (`st`) are whole numbers except where noted:

`str agi sta int spi` primary stats, `ap` attack power (melee and ranged), `rap` extra ranged attack power, `fap` (reserved, feral),
`sp` spell power (damage and healing), `sp_fire sp_frost sp_nature sp_shadow sp_arcane sp_holy` school damage only (spell damage that applies to all schools is written to every school),
`heal` healing only, `mp5`, `hp5`, `hit`, `crit` (melee/ranged, percent), `shit`, `scrit` (spell, percent), `haste` (rating), `exp` (expertise rating),
`def` (defense skill), `dodge`, `parry`, `block` (percent), `bv` block value, `r_fire r_frost r_nature r_shadow r_arcane` resistances,
`hp`, `mana`, `barmor` (bonus armor), `wskill`.

- Forever stores hit, crit, dodge, parry and block as ratings. At level 60 one percent is 10 hit, 14 crit, 12 dodge, 15 parry or 5 block rating, so these are written as percent (two decimals). Hit and crit count for spells, too; `shit` and `scrit` only appear where an effect names spells alone. Equip effects that grant percent are added to the same keys. `haste` and `exp` are the raw values from the game.
- `wskill` is an object `{ "<skillLineId>": bonus }`, for example `{"172": 3}` for +3 two-handed axes (SkillLine ids: 43 swords, 44 axes, 54 maces, 55 two-handed swords, 160 two-handed maces, 172 two-handed axes, 173 daggers, 473 fist weapons, and so on).
- Item stats come from the item budget (`StatPercentEditor * RandPropPoints / 10000`, rounded). Equip effects are translated into stats where possible. Effects that cannot be a stat (and stats without a key, such as spell penetration, weapon damage, profession skills or "against Undead" bonuses) become `fx` texts. Texts with placeholders that cannot be resolved are dropped.

Sources in `src`:

| source | meaning |
|---|---|
| `{t:"quest", id}` | quest reward (up to 12) |
| `{t:"vendor", id}` | sold by an NPC (up to 4 per faction side) |
| `{t:"craft", sk, lv?, sp}` | crafted: skill line, skill level it can be learned at (if known), spell |
| `{t:"drop", id, p?}` | dropped by an NPC, `p` in percent (missing if only Questie knows the drop) |
| `{t:"obj", id, p?}` | found in an object, such as a chest (chance of at least 0.05 percent) |
| `{t:"cont", id, n, de?}` | found in a container item |
| `{t:"world", lo, hi}` | dropped by many different creatures of this level range (more than 12 non-boss creatures); bosses and rares with at least 1 percent are still listed on their own |
| `{t:"pvp", rank}` | requires this PvP rank |
| `{t:"rep", f, lv}` | requires reputation with faction `f`, `lv` is the game's reputation rank (3 neutral, 4 friendly, 5 honored, 6 revered, 7 exalted) |

At most 8 drops, 8 objects and 8 containers are kept per item, highest chance first.

### classes

What each class can wear and the stat weights of its builds, see [weights/README.md](weights/README.md).

### npcs, objects, quests

- npc: `n, de, lo, hi` (level range), `r` (0 normal, 1 elite, 2 rare elite, 3 boss, 4 rare), `z` zone (AreaTable id), `m` UI map id, `x, y` (0-100), `i` instance map id (instead of coordinates), `f` ("A" or "H" if friendly to one side only).
- object: `n, de, z, m, x, y, i`.
- quest: `n, de, l` level, `rl` required level, `f` ("A"/"H" from the classic race bits), `cl` class mask, `s` starter `["n"|"o"|"i", id]` (npc, object, item), `z`.
- `zones`: `{n, de, m?}`, `instances`: `{n, de, raid?}`, `factions` and `skills`: `{n, de}`, `sets`: `{n, de, items}`.

### manifest

`schema`, `revision` (first 16 hex digits of the SHA-256 of `gear.json`), `sha256`, `bytes`, `game`, `counts` (`items`, `estimated`, `withSource`, `withoutSource`, `q2to5`, ...), `sources` (name, url, license, version).

## Corrections by hand

- `overrides/sources.json`: additional sources, `{"<item id>": [{"t": "quest", "id": 1}]}`
- `overrides/npcs.json`: where an NPC without a known spawn is, `{"<npc id>": {"i": 409}}` (instance) or `{"z": 1377}` (zone)
- `overrides/exclude.json`: items nobody can get
- `overrides/items.json`: items the sources do not know yet, with the quests and npcs their sources need, in the format of `data/gear.json`:
  `{"items": {"<id>": {...}}, "quests": {"<id>": {...}}, "npcs": {"<id>": {...}}}`.
  If the sources have the item but no source for it, the game values are used and the entry only adds its `src` (`{"src": [...]}` is enough).
  An item missing in the sources needs a complete entry. Quests and npcs from Questie or vmangos win over the entries here.
  As soon as the sources have the item with a source, the build removes the entry (and the quests and npcs only it used) from the file.
  The first entries (quest rewards and boss loot of the dungeons, quest givers) were compared by hand against the in-game addon Dungeon Journal by Exehn.
- `weights/classes.json`: classes, builds and stat weights

## Run it locally

Python 3.9 or newer, standard library only.

```
python -m unittest discover -s tests -t .   # tests
python -m pipeline.build                    # download (cached in .cache/) and build data/
python -m pipeline.build --offline          # build from the cache only
python -m pipeline.build --build 1.60.1.71346
python -m pipeline.validate                 # check data/ against the contract
```

The build is deterministic: the same sources produce byte-identical files.
`pipeline.validate` also refuses data where the number of items or items with a source fell by more than 5 percent compared with the committed manifest.

`overrides/sources.json` holds hand-maintained additions: `{"<itemId>": [source, ...]}` using the same source objects as above.

## Automation

`.github/workflows/update.yml` runs daily: tests, build, validate, and only if `data/` or `overrides/items.json` changed it commits as `github-actions[bot]`. The hotfixes are kept in the Actions cache between runs. Reading all hotfixes of a new game build can take more than one run: with `HOTFIX_TIME_BUDGET` (seconds) the build stops in time, keeps the pages read so far and exits with code 75; the next run goes on, and nothing is built or committed before all pages are read.

## Known limits

- Items that are missing in the game tables, their hotfixes and the Classic item templates are only included when entered in `overrides/items.json`.
- New quests (for example of new dungeons) are missing until Questie has them; their rewards need an entry in `overrides/items.json` to get a source.
- wago.tools lists the hotfixes of `wowf` in English only: items that exist only as hotfixes have no German name.
- NPCs that are spawned by scripts have no location.
- Drop chances come from the Classic loot tables and may differ in Forever.
- Robes use the chest armor factor (the game table has none for robes).
