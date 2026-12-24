"""Boss loot of the raids that Questie and vmangos do not know, from the AllTheThings database (MIT licence).

Its files are Lua source that calls functions such as `e(3337, { ... i(278209) ... })`. Nothing is executed:
only the calls with their ids and the nesting are read, so other changes to the files do no harm.
Names of the bosses and raids come from the game tables (DungeonEncounter, Map).
"""
import re

from .fetch import FetchError
from .items import _i

BOSS_RANK = 3

# raid (Map id) -> file name in the AllTheThings folder "dungeons & raids"
FILES = {2981: "1.0 - hyjal summit.lua", 3052: "1.0 - barrow deeps.lua"}

# DungeonEncounter id -> (NPC id that stands for the boss, other callers that hold its loot).
# Loot listed under the encounter (`e`) needs no caller; bosses listed as NPC (`n`) or by the chest
# they leave (`o`) are matched by these.
BOSSES = {
    3337: (249790, ()),
    3338: (250070, ()),
    3339: (250081, ()),
    3340: (257638, ()),
    3341: (249787, ()),
    3342: (253861, ()),
    3343: (250074, ()),
    3344: (250076, ()),
    3345: (250075, ()),
    3346: (250077, ()),
    3347: (250083, ()),
    3348: (250078, ()),
    3349: (250079, ()),
    3483: (259866, ()),
    3484: (259907, ()),
    3485: (259905, (("n", 259906),)),   # Ravus and Darlissa
    3486: (259904, ()),
    3487: (259911, (("o", 665113),)),   # Del'lynar's Effects
    3488: (259913, ()),
    3489: (259902, ()),
    3490: (259912, (("o", 651023),)),   # Cache of the Warden
    3491: (259867, ()),
}

# comments and strings are skipped, a call is noted with its name and first number, brackets give the nesting
_TOKEN = re.compile(r"--\[(=*)\[.*?\]\1\]|--[^\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'"
                    r"|(?P<call>[A-Za-z_]\w*)\s*\(\s*(?P<id>\d+)?|(?P<open>\()|(?P<close>\))", re.S)


def parse(text):
    """The items of each caller: {(function, id): {item ids}}. An item counts for the call directly around it,
    so quest rewards and the contents of other items are not taken for boss loot."""
    out, stack = {}, []
    for m in _TOKEN.finditer(text):
        if m.group("call"):
            call = (m.group("call"), int(m.group("id") or 0))
            if call[0] == "i" and call[1] and stack:
                out.setdefault(stack[-1], set()).add(call[1])
            stack.append(call)
        elif m.group("open"):
            stack.append(("", 0))
        elif m.group("close") and stack:
            stack.pop()
    return out


def load(texts, encounters, encounters_de):
    """`texts` is map id -> file text, `encounters` and `encounters_de` are the rows of DungeonEncounter.
    Return (item id -> set of npc ids, npc id -> npc record as in gear.json)."""
    names = {_i(r["ID"]): r for r in encounters}
    german = {_i(r["ID"]): r["Name_lang"] for r in encounters_de}
    drops, npcs = {}, {}
    for map_id, text in sorted(texts.items()):
        found = parse(text)
        for enc, (npc, callers) in sorted(BOSSES.items()):
            row = names.get(enc)
            if row is None or _i(row["MapID"]) != map_id:
                continue
            loot = set()
            for caller in (("e", enc), ("n", npc)) + callers:
                loot |= found.get(caller, set())
            if not loot:
                # a renamed or rebuilt file must not take the loot out of the data unnoticed
                raise FetchError("no loot for %s in the AllTheThings file of map %d" % (row["Name_lang"], map_id))
            rec = {"n": row["Name_lang"], "r": BOSS_RANK, "i": map_id}
            if german.get(enc) and german[enc] != rec["n"]:
                rec["de"] = german[enc]
            npcs[npc] = rec
            for item in loot:
                drops.setdefault(item, set()).add(npc)
    return drops, npcs
