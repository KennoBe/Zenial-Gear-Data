import html
import json
import unittest

from pipeline import build as B
from pipeline import fetch as F
from pipeline import items as I


def page_html(rows, last=3):
    payload = {"component": "Hotfixes", "props": {"hotfixes": {"data": rows, "last_page": last}}}
    return '<div id="app" data-page="%s"></div>' % html.escape(json.dumps(payload), quote=True)


def row(rid, record, locale="enUS", table="ItemSparse", build=71427, status=1, data=None):
    return {"id": rid, "record_id": record, "locale": locale, "table_name": table, "build": build,
            "status": status, "data": data if data is not None else [record, "Name"]}


class HotfixPageTest(unittest.TestCase):
    def test_parse(self):
        hf = F.parse_hotfix_page(page_html([row(5, 1)]))
        self.assertEqual(hf["last_page"], 3)
        self.assertEqual(hf["data"][0]["record_id"], 1)

    def test_parse_rejects_other_pages(self):
        with self.assertRaises(F.FetchError):
            F.parse_hotfix_page("<html>nothing</html>")

    def test_collect_keeps_wanted_rows_and_newest(self):
        rows = {}
        data = [row(9, 1), row(8, 1), row(7, 2, locale="esES"), row(6, 3, table="Item"), row(5, 4, build=71346),
                row(4, 5, locale="deDE")]
        stop, top = F.collect_hotfix_rows(rows, data, "ItemSparse", 71427, 0)
        self.assertFalse(stop)
        self.assertEqual(top, 9)
        self.assertEqual(sorted(rows), ["deDE:5", "enUS:1"])
        self.assertEqual(rows["enUS:1"][0], 9)

    def test_collect_stops_at_known_rows(self):
        rows = {}
        stop, top = F.collect_hotfix_rows(rows, [row(12, 1), row(10, 2), row(9, 3)], "ItemSparse", 71427, 10)
        self.assertTrue(stop)
        self.assertEqual(top, 12)
        self.assertEqual(sorted(rows), ["enUS:1"])


class ApplyHotfixTest(unittest.TestCase):
    HEADER = ["ID", "Display_lang", "Stat_0", "Stat_1", "ItemLevel"]

    def test_flattens_in_column_order(self):
        table = {7: {"ID": "7", "Display_lang": "Old", "Stat_0": "1", "Stat_1": "2", "ItemLevel": "10"}}
        used = I.apply_hotfix_rows(table, self.HEADER, {7: [7, "New", [3, 4], 24], 8: [8, "Added", [5, -1], 30]})
        self.assertEqual(used, [7, 8])
        self.assertEqual(table[7], {"ID": "7", "Display_lang": "New", "Stat_0": "3", "Stat_1": "4", "ItemLevel": "24"})
        self.assertEqual(table[8]["Display_lang"], "Added")

    def test_skips_rows_that_do_not_fit(self):
        table = {}
        used = I.apply_hotfix_rows(table, self.HEADER, {1: [1, "Short", 24], 2: [3, "Wrong id", [1, 2], 5],
                                                        4: [4, {"x": 1}, [1, 2], 5]})
        self.assertEqual(used, [])
        self.assertEqual(table, {})


class HandItemsTest(unittest.TestCase):
    def hand(self):
        return {
            "items": {100: {"n": "New Axe", "q": 3, "src": [{"t": "quest", "id": 900}]},
                      200: {"n": "Known Staff", "src": [{"t": "quest", "id": 901}]},
                      300: {"n": "Sourced", "src": [{"t": "drop", "id": 50}]}},
            "quests": {900: {"n": "Q1", "s": ["n", 60]}, 901: {"n": "Q2"}, 999: {"n": "Unused", "s": ["n", 70]}},
            "npcs": {50: {"n": "Boss"}, 60: {"n": "Giver"}, 70: {"n": "Unused giver"}},
        }

    def test_merge_and_prune(self):
        items = {200: {"n": "Known Staff", "q": 3}, 300: {"n": "Sourced", "src": [{"t": "quest", "id": 1}]}}
        quests, npcs = {1: {"n": "Real"}}, {}
        keep = B.merge_hand_items(items, quests, npcs, self.hand())
        # missing in the sources: taken as it is
        self.assertEqual(items[100]["n"], "New Axe")
        # in the sources without a source: game values stay, the source is added
        self.assertEqual(items[200], {"n": "Known Staff", "q": 3, "src": [{"t": "quest", "id": 901}]})
        # in the sources with a source: the hand entry is dropped
        self.assertEqual(items[300]["src"], [{"t": "quest", "id": 1}])
        self.assertEqual(sorted(keep["items"]), [100, 200])
        self.assertEqual(sorted(keep["quests"]), [900, 901])
        # the giver of a kept hand quest stays, the boss of the dropped item and the unused giver go
        self.assertEqual(sorted(keep["npcs"]), [60])
        self.assertEqual(sorted(npcs), [60])
        self.assertEqual(sorted(quests), [1, 900, 901])

    def test_real_quest_wins(self):
        items, quests = {}, {900: {"n": "Real"}}
        B.merge_hand_items(items, quests, {}, self.hand())
        self.assertEqual(quests[900], {"n": "Real"})


if __name__ == "__main__":
    unittest.main()
