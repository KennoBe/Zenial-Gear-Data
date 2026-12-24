import unittest

from pipeline import raidloot
from pipeline.fetch import FetchError

HYJAL = """
instanceroot(2981, {	-- Hyjal Summit (not a call)
	coord = { 89.0, 32.0, MAP.MOUNT_HYJAL },
	groups = {
		n(QUESTS, { q(99602, { description = "Kill (him", groups = { i(294110) } }) }),
		e(3337, {	-- Bandalar
			creatureID = 249790,
			groups = {
				i(278209),	-- Bandalar's Grasp
				--i(1),
				i(18202, { crs = { 5 }, groups = { i(2) } }),
			},
		}),
		n(ZONE_DROPS, { i(279513) }),
		--[[
		e(3337, { i(3) }),
		]]--
	},
});
"""


def rows(*entries):
    return [{"ID": str(i), "MapID": str(m), "Name_lang": n} for i, m, n in entries]


class ParseTest(unittest.TestCase):
    def test_items_count_for_the_call_around_them(self):
        found = raidloot.parse(HYJAL)
        self.assertEqual(found[("e", 3337)], {278209, 18202})
        self.assertEqual(found[("q", 99602)], {294110})
        self.assertEqual(found[("i", 18202)], {2})
        self.assertEqual(found[("n", 0)], {279513})


class LoadTest(unittest.TestCase):
    def test_boss_record_and_drops(self):
        drops, npcs = raidloot.load({2981: HYJAL}, rows((3337, 2981, "Bandalar, Summit Guardian")),
                                    rows((3337, 2981, "Bandalar, Hüter des Gipfels")))
        self.assertEqual(npcs, {249790: {"n": "Bandalar, Summit Guardian", "de": "Bandalar, Hüter des Gipfels",
                                         "r": 3, "i": 2981}})
        self.assertEqual(drops, {278209: {249790}, 18202: {249790}})

    def test_two_npcs_and_the_chest_of_a_boss(self):
        text = "n(259905, { i(1) }), n(259906, { i(2) }), o(651023, { i(3) }), n(259867, { i(3) })"
        drops, npcs = raidloot.load({3052: text}, rows((3485, 3052, "Torment of the Sayaad"),
                                                       (3490, 3052, "Sonya Darkhallow"), (3491, 3052, "Chillhowl")), [])
        self.assertEqual(drops, {1: {259905}, 2: {259905}, 3: {259912, 259867}})
        self.assertNotIn("de", npcs[259912])

    def test_a_boss_without_loot_is_an_error(self):
        with self.assertRaises(FetchError):
            raidloot.load({2981: "e(9, { i(1) })"}, rows((3337, 2981, "Bandalar")), [])

    def test_tier_pieces_name_the_boss_of_their_token(self):
        drops = {279024: {250079}, 279025: {250079}}
        items = {1: {"set": 2098, "cl": 128, "s": 20}, 2: {"set": 2098, "cl": 128, "s": 1}, 3: {"set": 2098, "cl": 128, "s": 7},
                 4: {"set": 2097, "cl": 128, "s": 5}, 5: {"set": 2099, "cl": 8, "s": 5},
                 6: {"set": 2098, "cl": 128, "s": 5}}
        sets = {2097: {"items": [4]}, 2098: {"items": [1, 2, 3]}, 2099: {"items": [5]}}  # 6 is crafted
        sparse = {279024: {"AllowableClass": "1156"}, 279025: {"AllowableClass": "18"}, 279031: {"AllowableClass": "1156"}}
        raidloot.add_tier_pieces(drops, items, sparse, sets)
        self.assertEqual({i: drops.get(i) for i in items}, {1: {250079}, 2: {10184}, 3: None, 4: None, 5: None, 6: None})

    def test_every_boss_npc_is_used_once(self):
        npcs = [npc for npc, _callers in raidloot.BOSSES.values()]
        self.assertEqual((len(npcs), len(set(npcs))), (22, 22))


if __name__ == "__main__":
    unittest.main()
