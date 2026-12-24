"""Entry point: python -m pipeline.build [--build X] [--offline]"""
import argparse
import hashlib
import json
import os
import sys

from . import auction, fetch, items as itemlib, prices as pricelib, raidloot, recipes as recipelib, sources

SCHEMA = 1
ROOT = fetch.ROOT

KEY_ORDER = {
    "npcs": ("n", "de", "lo", "hi", "r", "z", "m", "x", "y", "i", "f"),
    "objects": ("n", "de", "z", "m", "x", "y", "i"),
    "quests": ("n", "de", "l", "rl", "f", "cl", "s", "z"),
    "recipes": ("n", "de", "sk", "it", "lv", "au", "ri", "tr", "ic", "q", "y", "g", "rg", "nu", "sl", "c", "k", "s", "rl"),
    "materials": ("n", "de", "q", "ic", "vp"),
    "ritems": ("n", "de", "q", "ic", "sk", "rk", "sp", "vp", "src"),
    "items": ("n", "de", "ic", "q", "il", "rl", "s", "c", "k", "cl", "ra", "b", "u", "set", "ar", "d", "st", "fx", "pd", "e", "src"),
}
SRC_ORDER = ("t", "id", "p", "n", "de", "sk", "lv", "sp", "lo", "hi", "rank", "f")


def ordered(rec, keys):
    out = {k: rec[k] for k in keys if k in rec}
    for k in rec:
        if k not in out:
            out[k] = rec[k]
    return out


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def load_classes():
    """The classes with their usable gear and the stat weights of their builds (weights/classes.json)."""
    with open(os.path.join(ROOT, "weights", "classes.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def render(game, classes, sections):
    """One record per line, sorted by id, no timestamps."""
    lines = ['{"schema":%d,"game":%s,' % (SCHEMA, dumps(game))]
    parts = ['"classes":{\n' + ",\n".join('"%s":%s' % (k, dumps(classes[k])) for k in sorted(classes)) + "\n}"]
    for name, table in sections:
        body = ",\n".join('"%s":%s' % (k, dumps(table[k])) for k in sorted(table, key=int))
        parts.append('"%s":{%s}' % (name, "\n" + body + "\n" if body else ""))
    lines.append(",\n".join(parts))
    lines.append("}\n")
    return "\n".join(lines)


def load_previous(out_dir):
    """The gear.json of the last build in `out_dir` (a source for German names), or {} if there is none."""
    path = os.path.join(out_dir, "gear.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def carry_german(new, old):
    """wago has no German hotfix rows for some game builds, so a name changed or added by hotfix would lose its
    German text. Take it from the previous build (`old`) where the English name is still the same.
    Both map id -> record (string or int ids). Returns the number of names taken over."""
    taken = 0
    for key, rec in new.items():
        if "de" in rec:
            continue
        prev = old.get(str(key))
        if prev and prev.get("de") and prev.get("n") == rec.get("n"):
            rec["de"] = prev["de"]
            taken += 1
    return taken


def load_overrides(name, kind=dict):
    """A hand maintained file from overrides/: sources.json, npcs.json (places), exclude.json (items nobody can get)."""
    path = os.path.join(ROOT, "overrides", name + ".json")
    if not os.path.exists(path):
        return kind()
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, kind):
        raise SystemExit("overrides/%s.json has the wrong form" % name)
    return data


HAND_SECTIONS = ("items", "quests", "npcs")
INCOMPLETE = 75  # exit code: hotfixes not read completely yet, nothing built


def load_hand_items():
    """overrides/items.json: items the sources do not have yet, with the quests and npcs their sources need."""
    data = load_overrides("items")
    for name in HAND_SECTIONS:
        if not isinstance(data.get(name, {}), dict):
            raise SystemExit("overrides/items.json: %s has the wrong form" % name)
    return {name: {int(k): v for k, v in (data.get(name) or {}).items()} for name in HAND_SECTIONS}


def write_hand_items(hand):
    path = os.path.join(ROOT, "overrides", "items.json")
    lines = []
    for name in HAND_SECTIONS:
        body = ",\n".join('  "%d": %s' % (k, json.dumps(hand[name][k], ensure_ascii=False))
                          for k in sorted(hand[name]))
        lines.append(' "%s": {%s}' % (name, "\n" + body + "\n " if body else ""))
    text = "{\n" + ",\n".join(lines) + "\n}\n"
    old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
    if text != old:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


def build(build_id=None, offline=False, out_dir=None):
    out_dir = out_dir or os.path.join(ROOT, "data")
    if build_id is None:
        if offline:
            cached = fetch.cached_builds()
            if not cached:
                raise SystemExit("offline and no cached wago build")
            build_id = cached[-1]
        else:
            build_id = fetch.latest_wago_build()
    print("wago build", build_id)
    fetch.fetch_wago(build_id, offline=offline)
    budget = os.environ.get("HOTFIX_TIME_BUDGET")
    fetch.fetch_hotfixes(build_id, offline=offline, budget=float(budget) if budget else None)
    previous = load_previous(out_dir)
    q_dir, q_sha = fetch.fetch_questie(offline=offline)
    vm_path, vm_tag = fetch.fetch_vmangos(offline=offline)
    att_texts, att_version = fetch.fetch_att(raidloot.FILES, offline=offline)
    raid_loot = raidloot.load(att_texts, fetch.read_csv(build_id, "DungeonEncounter"),
                              fetch.read_csv(build_id, "DungeonEncounter", "deDE"))

    tables = itemlib.Tables(build_id)
    conn = fetch.open_sqlite_readonly(vm_path)
    try:
        items, issues = itemlib.build_items(tables)
        vm_rows, vm_de = itemlib.load_vm_items(conn)
        estimated = itemlib.estimated_items(tables, vm_rows)
        for iid in estimated:
            items[iid] = itemlib.compute_item_vm(tables, vm_rows[iid], vm_de.get(iid))
        for iid in load_overrides("exclude", list):
            items.pop(iid, None)
        estimated = [iid for iid in estimated if iid in items]
        for iid, rec in items.items():
            icon = itemlib.icon_of(tables, iid)
            if icon:
                rec["ic"] = icon
        print("items:", len(items), "of which estimated:", len(estimated))
        raidloot.add_tier_pieces(raid_loot[0], items, tables.sparse, itemlib.build_sets(tables, items))
        questie = sources.Questie(q_dir)
        vm = sources.VM(conn)
        abilities = recipelib.profession_abilities(fetch.read_csv(build_id, "SkillLineAbility"))
        teaches = recipelib.teaches_map(tables.spell_effects)
        spells = recipelib.crafting_spells(tables, abilities, tables.spell_name, tables.spell_name_de, vm.learn_level)
        ritems = recipelib.recipe_items(tables, abilities, teaches, vm_rows)
        ritems = {i: r for i, r in ritems.items() if r["sp"] in spells and i not in items}
        teachers = {}
        src, npcs, objs, quests, zones, instances, factions, skills, hand = sources.gather(
            tables, items, questie, vm, vm_rows, load_overrides("sources"), load_overrides("npcs"), load_hand_items(),
            extra_items=ritems, trainers={s: vm.trainers[s] for s in spells if s in vm.trainers}, teachers=teachers,
            extra_skills=recipelib.PROFESSIONS, raid_loot=raid_loot)
    finally:
        conn.close()

    for iid, lst in src.items():
        if lst and iid in items:
            items[iid]["src"] = lst
    ritem_tables = {}
    for iid in ritems:
        sp, de = tables.sparse[iid], (tables.sparse_de.get(iid) or {}).get("Display_lang")
        rec = {"n": sp["Display_lang"].strip(), "q": itemlib._i(sp["OverallQualityID"])}
        if de and de.strip() != rec["n"]:
            rec["de"] = de.strip()
        icon = itemlib.icon_of(tables, iid)
        if icon:
            rec["ic"] = icon
        ritem_tables[iid] = rec
    recipes, out_ritems = recipelib.assemble(spells, ritems, src, teachers, ritem_tables)
    recipelib.add_vendor_prices(out_ritems, lambda item: pricelib.VendorPrices.buy(tables.sparse.get(item)))

    def vendor_price(item):
        sold = item in vm.vendor_unlimited or (item not in vm.vendor_items and sources.Questie.get(questie.items.get(item), 14))
        return pricelib.VendorPrices.buy(tables.sparse.get(item)) if sold else 0

    materials = recipelib.add_materials(recipes, tables, recipelib.reagents(fetch.read_csv(build_id, "SpellReagents")),
                                        recipelib.enchant_slots(fetch.read_csv(build_id, "SpellEquippedItems")), vendor_price)
    for sk, icon in recipelib.skill_icons(fetch.read_csv(build_id, "SkillLine"), tables.spell_icon).items():
        if sk in skills:
            skills[sk]["ic"] = icon
    write_hand_items(hand)
    print("hotfixed items:", len(tables.hotfixed), "hand items:", len(hand["items"]))
    # Changes only when the hotfix rows in use change, so an unchanged day creates no commit.
    hotfix_version = hashlib.sha256(dumps([[i, tables.sparse[i]] for i in tables.hotfixed]).encode("utf-8")).hexdigest()[:16]
    taken = (carry_german(items, previous.get("items") or {}) + carry_german(recipes, previous.get("recipes") or {})
             + carry_german(out_ritems, previous.get("ritems") or {}))
    finished = auction.german_names(out_ritems, items)
    for iid, rec in materials.items():
        if "de" not in rec and finished.get(iid, ("",))[0] == rec.get("n"):
            rec["de"] = finished[iid][1]
    taken += carry_german(materials, previous.get("materials") or {})
    print("German names taken over from the previous build:", taken)
    sets = itemlib.build_sets(tables, items)
    out_items = {i: ordered(rec, KEY_ORDER["items"]) for i, rec in items.items()}
    for rec in list(out_items.values()) + list(out_ritems.values()):
        if "src" in rec:
            rec["src"] = [ordered(s, SRC_ORDER) for s in rec["src"]]
    sections = [
        ("npcs", {k: ordered(v, KEY_ORDER["npcs"]) for k, v in npcs.items()}),
        ("objects", {k: ordered(v, KEY_ORDER["objects"]) for k, v in objs.items()}),
        ("quests", {k: ordered(v, KEY_ORDER["quests"]) for k, v in quests.items()}),
        ("zones", zones), ("instances", instances), ("factions", factions), ("skills", skills),
        ("sets", {k: ordered(v, ("n", "de", "items")) for k, v in sets.items()}),
        ("items", out_items),
        ("recipes", {k: ordered(v, KEY_ORDER["recipes"]) for k, v in recipes.items()}),
        ("ritems", {k: ordered(v, KEY_ORDER["ritems"]) for k, v in out_ritems.items()}),
        ("materials", {k: ordered(v, KEY_ORDER["materials"]) for k, v in materials.items()}),
    ]
    text = render(build_id, load_classes(), sections)
    data = text.encode("utf-8")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "gear.json"), "wb") as fh:
        fh.write(data)

    amanifest, acount = auction.write(tables, build_id, out_dir, auction.german_names(out_ritems, items),
                                      pricelib.VendorPrices.load(build_id))
    print("auction.json items:", acount, "bytes:", amanifest["bytes"])

    q25 = [i for i, r in items.items() if 2 <= r["q"] <= 5]
    counts = {
        "items": len(items),
        "estimated": len(estimated),
        "withSource": sum(1 for r in items.values() if r.get("src")),
        "withoutSource": sum(1 for r in items.values() if not r.get("src")),
        "q2to5": len(q25),
        "q2to5WithSource": sum(1 for i in q25 if items[i].get("src")),
        "q2to5WithoutSource": sum(1 for i in q25 if not items[i].get("src")),
        "npcs": len(npcs), "objects": len(objs), "quests": len(quests), "sets": len(sets),
        "hotfixed": len(tables.hotfixed), "byHand": len(hand["items"]),
        "recipes": len(recipes), "ritems": len(out_ritems), "materials": len(materials),
        "recipesWithIcon": sum(1 for r in recipes.values() if "ic" in r),
        "recipesWithQuality": sum(1 for r in recipes.values() if "q" in r),
        "recipesWithMaterials": sum(1 for r in recipes.values() if "rg" in r),
        "recipesWithYellowGrey": sum(1 for r in recipes.values() if "y" in r and "g" in r),
        "withGerman": sum(1 for r in items.values() if r.get("de")),
        "raidLoot": sum(1 for r in items.values() if any(s["t"] == "drop" and s["id"] in raid_loot[1] for s in r.get("src", ()))),
        "itemsWithProcDps": sum(1 for r in items.values() if "pd" in r),
    }
    sha = hashlib.sha256(data).hexdigest()
    manifest = {
        "schema": SCHEMA,
        "revision": sha[:16],
        "sha256": sha,
        "bytes": len(data),
        "game": build_id,
        "counts": counts,
        "sources": [
            {"name": "wago.tools (game tables, product wowf)", "url": "https://wago.tools/db2",
             "license": "game data, see README", "version": build_id},
            {"name": "wago.tools (hotfixes, product wowf)", "url": "https://wago.tools/hotfixes",
             "license": "game data, see README", "version": hotfix_version},
            {"name": "Questie/QuestieDB (data/Forever)", "url": "https://github.com/Questie/QuestieDB",
             "license": "GPL-3.0", "version": q_sha},
            {"name": "vmangos/core (db_latest, db-sqlite)", "url": "https://github.com/vmangos/core/releases/tag/db_latest",
             "license": "GPL-2.0-or-later", "version": vm_tag},
            {"name": "AllTheThings (dungeons & raids of Forever)", "url": "https://github.com/ATTWoWAddon/AllTheThings",
             "license": "MIT", "version": att_version},
        ],
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(counts))
    print("gear.json bytes:", len(data))
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build data/gear.json and data/manifest.json")
    ap.add_argument("--build", help="wago build version, e.g. 1.60.1.71346 (default: latest)")
    ap.add_argument("--offline", action="store_true", help="use cached sources only")
    args = ap.parse_args(argv)
    try:
        build(args.build, args.offline)
    except fetch.HotfixesIncomplete as exc:
        # Not an error: the hotfixes of a new game build take more than one run to read.
        print(exc)
        return INCOMPLETE
    return 0


if __name__ == "__main__":
    sys.exit(main())
