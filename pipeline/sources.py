"""Where items come from: quests, loot, vendors, crafting, requirements, and the locations of it all."""
import collections
import os

from . import fetch, luatable
from .items import _f, _i
from .recipes import pick_teachers

FINAL_PATCH = 10
MAX_DROPS = 8
MAX_VENDORS = 4
MAX_QUESTS = 12
MAX_CRAFT = 4
WORLD_THRESHOLD = 12
MIN_OBJECT_CHANCE = 0.05

ALLIANCE_BITS = 1 | 4 | 8 | 64
HORDE_BITS = 2 | 16 | 32 | 128
FULL_CLASS_MASK = 0x5DF

# source type -> sort rank (best first)
RANK = {"quest": 0, "vendor": 1, "craft": 2, "rep": 3, "pvp": 4, "boss": 5, "drop": 6, "obj": 7, "cont": 8, "world": 9}


class Questie:
    """Questie Forever databases (data only, parsed without executing anything)."""

    FILES = (("foreverItemDB.lua", "QuestieDB.itemData", "items"),
             ("foreverNpcDB.lua", "QuestieDB.npcData", "npcs"),
             ("foreverObjectDB.lua", "QuestieDB.objectData", "objects"),
             ("foreverQuestDB.lua", "QuestieDB.questData", "quests"))

    def __init__(self, folder):
        for fname, var, attr in self.FILES:
            with open(os.path.join(folder, fname), "r", encoding="utf-8") as fh:
                text = fh.read()
            data = luatable.parse_table(luatable.extract_long_string(text, var))
            setattr(self, attr, {int(k): v for k, v in data.items() if isinstance(k, int)})

    @staticmethod
    def get(rec, index, default=None):
        """Field `index` (1-based, as in the Questie key tables) of a record."""
        if rec is None or index - 1 >= len(rec):
            return default
        v = rec[index - 1]
        return default if v is None else v


def _level_to_int(v):
    return _i(v)


def faction_from_races(mask):
    """'A', 'H' or None from the classic race bits; unknown high bits are ignored."""
    low = mask & 0xFF
    a, h = bool(low & ALLIANCE_BITS), bool(low & HORDE_BITS)
    if a and not h:
        return "A"
    if h and not a:
        return "H"
    return None


def level_span(creatures):
    """The level range most droppers are in: the outer tenth on both sides is left out, so a few odd creatures do not widen it."""
    lows, highs = sorted(c["lo"] for c in creatures), sorted(c["hi"] for c in creatures)
    cut = len(lows) // 10
    return lows[cut], highs[-1 - cut]


class VM:
    """Read-only access to the vmangos world database."""

    def __init__(self, conn):
        self.c = conn
        valid = "patch_min <= %d AND patch_max >= %d" % (FINAL_PATCH, FINAL_PATCH)
        self.creature_tpl = {}
        for r in conn.execute("SELECT entry, name, level_min, level_max, rank, loot_id, vendor_id, trainer_id FROM creature_template "
                              "WHERE patch <= %d ORDER BY entry, patch" % FINAL_PATCH):
            self.creature_tpl[r["entry"]] = r
        self.object_tpl = {}
        for r in conn.execute("SELECT entry, name, type, data1 FROM gameobject_template "
                              "WHERE patch <= %d ORDER BY entry, patch" % FINAL_PATCH):
            self.object_tpl[r["entry"]] = r
        self.creature_maps = collections.defaultdict(collections.Counter)
        for r in conn.execute("SELECT id, map FROM creature WHERE " + valid):
            self.creature_maps[r["id"]][r["map"]] += 1
        self.object_maps = collections.defaultdict(collections.Counter)
        for r in conn.execute("SELECT id, map FROM gameobject WHERE " + valid):
            self.object_maps[r["id"]][r["map"]] += 1
        self.loot = {}
        for name in ("creature_loot_template", "reference_loot_template", "gameobject_loot_template", "item_loot_template"):
            self.loot[name] = self._load_loot(name, valid)
        self._loot_cache = {}
        self.vendor = collections.defaultdict(set)
        for r in conn.execute("SELECT entry, item FROM npc_vendor"):
            self.vendor[r["entry"]].add(r["item"])
        self.vendor_tpl = collections.defaultdict(set)
        for r in conn.execute("SELECT entry, item FROM npc_vendor_template"):
            self.vendor_tpl[r["entry"]].add(r["item"])
        # items some vendor sells without a limit; `vendor_items` are all items vmangos vendors sell
        vendor_rows = [r for tab in ("npc_vendor", "npc_vendor_template") for r in conn.execute("SELECT item, maxcount FROM %s" % tab)]
        self.vendor_items = {r["item"] for r in vendor_rows}
        self.vendor_unlimited = {r["item"] for r in vendor_rows if not r["maxcount"]}
        teaches = self._teaches(conn)
        self.learn_level = self._learn_levels(conn, teaches)
        self.trainers = self._trainers(conn, teaches)
        self.quests = {}
        for r in conn.execute("SELECT * FROM quest_template WHERE patch <= %d ORDER BY entry, patch" % FINAL_PATCH):
            self.quests[r["entry"]] = r
        self.quest_start = {}
        for tab, kind in (("creature_questrelation", "n"), ("gameobject_questrelation", "o")):
            for r in conn.execute("SELECT id, quest FROM %s WHERE %s" % (tab, valid)):
                self.quest_start.setdefault(r["quest"], (kind, r["id"]))
        self.creature_de = {r["entry"]: r["name_loc3"] for r in conn.execute(
            "SELECT entry, name_loc3 FROM locales_creature") if r["name_loc3"]}
        self.object_de = {r["entry"]: r["name_loc3"] for r in conn.execute(
            "SELECT entry, name_loc3 FROM locales_gameobject") if r["name_loc3"]}
        self.quest_de = {r["entry"]: r["Title_loc3"] for r in conn.execute(
            "SELECT entry, Title_loc3 FROM locales_quest") if r["Title_loc3"]}

    @staticmethod
    def _teaches(conn):
        """Learn spell -> the spell it teaches (effect 36)."""
        teaches = {}
        for r in conn.execute("SELECT * FROM spell_template ORDER BY entry, build"):
            for n in "123":
                if r["effect" + n] == 36 and r["effectTriggerSpell" + n]:
                    teaches[r["entry"]] = r["effectTriggerSpell" + n]
        return teaches

    def _trainers(self, conn, teaches):
        """Spell -> set of trainer NPC ids: npc_trainer by NPC entry, npc_trainer_template through
        creature_template.trainer_id. A trainer that teaches a learn spell also teaches the spell behind it."""
        by_template = collections.defaultdict(set)
        for nid, r in self.creature_tpl.items():
            if r["trainer_id"]:
                by_template[r["trainer_id"]].add(nid)
        out = collections.defaultdict(set)
        final = "build_min <= 5875 AND build_max >= 5875"
        for table, npcs_of in (("npc_trainer", lambda e: {e}), ("npc_trainer_template", lambda e: by_template.get(e, ()))):
            for r in conn.execute("SELECT entry, spell FROM %s WHERE %s" % (table, final)):
                for spell in {r["spell"], teaches.get(r["spell"])} - {None}:
                    out[spell].update(npcs_of(r["entry"]))
        return out

    @staticmethod
    def _learn_levels(conn, teaches=None):
        """Spell -> lowest profession skill it can be learned at, from trainers and recipe items (both hold a spell that teaches it)."""
        if teaches is None:
            teaches = VM._teaches(conn)
        levels = {}

        def note(spell, level):
            for s in {spell, teaches.get(spell)} - {None}:
                levels[s] = min(level, levels.get(s, level))

        for table in ("npc_trainer", "npc_trainer_template"):
            for r in conn.execute("SELECT spell, reqskillvalue FROM %s WHERE reqskillvalue > 0" % table):
                note(r["spell"], r["reqskillvalue"])
        for r in conn.execute("SELECT spellid_1, spellid_2, required_skill_rank FROM item_template "
                              "WHERE class = 9 AND required_skill_rank > 0 ORDER BY entry, patch"):
            for spell in (r["spellid_1"], r["spellid_2"]):
                if spell:
                    note(spell, r["required_skill_rank"])
        return levels

    def _load_loot(self, table, valid):
        rows = collections.defaultdict(dict)
        q = ("SELECT entry, item, ChanceOrQuestChance AS chance, groupid, mincountOrRef AS ref, maxcount "
             "FROM %s WHERE %s ORDER BY patch_min, patch_max" % (table, valid))
        for r in self.c.execute(q):
            rows[r["entry"]][(r["item"], r["groupid"])] = (r["item"], r["chance"], r["groupid"], r["ref"], r["maxcount"])
        return {k: list(v.values()) for k, v in rows.items()}

    def loot_chances(self, table, entry, _depth=0):
        """Chance in percent per item for one kill/open of a loot template (references resolved)."""
        key = (table, entry)
        if key in self._loot_cache:
            return self._loot_cache[key]
        self._loot_cache[key] = {}  # cycle guard
        if _depth > 6:
            return {}
        result = {}

        def add(item, p):
            result[item] = 1.0 - (1.0 - result.get(item, 0.0)) * (1.0 - p)

        def emit(row, p):
            item, _chance, _group, ref, maxcount = row
            if ref < 0:
                sub = self.loot_chances("reference_loot_template", -ref, _depth + 1)
                rolls = max(1, maxcount)
                for it, q in sub.items():
                    add(it, 1.0 - (1.0 - p * q / 100.0) ** rolls)
            else:
                add(item, p)

        groups = collections.defaultdict(list)
        for row in self.loot[table].get(entry, []):
            groups[row[2]].append(row)
        for gid, rows in groups.items():
            if gid == 0:
                for row in rows:
                    if row[1] > 0:  # negative chance = quest item
                        emit(row, row[1] / 100.0)
            else:
                explicit = [r for r in rows if r[1] > 0]
                zero = [r for r in rows if r[1] == 0]
                for r in explicit:
                    emit(r, r[1] / 100.0)
                rest = max(0.0, 100.0 - sum(r[1] for r in explicit))
                for r in zero:
                    emit(r, rest / len(zero) / 100.0)
        result = {k: v * 100.0 for k, v in result.items()}
        self._loot_cache[key] = result
        return result


class Gatherer:
    def __init__(self, tables, questie, vm, npc_places=None):
        self.npc_places = npc_places or {}
        self.t = tables
        self.q = questie
        self.vm = vm
        self.areas = {_i(r["ID"]): r for r in _rows(tables, "AreaTable")}
        self.areas_de = {_i(r["ID"]): r["AreaName_lang"] for r in _rows(tables, "AreaTable", "deDE")}
        self.maps = {_i(r["ID"]): r for r in _rows(tables, "Map")}
        self.maps_de = {_i(r["ID"]): r["MapName_lang"] for r in _rows(tables, "Map", "deDE")}
        uimap = {_i(r["ID"]): _i(r["Type"]) for r in _rows(tables, "UiMap")}
        best = {}
        for r in _rows(tables, "UiMapAssignment"):
            area = _i(r["AreaID"])
            if not area:
                continue
            ui = _i(r["UiMapID"])
            key = (0 if uimap.get(ui) == 3 else 1, _i(r["OrderIndex"]), ui)
            if area not in best or key < best[area][0]:
                best[area] = (key, ui)
        self.area_ui = {a: v[1] for a, v in best.items()}
        self.factions = {_i(r["ID"]): r for r in _rows(tables, "Faction")}
        self.factions_de = {_i(r["ID"]): r["Name_lang"] for r in _rows(tables, "Faction", "deDE")}
        self.skill_names = {_i(r["ID"]): r for r in _rows(tables, "SkillLine")}
        self.skill_de = {_i(r["ID"]): r["DisplayName_lang"] for r in _rows(tables, "SkillLine", "deDE")}
        self._npc = {}
        self._obj = {}
        self._quest = {}
        self.used_zones = set()
        self.used_instances = set()
        self.used_factions = set()
        self.used_skills = set()

    # ---- locations ---------------------------------------------------------
    def ui_map(self, area):
        seen = 0
        while area and seen < 6:
            if area in self.area_ui:
                return self.area_ui[area]
            area = _i(self.areas.get(area, {}).get("ParentAreaID", 0))
            seen += 1
        return None

    def instance_of_map(self, map_id):
        m = self.maps.get(map_id)
        if m and _i(m["InstanceType"]) in (1, 2):
            return map_id
        return None

    def _locate(self, rec, spawns, zone_id, vm_maps):
        """Return dict with i or z/m/x/y."""
        out = {}
        inst = None
        if vm_maps:
            top = vm_maps.most_common(1)[0][0]
            inst = self.instance_of_map(top)
        if inst is None and not vm_maps:
            area = self.areas.get(zone_id or 0)
            if area:
                inst = self.instance_of_map(_i(area["ContinentID"]))
        if inst is not None:
            out["i"] = inst
            self.used_instances.add(inst)
            return out
        zones = {z: pts for z, pts in (spawns or {}).items() if isinstance(z, int) and z > 0 and pts}
        best_zone = None
        if zones:
            best_zone = max(zones, key=lambda z: (len(zones[z]), -z))
            pts = [p for p in zones[best_zone] if isinstance(p, list) and len(p) >= 2 and p[0] is not None and 0 <= p[0] <= 100 and 0 <= p[1] <= 100]
            if pts:
                cx = sum(p[0] for p in pts) / len(pts)
                cy = sum(p[1] for p in pts) / len(pts)
                p = min(pts, key=lambda p: ((p[0] - cx) ** 2 + (p[1] - cy) ** 2, p[0], p[1]))
                out["x"], out["y"] = round(p[0], 1), round(p[1], 1)
        zone = best_zone or (zone_id if zone_id and zone_id > 0 else None)
        if zone and zone in self.areas:
            out["z"] = zone
            self.used_zones.add(zone)
            m = self.ui_map(zone)
            if m:
                out["m"] = m
        if "x" in out and "z" not in out:
            del out["x"], out["y"]
        return out

    def _known_place(self, place):
        """A hand maintained place (overrides/npcs.json) of something the sources have no spawn for."""
        if place.get("i") in self.maps:
            self.used_instances.add(place["i"])
            return {"i": place["i"]}
        if place.get("z") in self.areas:
            self.used_zones.add(place["z"])
            m = self.ui_map(place["z"])
            return dict(place, m=m) if m else dict(place)
        return {}

    def hand_entity(self, rec, quest=False):
        """A quest or npc from overrides/items.json; its place goes through _known_place (m is derived,
        quests keep only the zone)."""
        if rec is None:
            return None
        out = {k: v for k, v in rec.items() if k not in ("z", "m", "x", "y", "i")}
        place = {k: rec[k] for k in (("z",) if quest else ("i", "z", "x", "y")) if k in rec}
        loc = self._known_place(place) if place else {}
        out.update({k: v for k, v in loc.items() if not quest or k == "z"})
        return out

    # ---- entities ----------------------------------------------------------
    def npc(self, nid):
        if nid in self._npc:
            return self._npc[nid]
        q = self.q.npcs.get(nid)
        v = self.vm.creature_tpl.get(nid)
        if q is None and v is None:
            self._npc[nid] = None
            return None
        g = Questie.get
        rec = {"n": g(q, 1) or v["name"]}
        de = self.vm.creature_de.get(nid)
        if de and de != rec["n"]:
            rec["de"] = de
        lo = g(q, 4)
        hi = g(q, 5)
        if lo is None and v is not None:
            lo, hi = v["level_min"], v["level_max"]
        rec["lo"] = _i(lo)
        rec["hi"] = _i(hi if hi is not None else lo)
        rank = g(q, 6)
        if rank is None and v is not None:
            rank = v["rank"]
        if rank is not None:
            rec["r"] = _i(rank)
        friendly = g(q, 13)
        if friendly in ("A", "H"):
            rec["f"] = friendly
        loc = self._locate(rec, g(q, 7), _i(g(q, 9, 0)), self.vm.creature_maps.get(nid))
        if "z" not in loc and "i" not in loc:
            loc = self._known_place(self.npc_places.get(str(nid), {}))
        for k in ("z", "m", "x", "y", "i"):
            if k in loc:
                rec[k] = loc[k]
        self._npc[nid] = rec
        return rec

    def obj(self, oid):
        if oid in self._obj:
            return self._obj[oid]
        q = self.q.objects.get(oid)
        v = self.vm.object_tpl.get(oid)
        if q is None and v is None:
            self._obj[oid] = None
            return None
        g = Questie.get
        rec = {"n": g(q, 1) or v["name"]}
        de = self.vm.object_de.get(oid)
        if de and de != rec["n"]:
            rec["de"] = de
        loc = self._locate(rec, g(q, 4), _i(g(q, 5, 0)), self.vm.object_maps.get(oid))
        for k in ("z", "m", "x", "y", "i"):
            if k in loc:
                rec[k] = loc[k]
        self._obj[oid] = rec
        return rec

    def quest(self, qid):
        if qid in self._quest:
            return self._quest[qid]
        q = self.q.quests.get(qid)
        v = self.vm.quests.get(qid)
        if q is None and v is None:
            self._quest[qid] = None
            return None
        g = Questie.get
        rec = {"n": g(q, 1) or v["Title"]}
        de = self.vm.quest_de.get(qid)
        if de and de != rec["n"]:
            rec["de"] = de
        if q is not None:
            level, req = g(q, 5, 0), g(q, 4, 0)
            races, classes, zone = _i(g(q, 6, 0)), _i(g(q, 7, 0)), _i(g(q, 17, 0))
        else:
            level, req = v["QuestLevel"], v["MinLevel"]
            races, classes, zone = v["RequiredRaces"], v["RequiredClasses"], v["ZoneOrSort"]
        rec["l"] = _i(level)
        rec["rl"] = _i(req)
        f = faction_from_races(races)
        if f:
            rec["f"] = f
        if classes and (classes & FULL_CLASS_MASK) != FULL_CLASS_MASK:
            rec["cl"] = classes
        start = None
        sb = g(q, 2)
        if sb:
            for idx, kind in ((0, "n"), (1, "o"), (2, "i")):
                lst = sb[idx] if idx < len(sb) else None
                if lst:
                    start = (kind, _i(lst[0]))
                    break
        if start is None:
            start = self.vm.quest_start.get(qid)
        if start:
            rec["s"] = [start[0], start[1]]
        if zone > 0 and zone in self.areas:
            rec["z"] = zone
            self.used_zones.add(zone)
        self._quest[qid] = rec
        return rec


def _rows(tables, name, locale="enUS"):
    return fetch.read_csv(tables.build, name, locale)


def _placed(rec):
    """Chests without any known place are left-overs of the game data."""
    return rec is not None and ("z" in rec or "i" in rec)


def _bossy(rank):
    return rank in (2, 3, 4)


def hand_sources(items, src, hand_items):
    """Use overrides/items.json where the sources fall short. An entry whose item the sources have with a
    source is dropped; an item the sources have without one keeps its game values and gets the hand sources;
    an item missing in the sources is taken from the entry if it is complete (has a name).
    Returns the entries that are still needed."""
    keep = {}
    for iid, rec in sorted(hand_items.items()):
        if iid in items:
            if src.get(iid):
                continue
            src[iid] = [dict(s) for s in rec.get("src") or []]
        elif "n" in rec:
            items[iid] = {k: v for k, v in rec.items() if k != "src"}
            src[iid] = [dict(s) for s in rec.get("src") or []]
        keep[iid] = rec
    return keep


def hand_kept(keep, hand):
    """The quests and npcs of overrides/items.json that the kept item entries still use."""
    quests, npcs = set(), set()
    for rec in keep.values():
        for s in rec.get("src") or []:
            if s.get("t") == "quest":
                quests.add(s.get("id"))
            elif s.get("t") in ("drop", "vendor"):
                npcs.add(s.get("id"))
    for qid in quests:
        start = (hand["quests"].get(qid) or {}).get("s")
        if start and start[0] == "n":
            npcs.add(start[1])
    return {"items": keep,
            "quests": {k: v for k, v in hand["quests"].items() if k in quests},
            "npcs": {k: v for k, v in hand["npcs"].items() if k in npcs}}


def gather(tables, items, questie, vm, vm_items=None, overrides=None, npc_places=None, hand=None,
           extra_items=None, trainers=None, teachers=None, extra_skills=(), raid_loot=None):
    """`extra_items` are further item ids (recipe items) that get sources, too; `trainers` (spell -> npc ids)
    is narrowed to the teachers to show and written to `teachers` (spell -> npc ids); `extra_skills` are skill
    lines to put into the skills table. The sources of `items` do not depend on these. `raid_loot` is the result of
    raidloot.load: (item id -> npc ids, npc records); these records win over the ones of the other sources.
    Return (src per item id, npcs, objects, quests, zones, instances, factions, skills, kept hand entries)."""
    g = Gatherer(tables, questie, vm, npc_places)
    raid_drops, raid_npcs = raid_loot or ({}, {})
    for nid, rec in raid_npcs.items():
        g._npc[nid] = rec
    hand = hand or {"items": {}, "quests": {}, "npcs": {}}
    vm_items = vm_items or {}
    overrides = overrides or {}
    wanted = set(items) | set(extra_items or ())
    src = {i: [] for i in wanted}

    # ---- quests
    quest_items = collections.defaultdict(set)
    for qid, r in vm.quests.items():
        for col in ("RewItemId1", "RewItemId2", "RewItemId3", "RewItemId4", "RewChoiceItemId1", "RewChoiceItemId2",
                    "RewChoiceItemId3", "RewChoiceItemId4", "RewChoiceItemId5", "RewChoiceItemId6"):
            it = r[col]
            if it in wanted:
                quest_items[it].add(qid)
    for iid in wanted:
        rewards = Questie.get(questie.items.get(iid), 6)
        for qid in rewards or []:
            quest_items[iid].add(_i(qid))
    quests_used = {}
    for iid, qids in quest_items.items():
        valid = [qid for qid in sorted(qids) if g.quest(qid) is not None]
        for qid in valid[:MAX_QUESTS]:
            src[iid].append({"t": "quest", "id": qid})
            quests_used[qid] = True

    # ---- creature drops
    by_loot = collections.defaultdict(list)
    for cid, r in vm.creature_tpl.items():
        if r["loot_id"]:
            by_loot[r["loot_id"]].append(cid)
    drops = collections.defaultdict(dict)  # item -> creature -> p
    for loot_id, creatures in by_loot.items():
        chances = vm.loot_chances("creature_loot_template", loot_id)
        for item, p in chances.items():
            if item in wanted and p > 0:
                for cid in creatures:
                    drops[item][cid] = p
    for iid in wanted:
        for cid in Questie.get(questie.items.get(iid), 2) or []:
            cid = _i(cid)
            if cid not in drops[iid] and (cid in questie.npcs or cid in vm.creature_tpl):
                drops[iid][cid] = None
        for cid in raid_drops.get(iid, ()):
            drops[iid].setdefault(cid, None)
    for iid, per in drops.items():
        entries = []
        for cid, p in per.items():
            rec = g.npc(cid)
            if rec is None:
                continue
            entries.append((cid, p, rec))
        non_boss = [e for e in entries if not _bossy(e[2].get("r", 0))]
        boss = [e for e in entries if _bossy(e[2].get("r", 0))]
        key = lambda e: (-(e[1] if e[1] is not None else -1), e[0])
        chosen = []
        if len(non_boss) > WORLD_THRESHOLD:
            chosen = [e for e in sorted(boss, key=key) if (e[1] or 0) >= 1.0 or e[0] in raid_npcs]
            lo, hi = level_span([e[2] for e in non_boss])
            src[iid].append({"t": "world", "lo": lo, "hi": hi})
        else:
            chosen = sorted(entries, key=lambda e: (key(e)))
        for cid, p, rec in chosen[:MAX_DROPS]:
            s = {"t": "drop", "id": cid}
            if p is not None:
                s["p"] = round(p, 2)
            s["_boss"] = _bossy(rec.get("r", 0))
            src[iid].append(s)

    # ---- object drops
    by_obj_loot = collections.defaultdict(list)
    for oid, r in vm.object_tpl.items():
        if r["type"] == 3 and r["data1"]:
            by_obj_loot[r["data1"]].append(oid)
    odrops = collections.defaultdict(dict)
    for loot_id, objs in by_obj_loot.items():
        for item, p in vm.loot_chances("gameobject_loot_template", loot_id).items():
            if item in wanted and p > 0:
                for oid in objs:
                    odrops[item][oid] = p
    for iid in wanted:
        for oid in Questie.get(questie.items.get(iid), 3) or []:
            oid = _i(oid)
            if oid not in odrops[iid] and (oid in questie.objects or oid in vm.object_tpl):
                odrops[iid][oid] = None
    for iid, per in odrops.items():
        # keep objects that really give the item (>= 0.05 %) or that Questie lists without a chance
        entries = [(oid, p) for oid, p in per.items() if _placed(g.obj(oid)) and (p is None or p >= MIN_OBJECT_CHANCE)]
        entries.sort(key=lambda e: (-(e[1] if e[1] is not None else -1), e[0]))
        for oid, p in entries[:MAX_DROPS]:
            s = {"t": "obj", "id": oid}
            if p is not None:
                s["p"] = round(p, 2)
            src[iid].append(s)

    # ---- containers
    cont = collections.defaultdict(dict)
    for container in vm.loot["item_loot_template"]:
        for item, p in vm.loot_chances("item_loot_template", container).items():
            if item in wanted and p > 0:
                cont[item][container] = p
    for iid in wanted:
        for container in Questie.get(questie.items.get(iid), 4) or []:
            container = _i(container)
            cont[iid].setdefault(container, None)
    for iid, per in cont.items():
        entries = sorted(per.items(), key=lambda e: (-(e[1] if e[1] is not None else -1), e[0]))
        n = 0
        for container, p in entries:
            name, de = _item_name(tables, questie, container)
            if not name:
                continue
            s = {"t": "cont", "id": container, "n": name}
            if de and de != name:
                s["de"] = de
            src[iid].append(s)
            n += 1
            if n >= MAX_DROPS:
                break

    # ---- vendors
    sellers = collections.defaultdict(set)
    for nid, its in vm.vendor.items():
        for it in its:
            if it in wanted:
                sellers[it].add(nid)
    for nid, r in vm.creature_tpl.items():
        if r["vendor_id"]:
            for it in vm.vendor_tpl.get(r["vendor_id"], ()):
                if it in wanted:
                    sellers[it].add(nid)
    for iid in wanted:
        for nid in Questie.get(questie.items.get(iid), 14) or []:
            sellers[iid].add(_i(nid))
    for iid, nids in sellers.items():
        groups = collections.defaultdict(list)
        for nid in nids:
            rec = g.npc(nid)
            if rec is None or "[UNUSED]" in rec["n"] or rec["n"] == "Bow Guy":
                continue
            located = 1 if ("x" in rec or "i" in rec) else 0
            groups[rec.get("f", "")].append((-located, nid))
        for f in sorted(groups):
            for _, nid in sorted(groups[f])[:MAX_VENDORS]:
                src[iid].append({"t": "vendor", "id": nid})

    # ---- crafting
    create = collections.defaultdict(list)  # item -> [spell]
    for spell, effects in tables.spell_effects.items():
        for e in effects:
            if _i(e["Effect"]) == 24 and _i(e["EffectItemType"]) in wanted:
                create[_i(e["EffectItemType"])].append(spell)
    spell_skill = collections.defaultdict(list)
    for r in _rows(tables, "SkillLineAbility"):
        spell_skill[_i(r["Spell"])].append((_i(r["SkillLine"]), _i(r["MinSkillLineRank"])))
    for iid, spells in create.items():
        found = set()
        for spell in sorted(set(spells)):
            for sk, lv in spell_skill.get(spell, []):
                row = g.skill_names.get(sk)
                if row and _i(row["CategoryID"]) in (9, 11) and "Test" not in row["DisplayName_lang"]:
                    found.add((sk, lv, spell))
        for sk, lv, spell in sorted(found)[:MAX_CRAFT]:
            s = {"t": "craft", "sk": sk, "sp": spell}
            level = vm.learn_level.get(spell) or (lv if lv > 1 else None)  # the game table says 1 for most recipes
            if level:
                s["lv"] = level
            src[iid].append(s)
            g.used_skills.add(sk)

    # ---- requirements
    for iid in wanted:
        sp = tables.sparse.get(iid)
        if sp is not None:
            rank, fac, rep = _i(sp["RequiredPVPRank"]), _i(sp["MinFactionID"]), _i(sp["MinReputation"])
        else:
            rank = fac = rep = 0
        v = vm_items.get(iid) if (items.get(iid) or {}).get("e") else None
        if v is not None:
            rank, fac, rep = v["required_honor_rank"], v["required_reputation_faction"], v["required_reputation_rank"]
        if fac and rep and fac in g.factions:
            src[iid].append({"t": "rep", "f": fac, "lv": rep})
            g.used_factions.add(fac)
        if rank:
            src[iid].append({"t": "pvp", "rank": rank})

    # ---- trainers (npc ids are put into the npc table below)
    for spell, nids in sorted((trainers or {}).items()):
        picked = pick_teachers(nids, g.npc)
        if picked and teachers is not None:
            teachers[spell] = picked

    # ---- hand maintained additions
    for key, extra in overrides.items():
        iid = int(key)
        if iid in wanted:
            for s in extra:
                if s not in src[iid]:
                    src[iid].append(dict(s))
                    if s.get("t") == "craft":
                        g.used_skills.add(s["sk"])
                    elif s.get("t") == "rep":
                        g.used_factions.add(s["f"])

    # ---- overrides/items.json, only where the sources have nothing
    keep = hand_sources(items, src, hand["items"])

    def npc_rec(nid):
        return g.npc(nid) or g.hand_entity(hand["npcs"].get(nid))

    for iid in keep:
        for s in src.get(iid, []):
            if s.get("t") == "drop":
                s["_boss"] = _bossy((npc_rec(s["id"]) or {}).get("r", 0))

    # ---- order
    def sort_key(s):
        t = s["t"]
        if t == "drop":
            t = "boss" if s.pop("_boss", False) else "drop"
        return RANK[t]

    for iid, lst in src.items():
        decorated = [(sort_key(s), -(s.get("p") or 0), i, s) for i, s in enumerate(lst)]
        decorated.sort(key=lambda d: (d[0], d[1], d[2]))
        src[iid] = [d[3] for d in decorated]
        for s in src[iid]:
            s.pop("_boss", None)

    # ---- entity tables, only referenced ones
    npcs, objs, quests = {}, {}, {}
    pending_q = set()
    for lst in src.values():
        for s in lst:
            if s["t"] in ("drop", "vendor"):
                rec = npc_rec(s["id"])
                if rec:
                    npcs[s["id"]] = rec
            elif s["t"] == "obj":
                rec = g.obj(s["id"])
                if rec:
                    objs[s["id"]] = rec
            elif s["t"] == "quest":
                pending_q.add(s["id"])
    for lst in (teachers or {}).values():
        for nid in lst:
            npcs[nid] = npc_rec(nid)
    for qid in sorted(pending_q):
        rec = g.quest(qid) or g.hand_entity(hand["quests"].get(qid), quest=True)
        if rec is None:
            continue
        quests[qid] = rec
        st = rec.get("s")
        if st and st[0] == "n" and st[1] not in npcs:
            r = npc_rec(st[1])
            if r:
                npcs[st[1]] = r
        elif st and st[0] == "o" and st[1] not in objs:
            r = g.obj(st[1])
            if r:
                objs[st[1]] = r
    g.used_instances.update(rec["i"] for nid, rec in raid_npcs.items() if nid in npcs)
    zones = {}
    for z in sorted(g.used_zones):
        row = g.areas[z]
        entry = {"n": row["AreaName_lang"], "de": g.areas_de.get(z) or row["AreaName_lang"]}
        m = g.ui_map(z)
        if m:
            entry["m"] = m
        zones[z] = entry
    instances = {}
    for mid in sorted(g.used_instances):
        row = g.maps[mid]
        entry = {"n": row["MapName_lang"], "de": g.maps_de.get(mid) or row["MapName_lang"]}
        if _i(row["InstanceType"]) == 2:
            entry["raid"] = 1
        instances[mid] = entry
    factions = {f: {"n": g.factions[f]["Name_lang"], "de": g.factions_de.get(f) or g.factions[f]["Name_lang"]}
                for f in sorted(g.used_factions)}
    g.used_skills.update(s for s in extra_skills if s in g.skill_names)
    skills = {s: {"n": g.skill_names[s]["DisplayName_lang"], "de": g.skill_de.get(s) or g.skill_names[s]["DisplayName_lang"]}
              for s in sorted(g.used_skills)}
    return src, npcs, objs, quests, zones, instances, factions, skills, hand_kept(keep, hand)


def _item_name(tables, questie, iid):
    sp = tables.sparse.get(iid)
    if sp is not None and sp["Display_lang"]:
        de = (tables.sparse_de.get(iid) or {}).get("Display_lang")
        return sp["Display_lang"], de
    name = Questie.get(questie.items.get(iid), 1)
    return name, None
