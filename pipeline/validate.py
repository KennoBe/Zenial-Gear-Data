"""Check data/ against the output contract. Exit code 1 on errors.

Usage: python -m pipeline.validate [--no-git]
"""
import hashlib
import json
import os
import re
import subprocess
import sys

from . import fetch

DATA = os.path.join(fetch.ROOT, "data")
SCHEMA = 1
MAX_DROP_PERCENT = 5.0

ST_KEYS = {
    "str", "agi", "sta", "int", "spi", "ap", "rap", "fap", "sp", "heal",
    "sp_fire", "sp_frost", "sp_nature", "sp_shadow", "sp_arcane", "sp_holy",
    "hit", "crit", "shit", "scrit", "haste", "exp", "mp5", "hp5", "def", "dodge", "parry", "block", "bv",
    "r_fire", "r_frost", "r_nature", "r_shadow", "r_arcane", "hp", "mana", "barmor", "wskill",
}
SRC_KEYS = {
    "quest": {"t", "id"}, "drop": {"t", "id", "p"}, "obj": {"t", "id", "p"}, "cont": {"t", "id", "n", "de"},
    "vendor": {"t", "id"}, "craft": {"t", "sk", "lv", "sp"}, "world": {"t", "lo", "hi"},
    "pvp": {"t", "rank"}, "rep": {"t", "f", "lv"},
}
SECTIONS = ("npcs", "objects", "quests", "zones", "instances", "factions", "skills", "sets", "items", "recipes", "ritems", "materials")
RECIPE_KEYS = {"n", "de", "sk", "it", "lv", "au", "ri", "tr", "ic", "q", "y", "g", "rg", "nu", "sl", "c", "k", "s", "rl"}
MATERIAL_KEYS = {"n", "de", "q", "ic", "vp"}
RITEM_KEYS = {"n", "de", "q", "ic", "sk", "rk", "sp", "vp", "src"}
MAX_TEACHERS_PER_SIDE = 4
ITEM_KEYS = {"n", "de", "ic", "q", "il", "rl", "s", "c", "k", "cl", "ra", "b", "u", "set", "ar", "d", "st", "fx", "pd", "e", "src"}


CLASSES = ("DRUID", "HUNTER", "MAGE", "PALADIN", "PRIEST", "ROGUE", "SHAMAN", "WARLOCK", "WARRIOR")
HANDS = {"2h", "dual", "shield", "off"}
# weights: the stats plus weapon damage per second (main hand, off hand, ranged) and armor
WEIGHT_KEYS = (ST_KEYS - {"mana"}) | {"dps", "odps", "rdps", "ar", "mana"}


class Report:
    def __init__(self):
        self.errors = []
        self.notes = []  # findings that do not fail the check

    def err(self, msg):
        if len(self.errors) < 60:
            self.errors.append(msg)
        elif len(self.errors) == 60:
            self.errors.append("... more errors suppressed")


def _check_layout(raw, rep):
    if b"\r" in raw:
        rep.err("gear.json contains CR characters (must be LF only)")
    if not raw.endswith(b"}\n"):
        rep.err("gear.json must end with a closing brace and a newline")
    text = raw.decode("utf-8")
    lines = text.split("\n")
    # every record line is `"<id>":{...}` and parses on its own
    section = None
    for n, line in enumerate(lines, 1):
        if not line:
            continue
        for name in SECTIONS:
            if line.startswith('"%s":{' % name):
                section = name
        if section and line[:1] == '"' and line.split(":", 1)[0].strip('"').isdigit():
            body = line.rstrip(",")
            try:
                json.loads("{" + body + "}")
            except ValueError:
                rep.err("line %d is not a single valid record" % n)
                break
    return text


def _check_src_refs(d, rep, label, iid, it):
    npcs, objs, quests = d["npcs"], d["objects"], d["quests"]
    for s in it.get("src", []):
        t = s["t"]
        if t == "drop" and str(s["id"]) not in npcs:
            rep.err("%s %s: drop npc %s missing" % (label, iid, s["id"]))
        elif t == "vendor" and str(s["id"]) not in npcs:
            rep.err("%s %s: vendor npc %s missing" % (label, iid, s["id"]))
        elif t == "obj" and str(s["id"]) not in objs:
            rep.err("%s %s: object %s missing" % (label, iid, s["id"]))
        elif t == "quest" and str(s["id"]) not in quests:
            rep.err("%s %s: quest %s missing" % (label, iid, s["id"]))
        elif t == "craft" and str(s["sk"]) not in d["skills"]:
            rep.err("%s %s: skill %s missing" % (label, iid, s["sk"]))
        elif t == "rep" and str(s["f"]) not in d["factions"]:
            rep.err("%s %s: faction %s missing" % (label, iid, s["f"]))


def _is_id_list(v):
    return isinstance(v, list) and v and all(isinstance(i, int) and not isinstance(i, bool) and i > 0 for i in v)


def _check_recipes(d, rep):
    """recipes (crafting spell -> {sk, it, lv, ri, tr}) and ritems (recipe items), see README."""
    npcs, ritems = d["npcs"], d["ritems"]
    taught = {}
    for sk, r in d["skills"].items():
        if "ic" in r and (not isinstance(r["ic"], int) or isinstance(r["ic"], bool) or r["ic"] <= 0):
            rep.err("skill %s: bad ic" % sk)
    for sid, r in d["recipes"].items():
        where = "recipe %s" % sid
        if set(r) - RECIPE_KEYS:
            rep.err("%s: unknown keys %s" % (where, sorted(set(r) - RECIPE_KEYS)))
        if not isinstance(r.get("sk"), int) or str(r.get("sk")) not in d["skills"]:
            rep.err("%s: skill %r missing" % (where, r.get("sk")))
        for k in ("it", "lv", "ic", "y", "g", "nu", "sl", "s", "rl"):
            if k in r and (not isinstance(r[k], int) or isinstance(r[k], bool) or r[k] <= 0):
                rep.err("%s: bad %s" % (where, k))
        if "q" in r and (not isinstance(r["q"], int) or isinstance(r["q"], bool) or not 0 <= r["q"] <= 7):
            rep.err("%s: bad q" % where)
        # y <= g is a hard rule. lv (vmangos trainer / recipe item level first) may lie above y: only noted.
        if isinstance(r.get("y"), int) and isinstance(r.get("g"), int) and r["y"] > r["g"]:
            rep.err("%s: y above g" % where)
        if isinstance(r.get("lv"), int) and isinstance(r.get("y"), int) and r["lv"] > r["y"]:
            rep.notes.append(where)
        for k in ("n", "de"):
            if k in r and (not isinstance(r[k], str) or not r[k]):
                rep.err("%s: bad %s" % (where, k))
        if "n" not in r and "de" in r:
            rep.err("%s: de without n" % where)
        if "au" in r and (r["au"] != 1 or isinstance(r["au"], bool)):
            rep.err("%s: au must be 1" % where)
        for k in ("ri", "tr"):
            if k in r and not _is_id_list(r[k]):
                rep.err("%s: bad %s" % (where, k))
        for iid in r.get("ri", []) if _is_id_list(r.get("ri")) else []:
            if str(iid) not in ritems:
                rep.err("%s: recipe item %s missing" % (where, iid))
            elif taught.setdefault(iid, sid) != sid:
                rep.err("%s: recipe item %s teaches another recipe" % (where, iid))
        if ("it" in r) != ("c" in r) or any(k in r and (type(r[k]) is not int or r[k] < 0) for k in ("c", "k")):
            rep.err("%s: bad kind of item" % where)
        if "rg" in r:
            pairs = r["rg"] if isinstance(r["rg"], list) else [None]
            if not pairs or not all(isinstance(p, list) and len(p) == 2 and all(type(v) is int and v > 0 for v in p) for p in pairs):
                rep.err("%s: bad rg" % where)
            elif any(str(p[0]) not in d["materials"] for p in pairs):
                rep.err("%s: material missing" % where)
        sides = {}
        for nid in r.get("tr", []) if _is_id_list(r.get("tr")) else []:
            npc = npcs.get(str(nid))
            if npc is None:
                rep.err("%s: teacher npc %s missing" % (where, nid))
            else:
                sides[npc.get("f", "")] = sides.get(npc.get("f", ""), 0) + 1
        if any(n > MAX_TEACHERS_PER_SIDE for n in sides.values()):
            rep.err("%s: more than %d teachers per side" % (where, MAX_TEACHERS_PER_SIDE))
    for iid, r in d["materials"].items():
        where = "material %s" % iid
        if set(r) - MATERIAL_KEYS:
            rep.err("%s: unknown keys %s" % (where, sorted(set(r) - MATERIAL_KEYS)))
        for k in ("ic", "vp"):
            if k in r and (type(r[k]) is not int or r[k] <= 0):
                rep.err("%s: bad %s" % (where, k))
        for k in ("n", "de"):
            if k in r and (not isinstance(r[k], str) or not r[k]):
                rep.err("%s: bad %s" % (where, k))
    for iid, r in ritems.items():
        where = "ritem %s" % iid
        if iid in d["items"]:
            rep.err("%s: also in items" % where)
        if set(r) - RITEM_KEYS:
            rep.err("%s: unknown keys %s" % (where, sorted(set(r) - RITEM_KEYS)))
        if "vp" in r and (type(r["vp"]) is not int or r["vp"] <= 0):
            rep.err("%s: bad vp" % where)
        for key in ("n", "q", "sk", "sp"):
            if key not in r:
                rep.err("%s: missing %s" % (where, key))
        if not isinstance(r.get("q"), int) or not 0 <= r.get("q", -1) <= 5:
            rep.err("%s: bad quality" % where)
        if "rk" in r and (not isinstance(r["rk"], int) or isinstance(r["rk"], bool) or r["rk"] <= 0):
            rep.err("%s: bad rk" % where)
        if str(r.get("sk")) not in d["skills"]:
            rep.err("%s: skill %s missing" % (where, r.get("sk")))
        rec = d["recipes"].get(str(r.get("sp")))
        if rec is None:
            rep.err("%s: recipe %s missing" % (where, r.get("sp")))
        elif int(iid) not in rec.get("ri", []):
            rep.err("%s: recipe %s does not list it" % (where, r.get("sp")))
        elif rec.get("sk") != r.get("sk"):
            rep.err("%s: skill differs from its recipe" % where)
        for s in r.get("src", []):
            keys = SRC_KEYS.get(s.get("t"))
            if keys is None or set(s) - keys:
                rep.err("%s: bad source %r" % (where, s))
        _check_src_refs(d, rep, "ritem", iid, r)


def _check_refs(d, rep):
    npcs, objs, quests = d["npcs"], d["objects"], d["quests"]
    for iid, it in d["items"].items():
        _check_src_refs(d, rep, "item", iid, it)
        if "set" in it and str(it["set"]) not in d["sets"]:
            rep.err("item %s: set %s missing" % (iid, it["set"]))
    for kind, table in (("npc", npcs), ("object", objs)):
        for k, r in table.items():
            if "z" in r and str(r["z"]) not in d["zones"]:
                rep.err("%s %s: zone %s missing" % (kind, k, r["z"]))
            if "i" in r and str(r["i"]) not in d["instances"]:
                rep.err("%s %s: instance %s missing" % (kind, k, r["i"]))
            for ax in ("x", "y"):
                if ax in r and not 0 <= r[ax] <= 100:
                    rep.err("%s %s: %s out of range" % (kind, k, ax))
    for k, r in quests.items():
        s = r.get("s")
        if s:
            if s[0] == "n" and str(s[1]) not in npcs:
                rep.err("quest %s: start npc %s missing" % (k, s[1]))
            if s[0] == "o" and str(s[1]) not in objs:
                rep.err("quest %s: start object %s missing" % (k, s[1]))
        if "z" in r and str(r["z"]) not in d["zones"]:
            rep.err("quest %s: zone %s missing" % (k, r["z"]))
    for k, r in d["sets"].items():
        for i in r["items"]:
            if str(i) not in d["items"]:
                rep.err("set %s: item %s missing" % (k, i))


def _check_classes(d, rep):
    classes = d.get("classes")
    if not isinstance(classes, dict) or sorted(classes) != sorted(CLASSES):
        rep.err("classes must hold exactly the nine classes")
        return
    for name, c in classes.items():
        if set(c) - {"mask", "armor", "weapons", "dual", "builds"} or not {"mask", "armor", "weapons", "builds"} <= set(c):
            rep.err("class %s: wrong keys" % name)
            continue
        ids = [b.get("id") for b in c["builds"]]
        if len(set(ids)) != len(ids) or sum(1 for b in c["builds"] if b.get("def")) != 1:
            rep.err("class %s: builds need unique ids and one default" % name)
        for b in c["builds"]:
            where = "class %s, build %s" % (name, b.get("id"))
            if set(b) - {"id", "n", "de", "tree", "guide", "hands", "pref", "lv", "max", "def"}:
                rep.err(where + ": unknown keys")
            if not re.fullmatch(r"[a-z0-9_-]{1,32}", b.get("id") or "") or b.get("tree") not in (1, 2, 3):
                rep.err(where + ": bad id or tree")
            if "guide" in b and not re.fullmatch(r"[a-z-]+/[a-z-]+", b["guide"]):
                rep.err(where + ": bad guide")
            if not b.get("hands") or set(b["hands"]) - HANDS:
                rep.err(where + ": bad hands")
            for part in ("lv", "max"):
                w = b.get(part)
                if not isinstance(w, dict) or not w or set(w) - WEIGHT_KEYS or any(
                        isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 100 for v in w.values()):
                    rep.err("%s: bad weights in %s" % (where, part))


def _check_items(d, rep):
    for iid, it in d["items"].items():
        extra = set(it) - ITEM_KEYS
        if extra:
            rep.err("item %s: unknown keys %s" % (iid, sorted(extra)))
        for key in ("n", "q", "il", "rl", "s", "c", "k"):
            if key not in it:
                rep.err("item %s: missing %s" % (iid, key))
        if it.get("c") not in (2, 4):
            rep.err("item %s: bad class" % iid)
        if not 1 <= it.get("q", 0) <= 5:
            rep.err("item %s: bad quality" % iid)
        if it.get("e") not in (None, 1):
            rep.err("item %s: bad e flag" % iid)
        bad = set(it.get("st", {})) - ST_KEYS
        if bad:
            rep.err("item %s: unknown stat keys %s" % (iid, sorted(bad)))
        for k, v in it.get("st", {}).items():
            if k == "wskill":
                if not isinstance(v, dict) or not v:
                    rep.err("item %s: bad wskill" % iid)
            elif not isinstance(v, (int, float)) or isinstance(v, bool) or v == 0:
                rep.err("item %s: bad stat value %s=%r" % (iid, k, v))
        if "d" in it and (len(it["d"]) != 4 or it["d"][0] > it["d"][1]):
            rep.err("item %s: bad damage" % iid)
        if "pd" in it and (not isinstance(it["pd"], (int, float)) or isinstance(it["pd"], bool)
                           or not 0 < it["pd"] < 200):
            rep.err("item %s: bad pd %r" % (iid, it["pd"]))
        for fx in it.get("fx", []):
            if fx.get("t") not in ("equip", "use", "proc") or "en" not in fx:
                rep.err("item %s: bad fx" % iid)
            for lang in ("en", "de"):
                if lang in fx and ("$" in fx[lang] or not fx[lang]):
                    rep.err("item %s: unresolved placeholder in fx" % iid)
        for s in it.get("src", []):
            keys = SRC_KEYS.get(s.get("t"))
            if keys is None or set(s) - keys:
                rep.err("item %s: bad source %r" % (iid, s))


def _check_manifest(raw, rep):
    path = os.path.join(DATA, "manifest.json")
    with open(path, "r", encoding="utf-8") as fh:
        m = json.load(fh)
    sha = hashlib.sha256(raw).hexdigest()
    if m.get("sha256") != sha:
        rep.err("manifest sha256 does not match gear.json")
    if m.get("revision") != sha[:16]:
        rep.err("manifest revision does not match gear.json")
    if m.get("bytes") != len(raw):
        rep.err("manifest bytes do not match gear.json")
    if m.get("schema") != SCHEMA:
        rep.err("manifest schema mismatch")
    for key in m:
        if "time" in key.lower() or "date" in key.lower():
            rep.err("manifest must not contain timestamps (%s)" % key)
    for key in ("counts", "sources", "game"):
        if key not in m:
            rep.err("manifest missing " + key)
    return m


def _committed_counts():
    try:
        out = subprocess.run(["git", "show", "HEAD:data/manifest.json"], cwd=fetch.ROOT, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout.decode("utf-8")).get("counts")
    except ValueError:
        return None


def _committed_gear():
    try:
        out = subprocess.run(["git", "show", "HEAD:data/gear.json"], cwd=fetch.ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout.decode("utf-8"))
    except ValueError:
        return None


def _german_share(d, section):
    """Share of the records of a section that have a German name (None if the section is empty or missing)."""
    table = d.get(section)
    if not isinstance(table, dict) or not table:
        return None
    return sum(1 for r in table.values() if r.get("de")) / float(len(table))


def _check_german(d, old, rep):
    """The share of items, recipes and ritems with a German name may not fall by more than 5 percent (relative)
    against the committed data; sections the committed data does not have are not compared."""
    for section in ("items", "recipes", "ritems", "materials"):
        before, now = _german_share(old, section), _german_share(d, section)
        if before and now is not None and now < before * (1 - MAX_DROP_PERCENT / 100.0):
            rep.err("%s with a German name dropped from %.1f %% to %.1f %%" % (section, before * 100, now * 100))


def _check_regression(m, rep):
    old = _committed_counts()
    if not old:
        return
    for key in ("items", "withSource", "recipes", "ritems", "materials", "raidLoot"):  # the later ones only once the committed manifest has them
        before, now = old.get(key), m["counts"].get(key)
        if before and now is not None and now < before * (1 - MAX_DROP_PERCENT / 100.0):
            rep.err("%s dropped from %d to %d (more than %.0f %%)" % (key, before, now, MAX_DROP_PERCENT))


LAST_NOTES = []


def validate(use_git=True):
    rep = Report()
    LAST_NOTES.clear()
    rep.notes = LAST_NOTES
    gear = os.path.join(DATA, "gear.json")
    if not os.path.exists(gear):
        return ["data/gear.json missing"]
    with open(gear, "rb") as fh:
        raw = fh.read()
    text = _check_layout(raw, rep)
    try:
        d = json.loads(text)
    except ValueError as exc:
        return ["gear.json is not valid JSON: %s" % exc]
    if d.get("schema") != SCHEMA:
        rep.err("schema must be %d" % SCHEMA)
    if not isinstance(d.get("game"), str):
        rep.err("game missing")
    for name in SECTIONS:
        sec = d.get(name)
        if not isinstance(sec, dict):
            rep.err("section %s missing" % name)
            return rep.errors
        ids = [int(k) for k in sec]
        if ids != sorted(set(ids)):
            rep.err("section %s is not sorted by id" % name)
    _check_classes(d, rep)
    _check_items(d, rep)
    _check_recipes(d, rep)
    _check_refs(d, rep)
    m = _check_manifest(raw, rep)
    if m["counts"].get("items") != len(d["items"]):
        rep.err("manifest item count mismatch")
    for key in ("recipes", "ritems", "materials"):
        if m["counts"].get(key) != len(d[key]):
            rep.err("manifest %s count mismatch" % key)
    if m["game"] != d["game"]:
        rep.err("manifest game mismatch")
    if use_git:
        _check_regression(m, rep)
        old = _committed_gear()
        if old:
            _check_german(d, old, rep)
    return rep.errors


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    errors = validate(use_git="--no-git" not in argv)
    if LAST_NOTES:
        print("note: %d recipes have a learn level (lv) above their yellow step (y)" % len(LAST_NOTES))
    if errors:
        for e in errors:
            print("ERROR:", e)
        return 1
    print("data/ is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
