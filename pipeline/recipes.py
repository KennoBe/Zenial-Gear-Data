"""Recipes: the crafting spells of the professions, the recipe items that teach them and the trainers.

Everything here works on plain tables (dicts and lists), so it can be tested without the real data.

Which crafting spells are listed is the rule of the addon generator `_dev/tools/community_craft_data.py` in the wow
repository (docstring "A crafting spell of SkillLineAbility is kept (learnable) when all of these hold"); keep both
the same. The rule: TrivialSkillLineRankHigh > 0, a SpellName that is no placeholder (BAD_NAME below is a copy of the
addon's), and the spell is an enchantment (effects 53, 54, 92) or creates (effect 24) an item that exists in ItemSparse
(with a name that is no placeholder; here the hotfix rows count, too) or in Item. Difference: the generator reads
ItemSparse without hotfix rows. Recipe items are class 9 according to Item and need a name from ItemSparse.
"""
import collections
import re

from .items import _i

# Alchemy, Blacksmithing, Enchanting, Engineering, Leatherworking, Tailoring, Cooking, First Aid, Fishing
PROFESSIONS = (171, 164, 333, 202, 165, 197, 185, 129, 356)

EFFECT_CREATE_ITEM = 24
EFFECT_LEARN_SPELL = 36
ENCHANT_EFFECTS = (53, 54, 92)  # enchant item, enchant item (temporary), enchant held item
RECIPE_CLASS = 9
TRIGGER_LEARN_RECIPE = 6    # ItemEffect.TriggerType of a recipe item
MAX_TEACHERS = 4
# placeholder names, a copy of BAD_NAME in _dev/tools/community_craft_data.py (wow repository)
BAD_NAME = re.compile(
    r"\b(?:old|unused|deprecated|test|testing|debug|placeholder|dnd|dnt|nyi|ph)\b|\(old\)|\(not used\)|\[(?:ph|dnd|dnt|tmp)\]"
    r"|^zz|^monster\s*-|^template\b|do not use",
    re.I,
)


def good(name):
    return bool(name) and not BAD_NAME.search(name)


def profession_abilities(rows):
    """SkillLineAbility rows -> {spell: {"sk", "lv", "lo", "hi", "auto"}} for the professions. The first row in file
    order wins (like the addon generator); `lo` is TrivialSkillLineRankLow (yellow from), `hi` is
    TrivialSkillLineRankHigh (grey from), `auto` is true if the spell is not
    learned from a trainer or a recipe item (AcquireMethod other than 0)."""
    out = {}
    for r in rows:
        sk = _i(r["SkillLine"])
        spell = _i(r["Spell"])
        if sk not in PROFESSIONS or spell in out:
            continue
        out[spell] = {"sk": sk, "lv": _i(r["MinSkillLineRank"]),
                      "lo": _i(r.get("TrivialSkillLineRankLow")), "hi": _i(r["TrivialSkillLineRankHigh"]),
                      "auto": _i(r["AcquireMethod"]) != 0}
    return out


def teaches_map(spell_effects):
    """Learn spell -> the spell it teaches (effect 36)."""
    out = {}
    for spell, effects in spell_effects.items():
        for e in effects:
            if _i(e["Effect"]) == EFFECT_LEARN_SPELL and _i(e["EffectTriggerSpell"]):
                out[spell] = _i(e["EffectTriggerSpell"])
    return out


def _item_ok(tables, item):
    """The item exists: in ItemSparse with a name that is no placeholder, or in Item."""
    sp = tables.sparse.get(item)
    if sp is not None:
        return good(sp["Display_lang"])
    return item in tables.item


def _item_icon(tables, item):
    """Icon file id of an item (Item table, else its appearance), or 0."""
    icon = _i((tables.item.get(item) or {}).get("IconFileDataID"))
    return icon or (getattr(tables, "look_icon", None) or {}).get(item) or 0


def _result(tables, spell):
    """(created item id or 0, is an enchantment) of a crafting spell; the item is the one of the lowest effect index."""
    item, enchant = 0, False
    for e in tables.spell_effects.get(spell, ()):
        eff = _i(e["Effect"])
        if eff in ENCHANT_EFFECTS:
            enchant = True
        elif eff == EFFECT_CREATE_ITEM and not item and _item_ok(tables, _i(e["EffectItemType"])):
            item = _i(e["EffectItemType"])
    return (0, True) if enchant else (item, False)


def reagents(rows):
    """SpellReagents rows -> {spell: [[item, count], ...]} in the order of the game."""
    out = {}
    for r in rows:
        found = [[_i(r["Reagent_%d" % i]), _i(r["ReagentCount_%d" % i])] for i in range(8)]
        found = [pair for pair in found if pair[0] > 0 and pair[1] > 0]
        if found:
            out[_i(r["SpellID"])] = found
    return out


TWO_HANDED = 1 << 1 | 1 << 5 | 1 << 6 | 1 << 8 | 1 << 10  # weapon subclasses: axe, mace, polearm, sword, staff
SLOT_WEAPON, SLOT_SHIELD, SLOT_TWO_HANDED, SLOT_ROBE, SLOT_CHEST = 13, 14, 17, 20, 5


def enchant_slots(rows):
    """SpellEquippedItems rows -> {spell: inventory type the enchantment goes on} (13 any weapon, 17 two-handed)."""
    out = {}
    for r in rows:
        item_class, types, subs = _i(r["EquippedItemClass"]), _i(r["EquippedItemInvTypes"]), _i(r["EquippedItemSubclass"])
        slot = 0
        if item_class == 2:
            slot = SLOT_TWO_HANDED if subs > 0 and not subs & ~TWO_HANDED else SLOT_WEAPON
        elif item_class == 4 and types > 0:
            slot = (types & -types).bit_length() - 1
        elif item_class == 4 and subs == 1 << 6:
            slot = SLOT_SHIELD
        if slot:
            out[_i(r["SpellID"])] = SLOT_CHEST if slot == SLOT_ROBE else slot
    return out


def made_count(tables, spell, item):
    """How many of `item` one cast makes (at least 1)."""
    for e in tables.spell_effects.get(spell, ()):
        if _i(e["Effect"]) == EFFECT_CREATE_ITEM and _i(e["EffectItemType"]) == item:
            return max(1, _i(e.get("EffectBasePointsF")))
    return 1


def add_materials(recipes, tables, reagent_map, slots, vendor_price):
    """Adds `rg`, `nu`, `sl` and the kind of the made item (`c`, `k`, `s`, `rl`) to the recipes and returns the materials: item id -> {"n","de","q","ic","vp"}.
    `vendor_price(item)` is the price of one piece at a vendor with unlimited stock, or None."""
    materials = {}
    for spell, rec in recipes.items():
        if reagent_map.get(spell):
            rec["rg"] = reagent_map[spell]
        if "it" in rec:
            count = made_count(tables, spell, rec["it"])
            if count > 1:
                rec["nu"] = count
            made, sparse = tables.item.get(rec["it"]) or {}, tables.sparse.get(rec["it"]) or {}
            rec["c"], rec["k"] = _i(made.get("ClassID")), _i(made.get("SubclassID"))
            for key, value in (("s", sparse.get("InventoryType")), ("rl", sparse.get("RequiredLevel"))):
                if _i(value) > 0:
                    rec[key] = _i(value)
        elif spell in slots:
            rec["sl"] = slots[spell]
        for item, _ in rec.get("rg", ()):
            if item in materials:
                continue
            out = {}
            sparse = tables.sparse.get(item)
            if sparse is not None:
                out["n"] = (sparse["Display_lang"] or "").strip()
                de = ((getattr(tables, "sparse_de", None) or {}).get(item) or {}).get("Display_lang")
                if de and de.strip() != out["n"]:
                    out["de"] = de.strip()
                out["q"] = _i(sparse["OverallQualityID"])
            icon = _item_icon(tables, item)
            if icon > 0:
                out["ic"] = icon
            price = vendor_price(item)
            if price:
                out["vp"] = price
            materials[item] = out
    return materials


def add_vendor_prices(ritems, price):
    """Adds `vp` to the recipe items a vendor sells (a source "vendor", limited stock included). `price(item)` is
    the price of one piece in copper or 0."""
    for iid, rec in ritems.items():
        if any(s["t"] == "vendor" for s in rec.get("src", ())) and price(iid):
            rec["vp"] = price(iid)


def crafting_spells(tables, abilities, spell_names, spell_names_de, learn_level=None):
    """Spell id -> {"n", "de", "sk", "it", "lv", "auto"} for the crafting spells of the professions that the
    addon lists: thresholds set, a name that is no placeholder, and an enchantment or a created item.
    `it` is 0 for enchantments; `ic` icon, `q` quality of the made item, `y`/`g` yellow/grey from skill level; `lv` is the skill level it can be learned at (vmangos trainers and recipe items
    first, then the game table if it says more than 1; 0 = unknown)."""
    learn_level = learn_level or {}
    out = {}
    for spell, ab in abilities.items():
        name = (spell_names.get(spell) or "").strip()
        if ab["hi"] <= 0 or not good(name):
            continue
        item, enchant = _result(tables, spell)
        if not item and not enchant:
            continue
        rec = {"n": name, "sk": ab["sk"], "it": item,
               "lv": learn_level.get(spell) or (ab["lv"] if ab["lv"] > 1 else 0), "auto": ab["auto"]}
        # icon: the made item's, for enchantments (and items without an icon) the spell's
        icon = (_item_icon(tables, item) if item else 0) or (getattr(tables, "spell_icon", None) or {}).get(spell, 0)
        if icon > 0:
            rec["ic"] = icon
        sp = tables.sparse.get(item) if item else None
        if sp is not None and "OverallQualityID" in sp:
            rec["q"] = _i(sp["OverallQualityID"])
        if ab.get("lo", 0) > 0:
            rec["y"] = ab["lo"]
        rec["g"] = ab["hi"]
        de = (spell_names_de.get(spell) or "").strip()
        if de and de != name:
            rec["de"] = de
        out[spell] = rec
    return out


def recipe_items(tables, abilities, teaches, vm_rows=None):
    """Recipe item id -> {"sp": crafting spell, "sk", "rk"}: items of class 9 (Item) that have a name in ItemSparse
    that is no placeholder and teach a crafting spell of the professions (ItemEffect trigger 6 -> learn spell ->
    spell; for items without such an effect the vmangos item template spells)."""
    vm_rows = vm_rows or {}
    out = {}
    for iid, it in tables.item.items():
        sp = tables.sparse.get(iid)
        if sp is None or _i(it["ClassID"]) != RECIPE_CLASS or not good((sp["Display_lang"] or "").strip()):
            continue
        learn = [_i(e["SpellID"]) for e in tables.item_effects.get(iid, ()) if _i(e["TriggerType"]) == TRIGGER_LEARN_RECIPE]
        if not learn:
            v = vm_rows.get(iid)
            if v is not None:
                learn = [s for s in (v["spellid_1"], v["spellid_2"]) if s]
        target = None
        for s in learn:
            for cand in (teaches.get(s), s):
                if cand in abilities:
                    target = cand
                    break
            if target:
                break
        if target is None:
            continue
        rk = _i(sp["RequiredSkillRank"])
        if not rk and iid in vm_rows:
            rk = vm_rows[iid]["required_skill_rank"] or 0
        rec = {"sp": target, "sk": abilities[target]["sk"]}
        if rk > 0:
            rec["rk"] = rk
        out[iid] = rec
    return out


def pick_teachers(candidates, rec_of, limit=MAX_TEACHERS):
    """Up to `limit` NPC ids per faction side, those with a known place first (the same choice as for vendors).
    `rec_of(nid)` returns the npc record or None."""
    groups = collections.defaultdict(list)
    for nid in candidates:
        rec = rec_of(nid)
        if rec is None or "[UNUSED]" in rec["n"]:
            continue
        located = 1 if ("x" in rec or "i" in rec) else 0
        groups[rec.get("f", "")].append((-located, nid))
    out = []
    for f in sorted(groups):
        out.extend(nid for _, nid in sorted(groups[f])[:limit])
    return out


def assemble(spells, ritems, ritem_src, teachers, ritem_tables):
    """Build the recipes and ritems sections. Every crafting spell of `spells` is a recipe, with or without
    trainers and recipe items.
    spells: crafting_spells, ritems: recipe_items, ritem_src: item id -> src list,
    teachers: spell -> npc ids, ritem_tables: item id -> {"n","de","q","ic"} (items missing there are left out).
    Returns (recipes, ritems out)."""
    by_spell = collections.defaultdict(list)
    for iid, r in ritems.items():
        if iid in ritem_tables:
            by_spell[r["sp"]].append(iid)
    recipes, out_items = {}, {}
    for spell, rec in spells.items():
        ids = sorted(by_spell.get(spell, ()))
        tr = teachers.get(spell, [])
        out = {"n": rec["n"]}
        if "de" in rec:
            out["de"] = rec["de"]
        out["sk"] = rec["sk"]
        if rec["it"]:
            out["it"] = rec["it"]
        if rec["lv"] > 0:
            out["lv"] = rec["lv"]
        if rec["auto"]:
            out["au"] = 1
        if ids:
            out["ri"] = ids
        if tr:
            out["tr"] = tr
        for k in ("ic", "q", "y", "g"):
            if k in rec:
                out[k] = rec[k]
        recipes[spell] = out
        for iid in ids:
            r = dict(ritem_tables[iid])
            r["sk"] = ritems[iid]["sk"]
            if "rk" in ritems[iid]:
                r["rk"] = ritems[iid]["rk"]
            r["sp"] = spell
            if ritem_src.get(iid):
                r["src"] = ritem_src[iid]
            out_items[iid] = r
    return recipes, out_items


def skill_icons(skill_rows, spell_icon):
    """Profession id -> icon file id: SkillLine SpellIconFileID, else the icon of its SpellBookSpellID spell."""
    out = {}
    for r in skill_rows:
        sk = _i(r["ID"])
        if sk not in PROFESSIONS:
            continue
        icon = _i(r.get("SpellIconFileID")) or spell_icon.get(_i(r.get("SpellBookSpellID")), 0)
        if icon > 0:
            out[sk] = icon
    return out
