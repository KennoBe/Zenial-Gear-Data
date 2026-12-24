# Zenial Gear Data

A compact gear database for the game "WoW Forever" (Classic-style, level 1-60, client 1.60.1, wago product `wowf`).
A small pipeline builds it every day from open sources and publishes these files:

- `data/manifest.json` - revision, hash, size, counts and the source versions
- `data/gear.json` - items, where they come from, and the NPCs, objects, quests and zones they reference
- `data/auction.json` and `data/auction-manifest.json` - names of the items the auction house can hold

Both files are loaded over HTTPS by the ZENIAL Companion. They contain no timestamps, so unchanged data never creates a commit.

This project is not affiliated with or endorsed by Blizzard Entertainment. World of Warcraft is a trademark of Blizzard Entertainment, Inc.

## Sources

| Source | Used for | License |
|---|---|---|
| [wago.tools](https://wago.tools/db2) game tables (build of product `wowf`) | item budget, weapon damage, armor, spell effects, recipes and spell names (en/de), names (en/de), zones, maps, professions, factions | game data, fetched politely and cached per build |
| [wago.tools hotfixes](https://wago.tools/hotfixes) (product `wowf`, table `ItemSparse`) | items that reach the game only as hotfixes (new items, changed values); they replace the rows of the game tables | game data, read 25 rows per page with 1 s between pages; imports of other locales than `enUS` and `deDE` are stepped over; the row of the latest push wins; after the first run of a build only the new rows |
| [Questie/QuestieDB](https://github.com/Questie/QuestieDB) `data/Forever/*.lua` | Forever quests, NPC/object spawns and levels, vendor and drop hints | the Questie team allows copies under GPL-3.0 terms, see its [LICENSE.md](https://github.com/Questie/QuestieDB/blob/master/LICENSE.md) |
| [vmangos/core](https://github.com/vmangos/core/releases/tag/db_latest) release `db_latest`, asset `db-sqlite-*.zip` | loot tables with chances, vendors, trainers, quest rewards, German NPC/quest names, Classic item templates for items missing in the game tables | GPL-2.0-or-later |
| [AllTheThings](https://github.com/ATTWoWAddon/AllTheThings) `.contrib/.db/forever/dungeons & raids/` | boss loot of Hyjal Summit and The Barrow Deeps | MIT, see `THIRD-PARTY-NOTICES.md` |

This repository is licensed under GPL-3.0 (see `LICENSE`).

Downloaded files are treated as untrusted data: they are cached in `.cache/`, never executed (Lua tables are read by a small own parser, SQLite is opened read-only, only the one expected file is taken out of the ZIP, downloads have size limits).

## Data format

`data/gear.json` is UTF-8 with LF line endings and valid JSON. Each record sits on its own line and records are sorted by id.

```
{"schema":1,"game":"1.60.1.71346",
"classes":{"WARRIOR":{...}},
"npcs":{"<id>":{...}}, "objects":{...}, "quests":{...}, "zones":{...}, "instances":{...},
"factions":{...}, "skills":{...}, "sets":{...}, "items":{"<id>":{...}},
"recipes":{"<spell id>":{...}}, "ritems":{"<item id>":{...}}}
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
| `pd` | estimated damage per second from proc effects (trigger "on hit"), two decimals, only if the proc does damage; see below |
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

Proc damage (`pd`) is an estimate: damage per cast times casts per minute, divided by 60.

- Damage per cast comes from the effects of the proc spell: direct school damage (spell effect 2) counts with its base value (the spread of the game's `Variance` is symmetric, so the mean is the base value); periodic damage (aura 3) counts per tick times ticks, where ticks are the spell duration divided by the tick period. If the spell triggers another spell (trigger spell, proc trigger or periodic trigger), that spell is followed one step. Healing, buffs, power drains and every other effect do not count; a proc without damage has no `pd`.
- Rate: the `BaseProcRate` of the spell's SpellProcsPerMinute row (looked up through SpellAuraOptions, also for the triggered spell). Without such a row the standard of 2 casts per minute applies, the same as in the Companion's GearQuest. A bare ProcChance is not converted, because the weapon speed does not belong to the spell.
- Limits: spell power and attack power coefficients, crits, resistances, armor, target count (chain or area), charges and cooldown limits are not modelled. Values of 200 or more are dropped as implausible. Only items from the game tables get `pd`, not estimated Classic items (`e`).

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

Boss loot of Hyjal Summit and The Barrow Deeps comes from AllTheThings (`pipeline/raidloot.py`) and is read anew by every build. One NPC stands for each encounter, also where several fight or a chest holds the loot (the Council of Thorns, the Cache of the Warden of Sonya Darkhallow). Its name is the one of the encounter in the game tables (`DungeonEncounter`). These drops have no `p`; loot of other enemies in the raids is not included. The pieces of the tier 1 sets (item sets 2098 to 2115) name the boss that drops their token; the token is exchanged for the piece by a quest in Mount Hyjal. If an encounter has no loot in the file any more, the build stops instead of losing it.

### classes

What each class can wear and the stat weights of its builds, see [weights/README.md](weights/README.md).

### npcs, objects, quests

- npc: `n, de, lo, hi` (level range), `r` (0 normal, 1 elite, 2 rare elite, 3 boss, 4 rare), `z` zone (AreaTable id), `m` UI map id, `x, y` (0-100), `i` instance map id (instead of coordinates), `f` ("A" or "H" if friendly to one side only).
- object: `n, de, z, m, x, y, i`.
- quest: `n, de, l` level, `rl` required level, `f` ("A"/"H" from the classic race bits), `cl` class mask, `s` starter `["n"|"o"|"i", id]` (npc, object, item), `z`.
- `zones`: `{n, de, m?}`, `instances`: `{n, de, raid?}`, `factions`: `{n, de}`, `skills`: `{n, de, ic?}` (`ic` only for the nine professions: icon file id from SkillLine `SpellIconFileID`, else the icon of its `SpellBookSpellID` spell), `sets`: `{n, de, items}`.

### recipes and ritems

Crafting recipes of the professions Alchemy (171), Blacksmithing (164), Enchanting (333), Engineering (202), Leatherworking (165), Tailoring (197), Cooking (185), First Aid (129) and Fishing (356). They are separate from `items`: recipe items are item class 9 and never appear in `items`. The schema stays 1; both sections only add to the file.

`recipes` is keyed by the id of the crafting spell:

| key | meaning |
|---|---|
| `n`, `de` | spell name (English, German); `de` only if it differs |
| `sk` | profession, a key of `skills` |
| `it` | item the spell makes (item id, any item class); missing for enchantments |
| `lv` | skill level it can be learned at (trainers and recipe items first, then the game table if it says more than 1); missing if unknown |
| `au` | `1` if the profession teaches it automatically (SkillLineAbility AcquireMethod other than 0), shown as "learned with the profession"; such a recipe usually has no `tr` and no `ri` |
| `ri` | recipe items that teach it (keys of `ritems`, sorted) |
| `tr` | trainer NPCs (keys of `npcs`, with place), at most 4 per faction side, those with a known place first |
| `ic` | icon file id: the made item's (Item `IconFileDataID`, else its appearance), for enchantments (and items without an icon) the spell's (SpellMisc `SpellIconFileDataID`) |
| `q` | quality of the made item (ItemSparse `OverallQualityID`, 0-7); missing for enchantments and items only known to Item |
| `y` | skill level from which the recipe is yellow (SkillLineAbility `TrivialSkillLineRankLow`); missing if 0 |
| `g` | skill level from which it is grey (`TrivialSkillLineRankHigh`) |
| `rg` | materials of one cast as `[item id, count]` (SpellReagents), item ids are keys of `materials` |
| `nu` | how many items one cast makes; missing if 1 |
| `c`, `k`, `s`, `rl` | class, subclass, inventory type and required level of the made item, as for items |
| `sl` | for enchantments: inventory type of the item it goes on (SpellEquippedItems), 13 any weapon, 17 two-handed weapon |

Difficulty colours: orange from `lv` (or from the start if missing), yellow from `y`, green between `y` and `g`, grey from `g`. `lv` is the learn level from trainers and recipe items and can lie above `y` for some recipes.

`materials` is keyed by item id: `n`, `de`, `q`, `ic` as for items (a material the game tables do not name has no `n`), and `vp`, the price in copper of one piece at a vendor with unlimited stock (vmangos vendors, for newer items Questie; price from ItemSparse, rounded up).

`ritems` is keyed by the item id of the recipe item:

| key | meaning |
|---|---|
| `n`, `de` | name (English, German) |
| `q` | quality 0-5 |
| `ic` | icon file id |
| `sk` | profession, a key of `skills` |
| `rk` | skill level the item requires; missing if none |
| `sp` | the crafting spell it teaches, a key of `recipes` |
| `vp` | the price in copper at a vendor, if one sells it (often in limited stock; price from ItemSparse, before any reputation discount) |
| `src` | where to get it, same objects and order as for items |

A crafting spell is listed by the rule of the addon generator `_dev/tools/community_craft_data.py` in the `wow` repository (both are kept the same; each notes this in its comment): TrivialSkillLineRankHigh is above 0, SpellName is no placeholder, and the spell is an enchantment (spell effects 53, 54, 92) or creates (effect 24) an item that exists in ItemSparse (hotfix rows count; no placeholder name) or in Item. Recipes without a trainer, a recipe item or a known source stay in; they only lack `tr` and `ri`. Per profession the count equals the addon's list (2 470 recipes at game build 1.60.1.71542). A recipe item is item class 9 in Item with a name in ItemSparse; one without a name is left out of `ritems`, its recipe stays. Every recipe item of a listed recipe is in `ritems`, with or without a source. Trainers come from vmangos `npc_trainer` (by NPC) and `npc_trainer_template` (through `creature_template.trainer_id`); both list the learn spell, which the pipeline follows (effect 36) to the crafting spell. The recipe-item sources use the same gathering as for items.

### German names

wago.tools does not always have German hotfix rows for a game build (for 1.60.1.71542 only English, Korean and Chinese imports exist). A name that only a hotfix adds or changes then has no German text in the game tables. The build takes it from the previous `data/gear.json` as long as the English name is the same; `data/auction.json` gets its missing German names from these finished items and recipe items. `pipeline.validate` refuses data where the share of items, recipes or ritems with `de` fell by more than 5 percent (relative) against the committed `data/gear.json`.

### manifest

`schema`, `revision` (first 16 hex digits of the SHA-256 of `gear.json`), `sha256`, `bytes`, `game`, `counts` (`items`, `estimated`, `withSource`, `withoutSource`, `q2to5`, `recipes`, `ritems`, ...), `sources` (name, url, license, version).

### data/auction.json

Names of everything that can be on offer in the auction house, for the auction page of the ZENIAL Companion. `data/auction-manifest.json` describes it (schema, revision, sha256, bytes, game). One item per line, sorted by id:

`"2589":["Linen Cloth","Leinenstoff",132889,1,7,5,0,0,13]` = name (English), name (German, null when equal or missing), icon file id, quality, item class, subclass, inventory type, required level, vendor price in copper. The vendor price is the stored one only for items flagged as fixed price; for other equipment the game computes it, and `pipeline/prices.py` does the same (from the tables `ImportPrice*`, `ItemPriceBase` and `ItemClass`).

It holds every named item of `ItemSparse` (hotfixes included) that is not bound on pickup or to a quest.

## Corrections by hand

- `overrides/sources.json`: additional sources, `{"<item id>": [{"t": "quest", "id": 1}]}`
- `overrides/npcs.json`: where an NPC without a known spawn is, `{"<npc id>": {"i": 409}}` (instance) or `{"z": 1377}` (zone)
- `overrides/exclude.json`: items nobody can get
- `overrides/items.json`: items the sources do not know yet, with the quests and npcs their sources need, in the format of `data/gear.json`:
  `{"items": {"<id>": {...}}, "quests": {"<id>": {...}}, "npcs": {"<id>": {...}}}`.
  If the sources have the item but no source for it, the game values are used and the entry only adds its `src` (`{"src": [...]}` is enough).
  An item missing in the sources needs a complete entry. Quests and npcs from Questie or vmangos win over the entries here.
  As soon as the sources have the item with a source, the build removes the entry (and the quests and npcs only it used) from the file.
  Some drops of Umbrinoth and Sonya Darkhallow that AllTheThings does not list yet come from [wowsims/forever](https://github.com/wowsims/forever) (MIT).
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

`.github/workflows/update.yml` runs daily: tests, build, validate, and only if `data/` (all four files) or `overrides/items.json` changed it commits as `github-actions[bot]`. The hotfixes are kept in the Actions cache between runs. Reading all hotfixes of a new game build can take more than one run: with `HOTFIX_TIME_BUDGET` (seconds) the build stops in time, keeps the pages read so far and exits with code 75; the next run goes on, and nothing is built or committed before all pages are read.

## Known limits

- Items that are missing in the game tables, their hotfixes and the Classic item templates are only included when entered in `overrides/items.json`.
- New quests (for example of new dungeons) are missing until Questie has them; their rewards need an entry in `overrides/items.json` to get a source.
- NPCs that are spawned by scripts have no location.
- Drop chances come from the Classic loot tables and may differ in Forever.
- Robes use the chest armor factor (the game table has none for robes).
