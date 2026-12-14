"""Entry point: python -m pipeline.build [--build X] [--offline]"""
import argparse
import hashlib
import json
import os
import sys

from . import fetch, items as itemlib, sources

SCHEMA = 1
ROOT = fetch.ROOT

KEY_ORDER = {
    "npcs": ("n", "de", "lo", "hi", "r", "z", "m", "x", "y", "i", "f"),
    "objects": ("n", "de", "z", "m", "x", "y", "i"),
    "quests": ("n", "de", "l", "rl", "f", "cl", "s", "z"),
    "items": ("n", "de", "ic", "q", "il", "rl", "s", "c", "k", "cl", "ra", "b", "u", "set", "ar", "d", "st", "fx", "e", "src"),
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


def load_hand_items():
    """overrides/items.json: items the sources do not have yet, with the quests and npcs their sources need."""
    data = load_overrides("items")
    for name in HAND_SECTIONS:
        if not isinstance(data.get(name, {}), dict):
            raise SystemExit("overrides/items.json: %s has the wrong form" % name)
    return {name: {int(k): v for k, v in (data.get(name) or {}).items()} for name in HAND_SECTIONS}


def merge_hand_items(items, quests, npcs, hand):
    """Use the hand entries where the sources fall short. An item entry is dropped as soon as the sources
    have the item with a source; until then the game values win and the hand entry only adds its sources.
    Returns the hand entries that are still needed."""
    keep = {}
    for iid, rec in hand["items"].items():
        if iid in items:
            if items[iid].get("src"):
                continue
            if rec.get("src"):
                items[iid]["src"] = rec["src"]
        else:
            items[iid] = dict(rec)
        keep[iid] = rec
    used = {"quests": set(), "npcs": set()}
    for rec in keep.values():
        for s in rec.get("src") or []:
            if s.get("t") == "quest":
                used["quests"].add(s.get("id"))
            elif s.get("t") in ("drop", "vendor"):
                used["npcs"].add(s.get("id"))
    for qid in used["quests"]:
        start = (hand["quests"].get(qid) or {}).get("s")
        if start and start[0] == "n":
            used["npcs"].add(start[1])
    out = {"items": keep}
    for name, table in (("quests", quests), ("npcs", npcs)):
        out[name] = {k: v for k, v in hand[name].items() if k in used[name]}
        for k, v in out[name].items():
            table.setdefault(k, v)
    return out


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
    fetch.fetch_hotfixes(build_id, offline=offline)
    q_dir, q_sha = fetch.fetch_questie(offline=offline)
    vm_path, vm_tag = fetch.fetch_vmangos(offline=offline)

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
        questie = sources.Questie(q_dir)
        vm = sources.VM(conn)
        src, npcs, objs, quests, zones, instances, factions, skills = sources.gather(
            tables, items, questie, vm, vm_rows, load_overrides("sources"), load_overrides("npcs"))
    finally:
        conn.close()

    for iid, lst in src.items():
        if lst:
            items[iid]["src"] = lst
    hand = merge_hand_items(items, quests, npcs, load_hand_items())
    write_hand_items(hand)
    print("hotfixed items:", len(tables.hotfixed), "hand items:", len(hand["items"]))
    # Changes only when the hotfix rows in use change, so an unchanged day creates no commit.
    hotfix_version = hashlib.sha256(dumps([[i, tables.sparse[i]] for i in tables.hotfixed]).encode("utf-8")).hexdigest()[:16]
    sets = itemlib.build_sets(tables, items)
    out_items = {i: ordered(rec, KEY_ORDER["items"]) for i, rec in items.items()}
    for rec in out_items.values():
        if "src" in rec:
            rec["src"] = [ordered(s, SRC_ORDER) for s in rec["src"]]
    sections = [
        ("npcs", {k: ordered(v, KEY_ORDER["npcs"]) for k, v in npcs.items()}),
        ("objects", {k: ordered(v, KEY_ORDER["objects"]) for k, v in objs.items()}),
        ("quests", {k: ordered(v, KEY_ORDER["quests"]) for k, v in quests.items()}),
        ("zones", zones), ("instances", instances), ("factions", factions), ("skills", skills),
        ("sets", {k: ordered(v, ("n", "de", "items")) for k, v in sets.items()}),
        ("items", out_items),
    ]
    text = render(build_id, load_classes(), sections)
    data = text.encode("utf-8")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "gear.json"), "wb") as fh:
        fh.write(data)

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
    build(args.build, args.offline)
    return 0


if __name__ == "__main__":
    sys.exit(main())
