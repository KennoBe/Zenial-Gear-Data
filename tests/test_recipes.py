import collections
import os
import sqlite3
import unittest
from types import SimpleNamespace

from pipeline import build as B, recipes as R, sources as S, validate as V


def eff(spell, effect=0, item=0, trigger=0):
    return {"SpellID": str(spell), "Effect": str(effect), "EffectItemType": str(item), "EffectTriggerSpell": str(trigger)}


def tables(**kw):
    spell_effects = collections.defaultdict(list)
    for e in kw.get("effects", []):
        spell_effects[int(e["SpellID"])].append(e)
    item_effects = collections.defaultdict(list)
    for iid, rows in kw.get("item_effects", {}).items():
        item_effects[iid] = rows
    sparse = {i: {"Display_lang": n, "RequiredSkillRank": str(rk), "OverallQualityID": "1"}
              for i, (n, rk) in kw.get("sparse", {}).items()}
    item = {i: {"ClassID": str(c), "IconFileDataID": str(kw.get("icons", {}).get(i, 0))} for i, c in kw.get("item", {}).items()}
    return SimpleNamespace(spell_effects=spell_effects, item_effects=item_effects, sparse=sparse, item=item,
                           look_icon=kw.get("look", {}), spell_icon=kw.get("spell_icon", {}))


def sla(row_id, spell, sk, lv=1, acquire=0, high=100, low=0):
    return {"ID": str(row_id), "Spell": str(spell), "SkillLine": str(sk), "MinSkillLineRank": str(lv),
            "AcquireMethod": str(acquire), "TrivialSkillLineRankHigh": str(high), "TrivialSkillLineRankLow": str(low)}


class AbilityTest(unittest.TestCase):
    def test_only_professions_first_row_wins_auto_flag(self):
        ab = R.profession_abilities([sla(2, 10, 171, 50), sla(1, 10, 164, 1), sla(3, 11, 171, 1, 2), sla(4, 12, 999)])
        self.assertEqual(ab[10], {"sk": 171, "lv": 50, "lo": 0, "hi": 100, "auto": False})
        self.assertTrue(ab[11]["auto"])
        self.assertNotIn(12, ab)

    def test_teaches_map(self):
        got = R.teaches_map({5: [eff(5, 36, trigger=77)], 6: [eff(6, 24, item=3)]})
        self.assertEqual(got, {5: 77})


class RecipeItemTest(unittest.TestCase):
    def setUp(self):
        self.ab = R.profession_abilities([sla(1, 100, 171, 215)])
        self.teaches = {50: 100}

    def test_item_to_spell_via_learn_spell(self):
        t = tables(item={1: 9}, sparse={1: ("Recipe: Elixir", 215)},
                   item_effects={1: [{"TriggerType": "6", "SpellID": "50"}]})
        got = R.recipe_items(t, self.ab, self.teaches)
        self.assertEqual(got, {1: {"sp": 100, "sk": 171, "rk": 215}})

    def test_spell_direct_and_wrong_class_or_placeholder_or_trigger(self):
        t = tables(item={1: 9, 2: 2, 3: 9, 4: 9}, sparse={1: ("A", 1), 2: ("B", 1), 3: ("Test Recipe", 1), 4: ("D", 1)},
                   item_effects={1: [{"TriggerType": "6", "SpellID": "100"}], 2: [{"TriggerType": "6", "SpellID": "100"}],
                                 3: [{"TriggerType": "6", "SpellID": "100"}], 4: [{"TriggerType": "0", "SpellID": "100"}]})
        got = R.recipe_items(t, self.ab, self.teaches)
        self.assertEqual(sorted(got), [1])
        self.assertEqual(got[1]["rk"], 1)

    def test_vmangos_fallback_without_item_effect(self):
        t = tables(item={7: 9}, sparse={7: ("Recipe", 0)})
        vm = {7: {"spellid_1": 50, "spellid_2": 0, "required_skill_rank": 120}}
        self.assertEqual(R.recipe_items(t, self.ab, self.teaches, vm), {7: {"sp": 100, "sk": 171, "rk": 120}})


class CraftingSpellTest(unittest.TestCase):
    def test_addon_rule(self):
        # same rule as the addon generator: thresholds, spell name, enchantment or an existing created item
        rows = [sla(1, 1, 171), sla(2, 2, 171), sla(3, 3, 333), sla(4, 4, 171), sla(5, 5, 171, high=0),
                sla(6, 6, 171), sla(7, 7, 333), sla(8, 8, 171)]
        ab = R.profession_abilities(rows)
        t = tables(effects=[eff(1, 24, item=10), eff(2, 24, item=999), eff(3, 53), eff(4, 24, item=10), eff(5, 24, item=10),
                            eff(6, 24, item=11), eff(7, 92), eff(8, 24, item=12)],
                   sparse={10: ("Potion", 0), 11: ("Test Potion", 0)}, item={12: 0})
        names = {1: "Potion", 2: "X", 3: "Enchant Boots", 4: "Test Potion", 5: "Late", 6: "Fine", 7: "Enchant Gloves", 8: "No sparse"}
        got = R.crafting_spells(t, ab, names, {1: "Trank"}, {1: 150})
        # 2 creates an unknown item, 4 is a placeholder name, 5 has no thresholds, 6 creates a placeholder item
        self.assertEqual(sorted(got), [1, 3, 7, 8])
        self.assertEqual((got[1]["lv"], got[1]["de"], got[1]["it"], got[1]["n"]), (150, "Trank", 10, "Potion"))
        self.assertEqual((got[3]["it"], got[7]["it"]), (0, 0))
        self.assertEqual(got[8]["it"], 12)  # an item only known to Item counts

    def test_spell_without_name_is_dropped(self):
        ab = R.profession_abilities([sla(1, 1, 171)])
        t = tables(effects=[eff(1, 24, item=10)], sparse={10: ("Potion", 0)})
        self.assertEqual(R.crafting_spells(t, ab, {}, {}), {})

    def test_level_falls_back_to_game_table_only_above_one(self):
        ab = R.profession_abilities([sla(1, 1, 171, 75), sla(2, 2, 171, 1)])
        t = tables(effects=[eff(1, 24, item=10), eff(2, 24, item=10)], sparse={10: ("Potion", 0)})
        got = R.crafting_spells(t, ab, {1: "A", 2: "B"}, {})
        self.assertEqual((got[1]["lv"], got[2]["lv"]), (75, 0))


class MaterialsTest(unittest.TestCase):
    def test_reagents_count_slot_and_materials(self):
        rg = {"SpellID": "1"}
        for i in range(8):
            rg["Reagent_%d" % i], rg["ReagentCount_%d" % i] = {0: ("20", "2"), 1: ("21", "1")}.get(i, ("0", "0"))
        self.assertEqual(R.reagents([rg]), {1: [[20, 2], [21, 1]]})
        eq = [{"SpellID": str(s), "EquippedItemClass": str(c), "EquippedItemInvTypes": str(t), "EquippedItemSubclass": str(sub)}
              for s, c, t, sub in ((1, 2, 0, 1378), (2, 2, 0, 189939), (3, 4, 1048608, 31), (4, 4, 0, 64), (5, 4, 512, 30), (6, -1, 0, 0))]
        self.assertEqual(R.enchant_slots(eq), {1: 17, 2: 13, 3: 5, 4: 14, 5: 9})
        made = dict(eff(1, 24, item=10), EffectBasePointsF="5")
        t = tables(effects=[made, eff(2, 53)], sparse={20: ("Cloth", 0), 10: ("Bag", 0)}, item={20: 7, 21: 7, 10: 4}, icons={20: 7, 21: 8})
        t.sparse[10]["RequiredLevel"] = "8"
        recipes = {1: {"n": "A", "it": 10}, 2: {"n": "B"}}
        got = R.add_materials(recipes, t, {1: [[20, 2], [21, 1]]}, {2: 9}, lambda i: 100 if i == 20 else None)
        self.assertEqual(recipes, {1: {"n": "A", "it": 10, "rg": [[20, 2], [21, 1]], "nu": 5, "c": 4, "k": 0, "rl": 8}, 2: {"n": "B", "sl": 9}})
        self.assertEqual(got, {20: {"n": "Cloth", "q": 1, "ic": 7, "vp": 100}, 21: {"ic": 8}})


class IconQualityTest(unittest.TestCase):
    def test_icon_quality_and_colour_steps(self):
        ab = R.profession_abilities([sla(1, 1, 171, 50, high=125, low=100), sla(2, 2, 333, 1, high=60),
                                     sla(3, 3, 171, 1, high=50, low=40), sla(4, 4, 171, 1, high=50)])
        t = tables(effects=[eff(1, 24, item=10), eff(2, 53), eff(3, 24, item=11), eff(4, 24, item=12)],
                   sparse={10: ("Potion", 0), 11: ("Elixir", 0), 12: ("Salve", 0)},
                   item={10: 2, 11: 2, 12: 2}, icons={10: 777}, look={11: 888}, spell_icon={2: 555, 4: 444})
        t.sparse[10]["OverallQualityID"] = "3"
        got = R.crafting_spells(t, ab, {1: "Potion", 2: "Enchant Boots", 3: "Elixir", 4: "Salve"}, {})
        self.assertEqual((got[1]["ic"], got[1]["q"], got[1]["y"], got[1]["g"]), (777, 3, 100, 125))
        self.assertEqual(got[2]["ic"], 555)  # enchantment: the spell's icon
        self.assertNotIn("q", got[2])
        self.assertNotIn("y", got[2])  # no yellow step in the table
        self.assertEqual(got[2]["g"], 60)
        self.assertEqual(got[3]["ic"], 888)  # icon from the item appearance
        self.assertEqual(got[4]["ic"], 444)  # item without an icon: the spell's icon

    def test_assemble_copies_new_fields_only_when_set(self):
        spells = {1: {"n": "A", "sk": 171, "it": 10, "lv": 0, "auto": False, "ic": 7, "q": 2, "y": 5, "g": 9},
                  2: {"n": "B", "sk": 171, "it": 0, "lv": 0, "auto": False}}
        recipes, _ = R.assemble(spells, {}, {}, {}, {})
        self.assertEqual((recipes[1]["ic"], recipes[1]["q"], recipes[1]["y"], recipes[1]["g"]), (7, 2, 5, 9))
        self.assertEqual(recipes[2], {"n": "B", "sk": 171})

    def test_skill_icons(self):
        rows = [{"ID": "171", "SpellIconFileID": "136240", "SpellBookSpellID": "0"},
                {"ID": "164", "SpellIconFileID": "0", "SpellBookSpellID": "9"},
                {"ID": "185", "SpellIconFileID": "0", "SpellBookSpellID": "0"},
                {"ID": "6", "SpellIconFileID": "135846", "SpellBookSpellID": "0"}]
        self.assertEqual(R.skill_icons(rows, {9: 321}), {171: 136240, 164: 321})


class TeacherTest(unittest.TestCase):
    def test_four_per_side_located_first(self):
        recs = {1: {"n": "a"}, 2: {"n": "b", "x": 1.0, "z": 1}, 3: {"n": "c", "f": "A", "i": 5}, 4: {"n": "[UNUSED] d"}}
        for n in range(10, 16):
            recs[n] = {"n": "h", "f": "H", "x": 1.0}
        got = R.pick_teachers(list(recs) + [99], recs.get)
        self.assertEqual(got, [2, 1, 3, 10, 11, 12, 13])

    def test_assemble_keeps_every_spell(self):
        spells = {1: {"n": "A", "sk": 171, "it": 10, "lv": 50, "auto": False},
                  2: {"n": "B", "sk": 171, "it": 0, "lv": 0, "auto": False},
                  3: {"n": "C", "de": "Cc", "sk": 171, "it": 11, "lv": 0, "auto": True}}
        ritems = {20: {"sp": 1, "sk": 171, "rk": 50}, 21: {"sp": 2, "sk": 171}, 22: {"sp": 2, "sk": 171}}
        recipes, out = R.assemble(spells, ritems, {20: [{"t": "vendor", "id": 9}]}, {3: [8]},
                                  {20: {"n": "R", "q": 1}, 21: {"n": "R2", "q": 1}})  # 22 has no name
        self.assertEqual(sorted(recipes), [1, 2, 3])
        self.assertEqual(recipes[1], {"n": "A", "sk": 171, "it": 10, "lv": 50, "ri": [20]})
        self.assertEqual(recipes[2], {"n": "B", "sk": 171, "ri": [21]})
        self.assertEqual(recipes[3], {"n": "C", "de": "Cc", "sk": 171, "it": 11, "au": 1, "tr": [8]})
        self.assertEqual(sorted(out), [20, 21])
        self.assertEqual(out[20], {"n": "R", "q": 1, "sk": 171, "rk": 50, "sp": 1, "src": [{"t": "vendor", "id": 9}]})
        self.assertNotIn("src", out[21])


class TrainerTest(unittest.TestCase):
    def test_trainers_by_entry_and_template_and_learn_spell(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        cols = "entry INT, spell INT, build_min INT, build_max INT"
        conn.execute("CREATE TABLE npc_trainer (%s)" % cols)
        conn.execute("CREATE TABLE npc_trainer_template (%s)" % cols)
        conn.executemany("INSERT INTO npc_trainer VALUES (?,?,?,?)", [(100, 7, 0, 5875), (101, 7, 0, 4000)])
        conn.executemany("INSERT INTO npc_trainer_template VALUES (?,?,?,?)", [(900, 8, 0, 5875), (901, 7, 6000, 7000)])
        vm = object.__new__(S.VM)
        vm.creature_tpl = {200: {"trainer_id": 900}, 201: {"trainer_id": 900}, 202: {"trainer_id": 901}, 203: {"trainer_id": 0}}
        got = vm._trainers(conn, {8: 80})
        self.assertEqual(got[7], {100})  # 101 and 202 are not valid in the final build
        self.assertEqual(got[8], {200, 201})
        self.assertEqual(got[80], {200, 201})  # the spell behind the learn spell


class VendorPriceTest(unittest.TestCase):
    def test_only_items_a_vendor_sells(self):
        ritems = {1: {"src": [{"t": "quest", "id": 2}, {"t": "vendor", "id": 3}]}, 2: {"src": [{"t": "drop", "id": 3}]}, 3: {},
                  4: {"src": [{"t": "vendor", "id": 3}]}}
        R.add_vendor_prices(ritems, {1: 200, 2: 300, 3: 400, 4: 0}.get)
        self.assertEqual({i: r.get("vp") for i, r in ritems.items()}, {1: 200, 2: None, 3: None, 4: None})


def good():
    return {"schema": 1, "game": "x", "npcs": {"5": {"n": "T", "f": "A"}, "6": {"n": "V"}}, "objects": {}, "quests": {},
            "zones": {}, "instances": {}, "factions": {}, "skills": {"171": {"n": "Alchemy"}}, "sets": {}, "items": {},
            "recipes": {"100": {"n": "A", "sk": 171, "it": 10, "c": 0, "k": 1, "lv": 5, "au": 1, "ri": [20], "tr": [5]}},
            "ritems": {"20": {"n": "R", "q": 1, "sk": 171, "rk": 5, "sp": 100, "src": [{"t": "vendor", "id": 6}]}},
            "materials": {"30": {"n": "M", "vp": 4}}}


class ValidateTest(unittest.TestCase):
    def errors(self, d):
        rep = V.Report()
        V._check_recipes(d, rep)
        V._check_refs(d, rep)
        return rep.errors

    def test_good(self):
        self.assertEqual(self.errors(good()), [])

    def test_bad_cases(self):
        def mut(f):
            d = good()
            f(d)
            return self.errors(d)
        d = good()
        d["recipes"]["100"].update(ic=5, q=3, y=10, g=20)
        d["skills"]["171"]["ic"] = 9
        self.assertEqual(self.errors(d), [])
        self.assertEqual(mut(lambda d: d["recipes"]["100"].update(rg=[[30, 2]], nu=5)), [])
        for bad in ({"rg": []}, {"rg": [[31, 1]]}, {"rg": [[30, 0]]}, {"rg": [30]}, {"nu": 0}):
            self.assertTrue(mut(lambda d: d["recipes"]["100"].update(bad)), bad)
        self.assertTrue(mut(lambda d: d["materials"]["30"].update(vp=0)))
        self.assertEqual(mut(lambda d: d["ritems"]["20"].update(vp=200)), [])
        self.assertTrue(mut(lambda d: d["ritems"]["20"].update(vp=0)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(ic=0)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(ic="x")))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(q=8)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(y=30, g=20)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(y=3, g=4)) == [])  # lv above y is only a note
        self.assertTrue(mut(lambda d: d["skills"]["171"].update(ic=0)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(zz=1)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(sk=999)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(au=2)))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(tr=[77])))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(ri=[21])))
        self.assertTrue(mut(lambda d: d["recipes"]["100"].update(ri=[])))
        self.assertTrue(mut(lambda d: d["ritems"]["20"].update(sp=101)))
        self.assertTrue(mut(lambda d: d["ritems"]["20"].update(src=[{"t": "vendor", "id": 77}])))
        self.assertTrue(mut(lambda d: d["ritems"]["20"].update(src=[{"t": "nope"}])))
        self.assertTrue(mut(lambda d: d["ritems"]["20"].pop("q")))
        self.assertTrue(mut(lambda d: d["items"].update({"20": {"n": "x"}})))  # recipe items never go into items
        self.assertTrue(mut(lambda d: d["npcs"].update({"7": {"n": "x", "f": "A"}, "8": {"n": "x", "f": "A"}, "9": {"n": "x", "f": "A"}, "10": {"n": "x", "f": "A"}}) or d["recipes"]["100"].update(tr=[5, 7, 8, 9, 10])))

    def test_regression_check_only_with_old_counters(self):
        old = {"items": 100, "withSource": 100}
        m = {"counts": {"items": 100, "withSource": 100, "recipes": 10, "ritems": 5}}
        orig = V._committed_counts
        try:
            V._committed_counts = lambda: old
            rep = V.Report()
            V._check_regression(m, rep)
            self.assertEqual(rep.errors, [])
            V._committed_counts = lambda: dict(old, recipes=100, ritems=5)
            rep = V.Report()
            V._check_regression(m, rep)
            self.assertEqual(len(rep.errors), 1)
        finally:
            V._committed_counts = orig


class GermanTest(unittest.TestCase):
    def test_carry_german_from_previous_build(self):
        new = {1: {"n": "Sword"}, 2: {"n": "Axe", "de": "Axt"}, 3: {"n": "Renamed"}, 4: {"n": "Same"}, 5: {"n": "New"}}
        old = {"1": {"n": "Sword", "de": "Schwert"}, "2": {"n": "Axe", "de": "Alt"}, "3": {"n": "Old name", "de": "Altname"},
               "4": {"n": "Same"}}
        self.assertEqual(B.carry_german(new, old), 1)
        self.assertEqual(new[1]["de"], "Schwert")
        self.assertEqual(new[2]["de"], "Axt")  # a name the build has is kept
        self.assertNotIn("de", new[3])  # the English name changed
        self.assertNotIn("de", new[4])
        self.assertNotIn("de", new[5])

    def test_load_previous_missing_or_broken(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(B.load_previous(tmp), {})
            with open(os.path.join(tmp, "gear.json"), "w") as fh:
                fh.write("{broken")
            self.assertEqual(B.load_previous(tmp), {})

    def test_german_share_may_not_fall_by_more_than_five_percent(self):
        def data(n_with, n_total, section="items"):
            return {section: {str(i): ({"n": "x", "de": "y"} if i < n_with else {"n": "x"}) for i in range(n_total)}}
        old = {"items": data(100, 100)["items"], "recipes": data(50, 100)["recipes"] if False else data(50, 100, "recipes")["recipes"]}
        rep = V.Report()
        V._check_german(dict(old), old, rep)
        self.assertEqual(rep.errors, [])
        rep = V.Report()
        V._check_german({"items": data(96, 100)["items"], "recipes": old["recipes"]}, old, rep)
        self.assertEqual(rep.errors, [])  # 4 percent
        rep = V.Report()
        V._check_german({"items": data(54, 100)["items"], "recipes": data(40, 100, "recipes")["recipes"]}, old, rep)
        self.assertEqual(len(rep.errors), 2)
        # sections the committed data does not have are not compared; ritems appear later
        rep = V.Report()
        V._check_german({"items": old["items"], "ritems": data(0, 10, "ritems")["ritems"]}, old, rep)
        self.assertEqual(rep.errors, [])


if __name__ == "__main__":
    unittest.main()
