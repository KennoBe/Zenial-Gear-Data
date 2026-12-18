"""Compute item values from the wago.tools game tables.

Formulas follow the Blizzard item budget: the stat values are not stored per
item but derived from the item level, quality and inventory slot.
"""
import ast
import collections
import math
import operator
import re

from . import fetch

# ---- item selection -------------------------------------------------------

EQUIP_INVENTORY_TYPES = {1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 20, 21, 22, 23, 25, 26, 28}

# RandPropPoints column index per inventory type
SLOT_INDEX = {
    1: 0, 5: 0, 20: 0, 7: 0, 17: 0,
    3: 1, 6: 1, 8: 1, 10: 1, 12: 1,
    2: 2, 9: 2, 11: 2, 16: 2, 14: 2, 23: 2,
    13: 3, 21: 3, 22: 3,
    15: 4, 25: 4, 26: 4, 28: 4,
}

# Placeholder/test items. Matched against the English name; kept conservative.
_BAD_NAME = re.compile(
    r"\btest(?:ing)?\b|qatest|\bdeprecated\b|\bunused\b|\(old\)|(?-i:^OLD[A-Za-z])|\bdep\b\s*$|\bph\b"
    r"|^dnt|^template item|^\d\d (?:green|blue|rare|epic) |^martin (?:thunder|fury)"
    r"|\[(?:ph|tmp|dnt)\]|\bdnd\b|^zzz|^monster\s*-|\bplaceholder\b|do not use|\bnpc equip",
    re.I,
)

# ---- stat tables -----------------------------------------------------------

# ItemSparse StatModifier_bonusStat id -> st key (value used as is)
STAT_KEY = {
    0: "mana", 1: "hp", 3: "agi", 4: "str", 5: "int", 6: "spi", 7: "sta",
    12: "def", 38: "ap", 39: "rap",
    41: "heal", 43: "mp5", 45: "sp", 46: "hp5", 48: "bv", 50: "barmor",
    51: "r_fire", 52: "r_frost", 54: "r_shadow", 55: "r_nature", 56: "r_arcane",
    84: "sp_holy", 85: "sp_fire", 86: "sp_nature", 87: "sp_frost", 88: "sp_shadow", 89: "sp_arcane",
    37: "exp", 36: "haste",
}
SCHOOL_KEYS = ["sp_holy", "sp_fire", "sp_nature", "sp_frost", "sp_shadow", "sp_arcane"]
RESIST_KEYS = ["r_fire", "r_frost", "r_nature", "r_shadow", "r_arcane"]
# rating -> percent at level 60 (compared with Classic items whose percentage is known); hit and crit count for spells, too
RATING_PER_PERCENT = {31: ("hit", 10.0), 32: ("crit", 14.0), 13: ("dodge", 12.0), 14: ("parry", 15.0), 15: ("block", 5.0)}
# weapon skill stat ids -> SkillLine id
WEAPON_SKILL_STAT = {90: 172, 91: 160, 92: 55, 96: 173, 98: 473}
WEAPON_SKILL_LINES = {43, 44, 45, 46, 54, 55, 136, 160, 162, 172, 173, 176, 226, 228, 229, 473}

# stats without an st key: rendered as effect text. id -> (en, de) with {v}
STAT_TEXT = {
    47: ("Spell Penetration +{v}", "Zauberdurchschlagskraft +{v}"),
    53: ("+{v} Holy Resistance", "+{v} Heiligwiderstand"),
    83: ("+{v} Weapon Damage", "+{v} Waffenschaden"),
    112: ("Herbalism +{v}", "Kräuterkunde +{v}"),
    113: ("Mining +{v}", "Bergbau +{v}"),
    114: ("Skinning +{v}", "Kürschnerei +{v}"),
    117: ("Fishing +{v}", "Angeln +{v}"),
    119: ("Reduces target Fire resistance by {v}", "Verringert den Feuerwiderstand des Ziels um {v}"),
    121: ("Reduces target Frost resistance by {v}", "Verringert den Frostwiderstand des Ziels um {v}"),
    127: ("+{v} Attack Power against Demons", "+{v} Angriffskraft gegen Dämonen"),
    128: ("+{v} Attack Power against Undead", "+{v} Angriffskraft gegen Untote"),
    131: ("+{v} Attack Power against Beasts", "+{v} Angriffskraft gegen Wildtiere"),
    135: ("+{v} spell damage against Demons", "+{v} Zauberschaden gegen Dämonen"),
    136: ("+{v} spell damage against Undead", "+{v} Zauberschaden gegen Untote"),
}
STAT_ALL_RESIST = 124
STAT_SPELL_DAMAGE = 42  # damage only, all schools

# ---- spell auras that become st values ------------------------------------

AURA_DAMAGE_DONE = 13
AURA_HEALING_DONE = 135
AURA_STAT = 29
AURA_RESIST = 22
AURA_SKILL = 30
AURA_HEALTH = 34
AURA_PARRY = 47
AURA_DODGE = 49
AURA_BLOCK = 51
AURA_BLOCK_VALUE = 158
SKILL_DEFENSE = 95
AURA_REGEN = 84
AURA_POWER_REGEN = 85
AURA_CRIT = 52
AURA_HIT = 54
AURA_SPELL_HIT = 55
AURA_SPELL_CRIT = 57
AURA_AP = 99
AURA_RAP = 124
MAIN_STAT_KEY = {0: "str", 1: "agi", 2: "sta", 3: "int", 4: "spi"}
SCHOOL_BIT_KEY = {2: "sp_holy", 4: "sp_fire", 8: "sp_nature", 16: "sp_frost", 32: "sp_shadow", 64: "sp_arcane"}
RESIST_BIT_KEY = {4: "r_fire", 16: "r_frost", 8: "r_nature", 32: "r_shadow", 64: "r_arcane"}

QUALITY_COLUMN = {5: "Epic", 4: "Epic", 3: "Superior"}


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return 0


def _flatten(values):
    out = []
    for v in values:
        if isinstance(v, list):
            out.extend(_flatten(v))
        else:
            out.append(v)
    return out


def apply_hotfix_rows(table, header, rows):
    """Put hotfix rows (record id -> nested value list in table column order) into `table`, replacing
    the row from the table file. Rows that do not fit the columns are skipped. Returns the record ids used."""
    used = []
    for rid in sorted(rows):
        flat = _flatten(rows[rid])
        if len(flat) != len(header) or any(isinstance(v, (dict, bool)) for v in flat):
            continue
        row = {h: ("" if v is None else str(v)) for h, v in zip(header, flat)}
        if _i(row.get("ID")) != rid:
            continue
        table[rid] = row
        used.append(rid)
    return used


class Tables:
    """All wago tables needed for the item computation, indexed."""

    def __init__(self, build):
        rd = lambda t, l="enUS": fetch.read_csv(build, t, l)
        self.build = build
        self.item = {_i(r["ID"]): r for r in rd("Item")}
        self.sparse = {_i(r["ID"]): r for r in rd("ItemSparse")}
        self.sparse_de = {_i(r["ID"]): r for r in rd("ItemSparse", "deDE")}
        hot = fetch.read_hotfixes(build, "ItemSparse")
        header = fetch.csv_header(build, "ItemSparse")
        self.hotfixed = apply_hotfix_rows(self.sparse, header, hot["enUS"])
        apply_hotfix_rows(self.sparse_de, fetch.csv_header(build, "ItemSparse", "deDE"), hot["deDE"])
        self.rpp = {_i(r["ID"]): r for r in rd("RandPropPoints")}
        self.dmg = {}
        for key, table in (("1h", "ItemDamageOneHand"), ("1hc", "ItemDamageOneHandCaster"),
                           ("2h", "ItemDamageTwoHand"), ("2hc", "ItemDamageTwoHandCaster"),
                           ("ranged", "ItemDamageRanged"), ("thrown", "ItemDamageThrown"),
                           ("wand", "ItemDamageWand")):
            self.dmg[key] = {_i(r["ItemLevel"]): r for r in rd(table)}
        self.armor_total = {_i(r["ItemLevel"]): r for r in rd("ItemArmorTotal")}
        self.armor_quality = {_i(r["ID"]): r for r in rd("ItemArmorQuality")}
        self.armor_shield = {_i(r["ItemLevel"]): r for r in rd("ItemArmorShield")}
        self.armor_loc = {_i(r["ID"]): r for r in rd("ArmorLocation")}
        item_effect = {_i(r["ID"]): r for r in rd("ItemEffect")}
        self.item_effects = collections.defaultdict(list)
        for r in sorted(rd("ItemXItemEffect"), key=lambda r: _i(r["ID"])):
            e = item_effect.get(_i(r["ItemEffectID"]))
            if e:
                self.item_effects[_i(r["ItemID"])].append(e)
        self.spell_effects = collections.defaultdict(list)
        for r in rd("SpellEffect"):
            if _i(r["DifficultyID"]) == 0:
                self.spell_effects[_i(r["SpellID"])].append(r)
        for rows in self.spell_effects.values():
            rows.sort(key=lambda r: _i(r["EffectIndex"]))
        self.spell_name = {_i(r["ID"]): r["Name_lang"] for r in rd("SpellName")}
        self.spell_name_de = {_i(r["ID"]): r["Name_lang"] for r in rd("SpellName", "deDE")}
        self.spell_en = {_i(r["ID"]): r["Description_lang"] for r in rd("Spell")}
        self.spell_de = {_i(r["ID"]): r["Description_lang"] for r in rd("Spell", "deDE")}
        looks = {_i(r["ID"]): _i(r["DefaultIconFileDataID"]) for r in rd("ItemAppearance")}
        self.look_icon = {}
        for r in rd("ItemModifiedAppearance"):
            self.look_icon.setdefault(_i(r["ItemID"]), looks.get(_i(r["ItemAppearanceID"]), 0))
        self.aura_options = {}
        for r in rd("SpellAuraOptions"):
            if _i(r["DifficultyID"]) == 0:
                self.aura_options[_i(r["SpellID"])] = r
        duration = {_i(r["ID"]): _i(r["Duration"]) for r in rd("SpellDuration")}
        self.spell_duration = {}
        self.spell_icon = {}
        for r in rd("SpellMisc"):
            if _i(r["DifficultyID"]) == 0:
                if _i(r["SpellIconFileDataID"]) and _i(r["SpellID"]) not in self.spell_icon:
                    self.spell_icon[_i(r["SpellID"])] = _i(r["SpellIconFileDataID"])
                d = duration.get(_i(r["DurationIndex"]), 0)
                if d > 0:
                    self.spell_duration[_i(r["SpellID"])] = d
        self.ppm = {_i(r["ID"]): _f(r["BaseProcRate"]) for r in rd("SpellProcsPerMinute")}
        self.itemset = {_i(r["ID"]): r for r in rd("ItemSet")}
        self.itemset_de = {_i(r["ID"]): r for r in rd("ItemSet", "deDE")}


# ---- spell description rendering -------------------------------------------

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _safe_eval(expr):
    """Evaluate a tiny arithmetic expression (numbers, + - * / and parentheses)."""
    if not re.fullmatch(r"[0-9.+\-*/() ]+", expr):
        raise ValueError("bad expression")
    node = ast.parse(expr.strip(), mode="eval").body

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        raise ValueError("bad expression")

    return ev(node)


def _num(v, digits=0):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%." + str(max(digits, 1)) + "f") % v


class _Fail(Exception):
    pass


_VAR = re.compile(r"\$(?:([/*])(\d+(?:\.\d+)?);)?(\d+)?([A-Za-z])(\d?)")


def render_spell_text(tables, spell_id, lang):
    """Resolve a spell description to plain text, or None when it needs data we do not have."""
    src = tables.spell_en if lang == "enUS" else tables.spell_de
    text = src.get(spell_id)
    if not text:
        return None
    if "$@" in text or "$?" in text or "$g" in text or "$G" in text:
        return None
    text = re.sub(r"\|c[0-9a-fA-F]{8}", "", text).replace("|r", "")
    text = text.replace("\r", "").replace("\n", " ")
    unit_sec = "sec" if lang == "enUS" else "Sek."

    def value_of(sid, letter, idx):
        effects = tables.spell_effects.get(sid, [])
        n = int(idx) if idx else 1
        if letter in "sSmM":
            if n < 1 or n > len(effects):
                raise _Fail()
            return abs(_f(effects[n - 1]["EffectBasePointsF"]))
        if letter == "x":
            if n < 1 or n > len(effects):
                raise _Fail()
            return _f(effects[n - 1]["EffectChainTargets"])
        if letter == "t":
            if n < 1 or n > len(effects):
                raise _Fail()
            period = _f(effects[n - 1]["EffectAuraPeriod"])
            if period <= 0:
                raise _Fail()
            return period / 1000.0
        if letter in "dD":
            d = tables.spell_duration.get(sid)
            if not d:
                raise _Fail()
            return d / 1000.0
        if letter == "h":
            ao = tables.aura_options.get(sid)
            if not ao or _i(ao["ProcChance"]) <= 0 or _i(ao["ProcChance"]) > 100:
                raise _Fail()
            return float(_i(ao["ProcChance"]))
        if letter == "u":
            ao = tables.aura_options.get(sid)
            if not ao or _i(ao["ProcCharges"]) <= 0:
                raise _Fail()
            return float(_i(ao["ProcCharges"]))
        if letter in "oO":
            if n < 1 or n > len(effects):
                raise _Fail()
            period = _f(effects[n - 1]["EffectAuraPeriod"])
            d = tables.spell_duration.get(sid)
            if period <= 0 or not d:
                raise _Fail()
            return abs(_f(effects[n - 1]["EffectBasePointsF"])) * (d / period)
        raise _Fail()

    state = {"last": None}

    def var(m):
        op, opval, sid, letter, idx = m.groups()
        target = int(sid) if sid else spell_id
        v = value_of(target, letter, idx)
        if op == "/":
            v = v / float(opval)
        elif op == "*":
            v = v * float(opval)
        state["last"] = v
        if letter in "dD":
            return "%s %s" % (_num(v), unit_sec)
        return _num(v)

    def expr(m):
        inner = _VAR.sub(lambda mm: repr(_var_value(mm)), m.group(1))
        try:
            v = _safe_eval(inner)
        except (ValueError, SyntaxError, ZeroDivisionError):
            raise _Fail()
        state["last"] = v
        return _num(v, int(m.group(2) or 0))

    def _var_value(m):
        op, opval, sid, letter, idx = m.groups()
        v = value_of(int(sid) if sid else spell_id, letter, idx)
        if op == "/":
            v = v / float(opval)
        elif op == "*":
            v = v * float(opval)
        return v

    def plural(m):
        one, many = m.group(1), m.group(2)
        last = state["last"]
        return one if last is not None and abs(last - 1) < 1e-9 else many

    try:
        text = re.sub(r"\$\{([^}]*)\}(?:\.(\d))?", expr, text)
        text = _VAR.sub(var, text)
        text = re.sub(r"\$l([^:;]*):([^;]*);", plural, text)
    except _Fail:
        return None
    if "$" in text or "{" in text:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


# ---- per item computation ---------------------------------------------------

def _round_half_up(x):
    return int(math.floor(x + 0.5))


def class_unrestricted(mask):
    return mask <= 0 or (mask & 0x5DF) == 0x5DF


def race_mask(lo, hi):
    """Classic race bits (bit raceId-1). The game stores a 64 bit value split in two."""
    if lo == -1 and hi == -1:
        return None
    return lo & 0xFFFFFFFF


def selected_items(tables):
    """IDs of weapons and armor that exist in ItemSparse and Item and can be equipped."""
    out = []
    for iid, sp in tables.sparse.items():
        it = tables.item.get(iid)
        if not it or _i(it["ClassID"]) not in (2, 4):
            continue
        if _i(sp["InventoryType"]) not in EQUIP_INVENTORY_TYPES:
            continue
        if not 1 <= _i(sp["OverallQualityID"]) <= 5:
            continue
        name = (sp["Display_lang"] or "").strip()
        if not name or _BAD_NAME.search(name):
            continue
        out.append(iid)
    return sorted(out)


def _stat_budget(tables, sp, inv, quality):
    col = QUALITY_COLUMN.get(quality, "Good")
    row = tables.rpp.get(_i(sp["ItemLevel"]))
    if row is None or inv not in SLOT_INDEX:
        return None
    return _i(row["%s_%d" % (col, SLOT_INDEX[inv])])


def weapon_damage(tables, sp, it):
    """Return [min, max, speed, dps] or None."""
    inv = _i(sp["InventoryType"])
    sub = _i(it["SubclassID"])
    quality = _i(sp["OverallQualityID"])
    delay = _i(sp["ItemDelay"])
    if delay <= 0 or quality > 5:
        return None
    caster = bool(_i(sp["Flags_1"]) & 0x200000)
    if inv == 17:
        key = "2hc" if caster else "2h"
    elif inv in (13, 21, 22):
        key = "1hc" if caster else "1h"
    elif inv in (15, 26, 25, 28):
        key = "wand" if sub == 19 else ("thrown" if sub == 16 else "ranged")
    else:
        return None
    row = tables.dmg[key].get(_i(sp["ItemLevel"]))
    if row is None:
        return None
    dps = _f(row["Quality_%d" % quality])
    var = _f(sp["DmgVariance"])
    avg = dps * delay / 1000.0
    lo = int(math.floor(avg * (1.0 - var * 0.5)))
    hi = _round_half_up(avg * (1.0 + var * 0.5))
    speed = delay / 1000.0
    # shown dps is derived from the rounded damage range, like the in-game tooltip
    return [lo, hi, round(speed, 2), round((lo + hi) / 2.0 / speed, 2)]


def armor_value(tables, sp, it):
    cls, sub = _i(it["ClassID"]), _i(it["SubclassID"])
    if cls != 4:
        return None
    ilvl = _i(sp["ItemLevel"])
    quality = _i(sp["OverallQualityID"])
    inv = _i(sp["InventoryType"])
    if sub == 6:  # shield
        row = tables.armor_shield.get(ilvl)
        return _round_half_up(_f(row["Quality_%d" % quality])) if row else None
    if sub not in (1, 2, 3, 4):
        return None
    total = tables.armor_total.get(ilvl)
    qual = tables.armor_quality.get(ilvl)
    loc = tables.armor_loc.get(5 if inv == 20 else inv)
    if not (total and qual and loc):
        return None
    col = ("Cloth", "Leather", "Mail", "Plate")[sub - 1]
    mod = _f(loc[("Cloth", "Leather", "Chain", "Plate")[sub - 1] + "modifier"])
    v = _f(qual["Qualitymod_%d" % quality]) * _f(total[col]) * mod
    return _round_half_up(v) if v > 0 else None


def _add(st, key, value):
    st[key] = st.get(key, 0) + value


def raw_stats(tables, sp, inv, quality):
    """Item budget stats from ItemSparse: returns (st, texts) where texts are unmapped stat texts."""
    st = {}
    skill = {}
    texts = []
    budget = _stat_budget(tables, sp, inv, quality)
    if budget is None:
        return st, skill, texts, False
    for i in range(10):
        stat = _i(sp["StatModifier_bonusStat_%d" % i])
        pct = _i(sp["StatPercentEditor_%d" % i])
        if stat == -1 or pct == 0:
            continue
        value = pct * budget / 10000.0
        iv = _round_half_up(value)
        if iv == 0:
            continue
        if stat in RATING_PER_PERCENT:
            key, per = RATING_PER_PERCENT[stat]
            _add(st, key, round(iv / per, 2))
        elif stat == STAT_SPELL_DAMAGE:
            for k in SCHOOL_KEYS:
                _add(st, k, iv)
        elif stat == STAT_ALL_RESIST:
            for k in RESIST_KEYS:
                _add(st, k, iv)
        elif stat in WEAPON_SKILL_STAT:
            sk = str(WEAPON_SKILL_STAT[stat])
            skill[sk] = skill.get(sk, 0) + iv
        elif stat in STAT_KEY:
            _add(st, STAT_KEY[stat], iv)
        elif stat in STAT_TEXT:
            texts.append((stat, iv))
    return st, skill, texts, True


def _effect_stats(tables, spell_id):
    """Translate an equip spell into st entries. Returns (st, skill) or None if not fully mappable."""
    effects = tables.spell_effects.get(spell_id, [])
    auras = [e for e in effects if _i(e["Effect"]) != 0 or _i(e["EffectAura"]) != 0]
    if not auras:
        return None
    st, skill = {}, {}
    has_heal = any(_i(e["EffectAura"]) == AURA_HEALING_DONE for e in auras)
    has_dmg = any(_i(e["EffectAura"]) == AURA_DAMAGE_DONE for e in auras)
    has_ap = any(_i(e["EffectAura"]) == AURA_AP for e in auras)
    for e in auras:
        if _i(e["Effect"]) != 6:
            return None
        aura = _i(e["EffectAura"])
        misc = _i(e["EffectMiscValue_0"])
        v = _f(e["EffectBasePointsF"])
        if v == 0:
            return None
        iv = int(v) if abs(v - round(v)) < 1e-9 else v
        if aura == AURA_DAMAGE_DONE:
            if misc == 126:
                if has_heal:
                    _add(st, "sp", iv)
                else:
                    for k in SCHOOL_KEYS:
                        _add(st, k, iv)
            else:
                keys = [k for bit, k in SCHOOL_BIT_KEY.items() if misc & bit]
                if not keys or misc & 1:
                    return None
                for k in keys:
                    _add(st, k, iv)
        elif aura == AURA_HEALING_DONE:
            if has_dmg:
                continue  # counted as sp together with the damage aura
            _add(st, "heal", iv)
        elif aura == AURA_AP:
            _add(st, "ap", iv)
        elif aura == AURA_RAP:
            if not has_ap:
                _add(st, "rap", iv)
        elif aura == AURA_POWER_REGEN and misc == 0:
            _add(st, "mp5", iv)
        elif aura == AURA_REGEN:
            _add(st, "hp5", iv)
        elif aura == AURA_CRIT:
            _add(st, "crit", iv)
        elif aura == AURA_HIT:
            _add(st, "hit", iv)
        elif aura == AURA_SPELL_HIT:
            _add(st, "shit", iv)
        elif aura == AURA_SPELL_CRIT:
            _add(st, "scrit", iv)
        elif aura == AURA_HEALTH:
            _add(st, "hp", iv)
        elif aura in (AURA_PARRY, AURA_DODGE, AURA_BLOCK, AURA_BLOCK_VALUE):
            _add(st, {AURA_PARRY: "parry", AURA_DODGE: "dodge", AURA_BLOCK: "block", AURA_BLOCK_VALUE: "bv"}[aura], iv)
        elif aura == AURA_SKILL and misc == SKILL_DEFENSE:
            _add(st, "def", iv)
        elif aura == AURA_STAT:
            if misc in MAIN_STAT_KEY:
                _add(st, MAIN_STAT_KEY[misc], iv)
            elif misc == -1:
                for k in MAIN_STAT_KEY.values():
                    _add(st, k, iv)
            else:
                return None
        elif aura == AURA_RESIST:
            if misc == 126:
                for k in RESIST_KEYS:
                    _add(st, k, iv)
            elif misc == 1:
                _add(st, "barmor", iv)
            elif misc in RESIST_BIT_KEY:
                _add(st, RESIST_BIT_KEY[misc], iv)
            else:
                return None
        elif aura == AURA_SKILL and misc in WEAPON_SKILL_LINES:
            skill[str(misc)] = skill.get(str(misc), 0) + int(iv)
        else:
            return None
    # one bonus for weapons and spells alike is stored like the Forever rating that covers both
    for both, spell_only in (("hit", "shit"), ("crit", "scrit")):
        if both in st and st.get(spell_only) == st[both]:
            del st[spell_only]
    return st, skill


def _fx_text(tables, spell_id):
    en = render_spell_text(tables, spell_id, "enUS")
    if not en:
        return None
    de = render_spell_text(tables, spell_id, "deDE")
    return en, de


TRIGGER_NAME = {0: "use", 1: "equip", 2: "proc"}

# Estimated damage per second from proc effects (item field "pd").
PROC_DEFAULT_PER_MIN = 2.0   # same assumption as GearQuest when the spell has no procs-per-minute row
PROC_DPS_MAX = 200           # anything above is not a plausible estimate and is dropped
EFFECT_SCHOOL_DAMAGE = 2
AURA_PERIODIC_DAMAGE = 3
_TRIGGER_EFFECT = {(64, 0), (6, 42), (6, 23)}  # (Effect, EffectAura): trigger spell, proc trigger, periodic trigger


def _spell_damage(tables, spell_id, follow=True):
    """Damage of one cast: direct school damage plus periodic damage (ticks = duration / period).
    The effect value is the mean (the table's Variance spreads it symmetrically). Heals, buffs and drains do not count.
    A triggered spell is followed one step."""
    total = 0.0
    for e in tables.spell_effects.get(spell_id, []):
        eff, aura = _i(e.get("Effect")), _i(e.get("EffectAura"))
        if eff == EFFECT_SCHOOL_DAMAGE:
            total += abs(_f(e.get("EffectBasePointsF")))
        elif aura == AURA_PERIODIC_DAMAGE:
            period, dur = _f(e.get("EffectAuraPeriod")), tables.spell_duration.get(spell_id, 0)
            if period > 0 and dur > 0:
                total += abs(_f(e.get("EffectBasePointsF"))) * (dur / period)
        elif follow and (eff, aura) in _TRIGGER_EFFECT and _i(e.get("EffectTriggerSpell")):
            total += _spell_damage(tables, _i(e["EffectTriggerSpell"]), False)
    return total


def _proc_rate(tables, spell_id):
    """Casts per minute: the procs-per-minute row of the spell (or of the spell it triggers), else the default."""
    spells = [spell_id] + [_i(e["EffectTriggerSpell"]) for e in tables.spell_effects.get(spell_id, [])
                           if (_i(e.get("Effect")), _i(e.get("EffectAura"))) in _TRIGGER_EFFECT and _i(e.get("EffectTriggerSpell"))]
    for sid in spells:
        ao = tables.aura_options.get(sid)
        rate = tables.ppm.get(_i(ao.get("SpellProcsPerMinuteID"))) if ao else None
        if rate:
            return rate
    return PROC_DEFAULT_PER_MIN


def proc_dps(tables, spell_id):
    """Estimated damage per second of a proc spell, or None when it does no damage."""
    dmg = _spell_damage(tables, spell_id)
    if dmg <= 0:
        return None
    pd = round(dmg * _proc_rate(tables, spell_id) / 60.0, 2)
    return pd if 0 < pd < PROC_DPS_MAX else None


def compute_item(tables, iid):
    sp = tables.sparse[iid]
    it = tables.item[iid]
    inv = _i(sp["InventoryType"])
    quality = _i(sp["OverallQualityID"])
    out = {"n": sp["Display_lang"].strip()}
    de = (tables.sparse_de.get(iid) or {}).get("Display_lang", "").strip()
    if de and de != out["n"]:
        out["de"] = de
    out["q"] = quality
    out["il"] = _i(sp["ItemLevel"])
    out["rl"] = _i(sp["RequiredLevel"])
    out["s"] = inv
    out["c"] = _i(it["ClassID"])
    out["k"] = _i(it["SubclassID"])
    cmask = _i(sp["AllowableClass"])
    if not class_unrestricted(cmask):
        out["cl"] = cmask
    rm = race_mask(_i(sp["AllowableRace_0"]), _i(sp["AllowableRace_1"]))
    if rm:
        out["ra"] = rm
    if _i(sp["Bonding"]):
        out["b"] = _i(sp["Bonding"])
    if _i(sp["MaxCount"]) == 1:
        out["u"] = 1
    if _i(sp["ItemSet"]):
        out["set"] = _i(sp["ItemSet"])
    ar = armor_value(tables, sp, it)
    if ar:
        out["ar"] = ar
    if _i(it["ClassID"]) == 2:
        d = weapon_damage(tables, sp, it)
        if d:
            out["d"] = d
    st, skill, stat_texts, ok = raw_stats(tables, sp, inv, quality)
    fx = []
    for stat, v in stat_texts:
        en, de_t = STAT_TEXT[stat]
        fx.append({"t": "equip", "de": de_t.format(v=v), "en": en.format(v=v)})
    seen = set()
    pd = 0.0
    for e in tables.item_effects.get(iid, []):
        trig = _i(e["TriggerType"])
        if trig not in TRIGGER_NAME:
            continue
        spell = _i(e["SpellID"])
        if spell in seen:
            continue
        seen.add(spell)
        if trig == 2:
            pd += proc_dps(tables, spell) or 0.0
        if trig == 1:
            mapped = _effect_stats(tables, spell)
            if mapped:
                est, esk = mapped
                for k, v in est.items():
                    _add(st, k, v)
                for k, v in esk.items():
                    skill[k] = skill.get(k, 0) + v
                continue
        txt = _fx_text(tables, spell)
        if txt:
            item = {"t": TRIGGER_NAME[trig], "en": txt[0]}
            if txt[1]:
                item["de"] = txt[1]
            fx.append(item)
    for k in list(st):
        v = st[k]
        if isinstance(v, float):
            v = round(v, 2)
            st[k] = int(v) if v == int(v) else v
        if v == 0:
            del st[k]
    if skill:
        st["wskill"] = {k: skill[k] for k in sorted(skill, key=int)}
    if st:
        out["st"] = {k: st[k] for k in sorted(st)}
    if fx:
        out["fx"] = [{k: f[k] for k in ("t", "de", "en") if k in f} for f in fx]
    if 0 < pd < PROC_DPS_MAX:
        out["pd"] = round(pd, 2)
    return out, ok


def icon_of(tables, iid):
    """File id of the item icon, or None."""
    icon = _i((tables.item.get(iid) or {}).get("IconFileDataID"))
    return icon or tables.look_icon.get(iid) or None


def build_items(tables):
    """Return (items, issues). items maps item id -> dict."""
    items = {}
    no_budget = 0
    for iid in selected_items(tables):
        out, ok = compute_item(tables, iid)
        if not ok:
            no_budget += 1
        items[iid] = out
    return items, {"noBudget": no_budget}


def build_sets(tables, items):
    sets = {}
    for sid in sorted({i["set"] for i in items.values() if "set" in i}):
        row = tables.itemset.get(sid)
        if not row:
            continue
        members = [_i(row["ItemID_%d" % k]) for k in range(17)]
        members = sorted({m for m in members if m in items})
        entry = {"n": row["Name_lang"], "items": members}
        de = (tables.itemset_de.get(sid) or {}).get("Name_lang")
        if de:
            entry["de"] = de
        sets[sid] = entry
    return sets


# ---- estimated items (Classic data from vmangos item_template) ----------------
#
# ItemSparse does not contain every item. For equippable items that exist in
# Item.csv but not in ItemSparse, the values of the Classic item template are
# used and the item is marked with "e": 1.

VM_STAT_KEY = {0: "mana", 1: "hp", 3: "agi", 4: "str", 5: "int", 6: "spi", 7: "sta"}
VM_RESIST_KEY = {"fire_res": "r_fire", "frost_res": "r_frost", "nature_res": "r_nature",
                 "shadow_res": "r_shadow", "arcane_res": "r_arcane"}


def load_vm_items(conn):
    """Newest patch row per item entry (rows are ordered, later patches override)."""
    rows = {}
    for r in conn.execute("SELECT * FROM item_template ORDER BY entry, patch"):
        rows[r["entry"]] = r
    de = {}
    for r in conn.execute("SELECT entry, name_loc3 FROM locales_item"):
        if r["name_loc3"]:
            de[r["entry"]] = r["name_loc3"]
    return rows, de


def estimated_items(tables, vm_rows):
    out = []
    for iid, it in tables.item.items():
        if iid in tables.sparse or _i(it["ClassID"]) not in (2, 4):
            continue
        v = vm_rows.get(iid)
        if v is None:
            continue
        if v["class"] not in (2, 4) or v["inventory_type"] not in EQUIP_INVENTORY_TYPES:
            continue
        if not 1 <= v["quality"] <= 5:
            continue
        name = (v["name"] or "").strip()
        if not name or _BAD_NAME.search(name):
            continue
        out.append(iid)
    return sorted(out)


def compute_item_vm(tables, v, de_name):
    out = {"n": v["name"].strip()}
    if de_name and de_name.strip() != out["n"]:
        out["de"] = de_name.strip()
    out["q"] = v["quality"]
    out["il"] = v["item_level"]
    out["rl"] = v["required_level"]
    out["s"] = v["inventory_type"]
    out["c"] = v["class"]
    out["k"] = v["subclass"]
    if not class_unrestricted(v["allowable_class"]):
        out["cl"] = v["allowable_class"]
    if v["allowable_race"] not in (-1, 0) and (v["allowable_race"] & 0xFF) != 0xFF:
        out["ra"] = v["allowable_race"] & 0xFFFFFFFF
    if v["bonding"]:
        out["b"] = v["bonding"]
    if v["max_count"] == 1:
        out["u"] = 1
    if v["set_id"]:
        out["set"] = v["set_id"]
    st, skill, fx = {}, {}, []
    armor = v["armor"] or 0
    if armor:
        if v["class"] == 4 and v["subclass"] in (1, 2, 3, 4, 6):
            out["ar"] = armor
        else:
            st["barmor"] = armor
    if v["class"] == 2 and v["delay"] and v["dmg_max1"]:
        speed = v["delay"] / 1000.0
        lo, hi = int(round(v["dmg_min1"])), int(round(v["dmg_max1"]))
        out["d"] = [lo, hi, round(speed, 2), round((lo + hi) / 2.0 / speed, 2)]
    for n in range(1, 11):
        t, val = v["stat_type%d" % n], v["stat_value%d" % n]
        if val and t in VM_STAT_KEY:
            _add(st, VM_STAT_KEY[t], val)
    for col, key in VM_RESIST_KEY.items():
        if v[col]:
            _add(st, key, v[col])
    if v["holy_res"]:
        en, de = STAT_TEXT[53]
        fx.append({"t": "equip", "de": de.format(v=v["holy_res"]), "en": en.format(v=v["holy_res"])})
    if v["block"]:
        _add(st, "bv", v["block"])
    seen = set()
    for n in range(1, 6):
        spell, trig = v["spellid_%d" % n], v["spelltrigger_%d" % n]
        if not spell or spell in seen or trig not in TRIGGER_NAME:
            continue
        seen.add(spell)
        if trig == 1:
            mapped = _effect_stats(tables, spell)
            if mapped:
                for k, val in mapped[0].items():
                    _add(st, k, val)
                for k, val in mapped[1].items():
                    skill[k] = skill.get(k, 0) + val
                continue
        txt = _fx_text(tables, spell)
        if txt:
            item = {"t": TRIGGER_NAME[trig], "en": txt[0]}
            if txt[1]:
                item["de"] = txt[1]
            fx.append(item)
    for k in list(st):
        val = st[k]
        if isinstance(val, float):
            val = round(val, 2)
            st[k] = int(val) if val == int(val) else val
        if val == 0:
            del st[k]
    if skill:
        st["wskill"] = {k: skill[k] for k in sorted(skill, key=int)}
    if st:
        out["st"] = {k: st[k] for k in sorted(st)}
    if fx:
        out["fx"] = [{k: f[k] for k in ("t", "de", "en") if k in f} for f in fx]
    out["e"] = 1
    return out
