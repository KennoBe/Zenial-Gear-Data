import collections
import unittest

from pipeline import items as I


def fake_tables():
    t = object.__new__(I.Tables)
    t.rpp = {78: {"Epic_2": "30", "Epic_0": "53", "Superior_3": "18", "Good_1": "24", "Epic_3": "23"}}
    t.dmg = {k: {} for k in ("1h", "1hc", "2h", "2hc", "ranged", "thrown", "wand")}
    t.dmg["2h"][21] = {"Quality_2": "13.82581520081"}
    t.armor_total = {18: {"Cloth": "198.19", "Leather": "464.66", "Mail": "1009.58", "Plate": "874.57"}}
    t.armor_quality = {18: {"Qualitymod_2": "1"}}
    t.armor_shield = {}
    t.armor_loc = {8: {"Clothmodifier": "0.11", "Leathermodifier": "0.11", "Chainmodifier": "0.11", "Platemodifier": "0.11"}}
    t.spell_effects = collections.defaultdict(list)
    t.spell_en, t.spell_de = {}, {}
    t.aura_options, t.spell_duration = {}, {}
    t.ppm = {}
    return t


def sparse(**kw):
    row = {"ItemLevel": "78", "OverallQualityID": "4", "InventoryType": "2", "ItemDelay": "0", "Flags_1": "0",
           "DmgVariance": "0"}
    for i in range(10):
        row["StatModifier_bonusStat_%d" % i] = "-1"
        row["StatPercentEditor_%d" % i] = "0"
    row.update(kw)
    return row


class StatFormulaTest(unittest.TestCase):
    def test_choker_of_the_fire_lord(self):
        sp = sparse(StatModifier_bonusStat_0="5", StatPercentEditor_0="2333",
                    StatModifier_bonusStat_1="7", StatPercentEditor_1="2333",
                    StatModifier_bonusStat_2="45", StatPercentEditor_2="11333")
        st, skill, texts, ok = I.raw_stats(fake_tables(), sp, 2, 4)
        self.assertTrue(ok)
        self.assertEqual(st, {"int": 7, "sta": 7, "sp": 34})

    def test_rating_becomes_percent(self):
        # head slot, epic: 53 points; 2640 / 10000 * 53 = 14 crit rating = 1 %
        sp = sparse(InventoryType="1", StatModifier_bonusStat_0="32", StatPercentEditor_0="2642",
                    StatModifier_bonusStat_1="31", StatPercentEditor_1="1887")
        st, _, _, _ = I.raw_stats(fake_tables(), sp, 1, 4)
        self.assertEqual(st, {"crit": 1.0, "hit": 1.0})

    def test_spell_damage_goes_to_all_schools(self):
        sp = sparse(StatModifier_bonusStat_0="42", StatPercentEditor_0="10000", ItemLevel="78")
        st, _, _, _ = I.raw_stats(fake_tables(), sp, 2, 4)
        self.assertEqual(set(st), set(I.SCHOOL_KEYS))
        self.assertEqual(set(st.values()), {30})

    def test_missing_item_level_has_no_budget(self):
        sp = sparse(ItemLevel="9999")
        self.assertFalse(I.raw_stats(fake_tables(), sp, 2, 4)[3])


class WeaponArmorTest(unittest.TestCase):
    def test_two_hand_damage(self):
        sp = sparse(ItemLevel="21", OverallQualityID="2", InventoryType="17", ItemDelay="3300", DmgVariance="0.6")
        d = I.weapon_damage(fake_tables(), sp, {"SubclassID": "1"})
        # 13.8258 dps * 3.3 s = 45.62 average, variance 0.6: min rounds down, max rounds to nearest
        self.assertEqual(d[:3], [31, 59, 3.3])
        self.assertAlmostEqual(d[3], 13.64, places=2)

    def test_leather_boots_armor(self):
        sp = sparse(ItemLevel="18", OverallQualityID="2", InventoryType="8")
        armor = I.armor_value(fake_tables(), sp, {"ClassID": "4", "SubclassID": "2"})
        self.assertEqual(armor, 51)


class FilterTest(unittest.TestCase):
    def test_placeholder_names_rejected_real_names_kept(self):
        bad = ["Test Sword", "Deprecated Old Belt", "Ring of Critical Testing", "OLDRecruit's Belt",
               "Monster - Axe", "Naxxramas Polearm [PH]", "ZZZZZ sword", "Charm Pouch (DND)"]
        good = ["Old Blanchy's Blanket", "Depleted Ritual Band", "Deputy Chain Coat", "Testament of Faith",
                "Thunderfury, Blessed Blade of the Windseeker"]
        for n in bad:
            self.assertTrue(I._BAD_NAME.search(n), n)
        for n in good:
            self.assertFalse(I._BAD_NAME.search(n), n)


class SpellTextTest(unittest.TestCase):
    def tables(self):
        t = fake_tables()
        t.spell_en = {1: "Increases attack power by $s1. Lasts $d.", 2: "Gives $s1 and ${$s1*2}% for $d.",
                      3: "Needs $@spellname1", 4: "Restores $s1 mana per 5 sec."}
        t.spell_de = {1: "Erhoeht die Angriffskraft um $s1."}
        eff = {"EffectBasePointsF": "-14", "EffectChainTargets": "0", "EffectAuraPeriod": "0"}
        for sid in (1, 2, 4):
            t.spell_effects[sid] = [dict(eff)]
        t.spell_duration = {1: 10000}
        return t

    def test_values(self):
        t = self.tables()
        self.assertEqual(I.render_spell_text(t, 1, "enUS"), "Increases attack power by 14. Lasts 10 sec.")
        self.assertEqual(I.render_spell_text(t, 4, "enUS"), "Restores 14 mana per 5 sec.")
        self.assertEqual(I.render_spell_text(t, 1, "deDE"), "Erhoeht die Angriffskraft um 14.")

    def test_unresolvable_is_dropped(self):
        t = self.tables()
        self.assertIsNone(I.render_spell_text(t, 2, "enUS"))  # no duration for spell 2
        self.assertIsNone(I.render_spell_text(t, 3, "enUS"))
        self.assertIsNone(I.render_spell_text(t, 99, "enUS"))

    def test_expression(self):
        t = self.tables()
        t.spell_duration[2] = 5000
        self.assertEqual(I.render_spell_text(t, 2, "enUS"), "Gives 14 and 28% for 5 sec.")

    def test_equip_aura_to_stats(self):
        t = fake_tables()
        t.spell_effects[10] = [{"Effect": "6", "EffectAura": "99", "EffectMiscValue_0": "0", "EffectBasePointsF": "14"},
                               {"Effect": "6", "EffectAura": "124", "EffectMiscValue_0": "0", "EffectBasePointsF": "14"}]
        t.spell_effects[11] = [{"Effect": "6", "EffectAura": "13", "EffectMiscValue_0": "126", "EffectBasePointsF": "8"},
                               {"Effect": "6", "EffectAura": "135", "EffectMiscValue_0": "126", "EffectBasePointsF": "8"}]
        t.spell_effects[12] = [{"Effect": "6", "EffectAura": "107", "EffectMiscValue_0": "1", "EffectBasePointsF": "3"}]
        self.assertEqual(I._effect_stats(t, 10), ({"ap": 14}, {}))
        self.assertEqual(I._effect_stats(t, 11), ({"sp": 8}, {}))
        self.assertIsNone(I._effect_stats(t, 12))  # not expressible as a stat


class ProcDpsTest(unittest.TestCase):
    def tables(self):
        t = fake_tables()
        # 1: direct damage 300 (school damage); 2: bleed 100 every 3 s for 15 s; 3: heal; 4 triggers 1; 5 buff
        t.spell_effects[1] = [{"Effect": "2", "EffectAura": "0", "EffectBasePointsF": "300"}]
        t.spell_effects[2] = [{"Effect": "6", "EffectAura": "3", "EffectBasePointsF": "100", "EffectAuraPeriod": "3000"}]
        t.spell_effects[3] = [{"Effect": "10", "EffectAura": "0", "EffectBasePointsF": "300"}]
        t.spell_effects[4] = [{"Effect": "6", "EffectAura": "42", "EffectBasePointsF": "0", "EffectTriggerSpell": "1"}]
        t.spell_effects[5] = [{"Effect": "6", "EffectAura": "99", "EffectMiscValue_0": "0", "EffectBasePointsF": "50"}]
        t.spell_duration = {2: 15000}
        return t

    def test_direct_damage_default_rate(self):
        self.assertEqual(I.proc_dps(self.tables(), 1), 10.0)  # 300 * 2 / 60

    def test_periodic_damage_default_rate(self):
        self.assertEqual(I.proc_dps(self.tables(), 2), 16.67)  # 5 ticks * 100 * 2 / 60

    def test_ppm_beats_default_rate(self):
        t = self.tables()
        t.aura_options[1] = {"SpellProcsPerMinuteID": "455", "ProcChance": "0"}
        t.ppm = {455: 6.0}
        self.assertEqual(I.proc_dps(t, 1), 30.0)  # 300 * 6 / 60
        t.aura_options[2] = {"SpellProcsPerMinuteID": "0", "ProcChance": "30"}
        self.assertEqual(I.proc_dps(t, 2), 16.67)  # a bare ProcChance is not converted

    def test_no_pd_without_damage(self):
        t = self.tables()
        self.assertIsNone(I.proc_dps(t, 3))  # heal
        self.assertIsNone(I.proc_dps(t, 5))  # buff
        self.assertIsNone(I.proc_dps(t, 99))

    def test_trigger_spell_chain(self):
        t = self.tables()
        self.assertEqual(I.proc_dps(t, 4), 10.0)
        t.aura_options[4] = {"SpellProcsPerMinuteID": "455", "ProcChance": "0"}
        t.ppm = {455: 3.0}
        self.assertEqual(I.proc_dps(t, 4), 15.0)

    def test_item_gets_pd_only_for_proc(self):
        t = self.tables()
        t.sparse = {7: sparse(Display_lang="Test", InventoryType="13", ItemLevel="78", RequiredLevel="60",
                             AllowableClass="-1", AllowableRace_0="-1", AllowableRace_1="-1", Bonding="0", MaxCount="0",
                             ItemSet="0")}
        t.sparse_de = {}
        t.item = {7: {"ClassID": "4", "SubclassID": "0"}}
        t.item_effects = {7: [{"TriggerType": "2", "SpellID": "2"}, {"TriggerType": "1", "SpellID": "5"}]}
        out, _ = I.compute_item(t, 7)
        self.assertEqual(out.get("pd"), 16.67)
        t.item_effects = {7: [{"TriggerType": "1", "SpellID": "5"}]}
        self.assertNotIn("pd", I.compute_item(t, 7)[0])


if __name__ == "__main__":
    unittest.main()
