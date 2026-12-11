import collections
import unittest

from pipeline import sources as S


def vm_with(creature=None, reference=None):
    vm = object.__new__(S.VM)
    vm.loot = {"creature_loot_template": creature or {}, "reference_loot_template": reference or {},
               "gameobject_loot_template": {}, "item_loot_template": {}}
    vm._loot_cache = {}
    return vm


# row: (item, chance, groupid, mincountOrRef, maxcount)
class LootTest(unittest.TestCase):
    def test_plain_chance_and_quest_items(self):
        vm = vm_with({1: [(10, 25.0, 0, 1, 1), (11, -80.0, 0, 1, 1)]})
        self.assertEqual(vm.loot_chances("creature_loot_template", 1), {10: 25.0})

    def test_group_zero_chance_shares_the_rest(self):
        vm = vm_with({1: [(10, 40.0, 1, 1, 1), (11, 0.0, 1, 1, 1), (12, 0.0, 1, 1, 1)]})
        got = vm.loot_chances("creature_loot_template", 1)
        self.assertAlmostEqual(got[10], 40.0)
        self.assertAlmostEqual(got[11], 30.0)
        self.assertAlmostEqual(got[12], 30.0)

    def test_reference_is_resolved(self):
        vm = vm_with({1: [(0, 10.0, 0, -5, 1)]}, {5: [(20, 50.0, 0, 1, 1)]})
        got = vm.loot_chances("creature_loot_template", 1)
        self.assertAlmostEqual(got[20], 5.0)

    def test_reference_cycle_terminates(self):
        vm = vm_with({1: [(0, 100.0, 0, -5, 1)]}, {5: [(0, 100.0, 0, -5, 1), (21, 10.0, 0, 1, 1)]})
        self.assertIn(21, vm.loot_chances("creature_loot_template", 1))


class MiscTest(unittest.TestCase):
    def test_faction_from_races(self):
        self.assertEqual(S.faction_from_races(1 | 4), "A")
        self.assertEqual(S.faction_from_races(2 | 128), "H")
        self.assertIsNone(S.faction_from_races(1 | 2))
        self.assertIsNone(S.faction_from_races(0))
        # unknown high bits are ignored
        self.assertEqual(S.faction_from_races((1 << 32) | 1), "A")
        self.assertIsNone(S.faction_from_races(1 << 33))


if __name__ == "__main__":
    unittest.main()
