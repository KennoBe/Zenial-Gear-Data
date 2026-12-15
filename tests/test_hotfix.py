import html
import json
import shutil
import tempfile
import unittest
from unittest import mock

from pipeline import fetch as F
from pipeline import items as I
from pipeline import sources as S


def page_html(rows, last=3):
    payload = {"component": "Hotfixes", "props": {"hotfixes": {"data": rows, "last_page": last}}}
    return '<div id="app" data-page="%s"></div>' % html.escape(json.dumps(payload), quote=True)


def row(rid, record, locale="enUS", table="ItemSparse", build=71427, status=1, data=None, push=0, at="t1"):
    return {"id": rid, "record_id": record, "locale": locale, "table_name": table, "build": build,
            "status": status, "data": data if data is not None else [record, "Name"], "push_id": push,
            "created_at": at, "region_id": 93}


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
        self.assertEqual(rows["enUS:1"][1], 9)

    def test_collect_newest_push_wins_over_row_id(self):
        rows = {}
        F.collect_hotfix_rows(rows, [row(3, 1, push=50, data=[1, "new"]), row(9, 1, push=40, data=[1, "old"])],
                              "ItemSparse", 71427, 0)
        self.assertEqual(rows["enUS:1"][3], [1, "new"])

    def test_other_block_only_for_whole_pages_of_unused_locales(self):
        self.assertEqual(F.other_block([row(2, 1, locale="esMX"), row(1, 2, locale="esMX")]), ("t1", "esMX", 93))
        self.assertIsNone(F.other_block([row(2, 1, locale="esMX"), row(1, 2, locale="deDE")]))
        self.assertIsNone(F.other_block([row(2, 1, locale="esMX"), row(1, 2, locale="esMX", at="t0")]))
        self.assertIsNone(F.other_block([row(2, 1), row(1, 2)]))

    def test_skip_block_finds_last_page_starting_in_the_block(self):
        for end in range(1, 40):
            first = lambda p: "x" if p <= end else "y"
            self.assertEqual(F.skip_block(first, 1, 40, "x"), end)

    def test_collect_stops_at_known_rows(self):
        rows = {}
        stop, top = F.collect_hotfix_rows(rows, [row(12, 1), row(10, 2), row(9, 3)], "ItemSparse", 71427, 10)
        self.assertTrue(stop)
        self.assertEqual(top, 12)
        self.assertEqual(sorted(rows), ["enUS:1"])


class FetchHotfixesTest(unittest.TestCase):
    """Paging with a time budget: a stopped reading goes on where it stopped, partial rows are never used."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [mock.patch.object(F, "CACHE", self.tmp), mock.patch.object(F.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()
        # three pages, newest first: ids 6..1 for records 1..6
        self.pages = {1: [row(6, 6), row(5, 5)], 2: [row(4, 4), row(3, 3)], 3: [row(2, 2), row(1, 1)]}
        self.calls = []

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_get(self, url, limit):
        page = int(url.rsplit("page=", 1)[1])
        self.calls.append(page)
        return page_html(self.pages[page], last=3).encode("utf-8")

    def test_budget_stops_and_resumes(self):
        clock = iter([0, 0, 0, 100, 100, 100, 100, 100])
        with mock.patch.object(F, "_get", self.fake_get), mock.patch.object(F.time, "monotonic", lambda: next(clock)):
            with self.assertRaises(F.HotfixesIncomplete):
                F.fetch_hotfixes("1.60.1.71427", budget=50)
        self.assertEqual(self.calls, [1, 2])
        with self.assertRaises(F.HotfixesIncomplete):
            F.read_hotfixes("1.60.1.71427", "ItemSparse")
        self.calls = []
        with mock.patch.object(F, "_get", self.fake_get):
            F.fetch_hotfixes("1.60.1.71427")
        self.assertEqual(self.calls, [3])
        self.assertEqual(sorted(F.read_hotfixes("1.60.1.71427", "ItemSparse")["enUS"]), [1, 2, 3, 4, 5, 6])

    def test_later_run_reads_only_new_rows(self):
        with mock.patch.object(F, "_get", self.fake_get):
            F.fetch_hotfixes("1.60.1.71427")
        self.pages = {1: [row(7, 7), row(6, 6)], 2: [row(5, 5), row(4, 4)], 3: [row(3, 3), row(2, 2)]}
        self.calls = []
        with mock.patch.object(F, "_get", self.fake_get):
            F.fetch_hotfixes("1.60.1.71427")
        self.assertEqual(self.calls, [1])
        self.assertIn(7, F.read_hotfixes("1.60.1.71427", "ItemSparse")["enUS"])

    def test_steps_over_imports_of_other_locales(self):
        es = [row(100 - i, 50 + i, locale="esMX", at="t2") for i in range(2)]
        self.pages = {p: es for p in range(1, 9)}
        self.pages[9] = [row(80, 60, locale="esMX", at="t2"), row(10, 1, at="t1")]
        self.pages[10] = [row(9, 2, at="t1"), row(8, 3, at="t1")]

        def fake_get(url, limit):
            page = int(url.rsplit("page=", 1)[1])
            self.calls.append(page)
            return page_html(self.pages[page], last=10).encode("utf-8")

        with mock.patch.object(F, "_get", fake_get):
            F.fetch_hotfixes("1.60.1.71427")
        # page 1 read, probes 2, 3, 5, 9, 10 find the end of the esMX import, then pages 9 and 10 are read
        self.assertEqual(self.calls, [1, 2, 3, 5, 9, 10, 9, 10])
        self.assertEqual(sorted(F.read_hotfixes("1.60.1.71427", "ItemSparse")["enUS"]), [1, 2, 3])

    def test_old_cache_format_is_read_again(self):
        F._write(F.hotfix_path("1.60.1.71427", "ItemSparse"),
                 json.dumps({"complete": True, "top": 6, "rows": {"enUS:1": [6, 1, [1, "x"]]}}).encode("utf-8"))
        with self.assertRaises(F.HotfixesIncomplete):
            F.read_hotfixes("1.60.1.71427", "ItemSparse")
        with mock.patch.object(F, "_get", self.fake_get):
            F.fetch_hotfixes("1.60.1.71427")
        self.assertEqual(self.calls, [1, 2, 3])
        self.assertEqual(sorted(F.read_hotfixes("1.60.1.71427", "ItemSparse")["enUS"]), [1, 2, 3, 4, 5, 6])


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
                      200: {"src": [{"t": "quest", "id": 901}]},
                      300: {"src": [{"t": "drop", "id": 50}]},
                      400: {"src": [{"t": "drop", "id": 80}]}},
            "quests": {900: {"n": "Q1", "s": ["n", 60]}, 901: {"n": "Q2"}, 999: {"n": "Unused", "s": ["n", 70]}},
            "npcs": {50: {"n": "Boss"}, 60: {"n": "Giver"}, 70: {"n": "Unused giver"}, 80: {"n": "Waiting"}},
        }

    def test_sources_and_prune(self):
        items = {200: {"n": "Known Staff", "q": 3}, 300: {"n": "Sourced"}}
        src = {200: [], 300: [{"t": "quest", "id": 1}]}
        keep = S.hand_sources(items, src, self.hand()["items"])
        # missing in the sources and complete: taken as it is
        self.assertEqual(items[100], {"n": "New Axe", "q": 3})
        self.assertEqual(src[100], [{"t": "quest", "id": 900}])
        # in the sources without a source: game values stay, the source is added
        self.assertEqual(items[200], {"n": "Known Staff", "q": 3})
        self.assertEqual(src[200], [{"t": "quest", "id": 901}])
        # in the sources with a source: the hand entry is dropped
        self.assertEqual(src[300], [{"t": "quest", "id": 1}])
        # missing in the sources and only a source: waits in the file, adds nothing
        self.assertNotIn(400, items)
        self.assertEqual(sorted(keep), [100, 200, 400])
        kept = S.hand_kept(keep, self.hand())
        self.assertEqual(sorted(kept["quests"]), [900, 901])
        # the giver of a kept hand quest stays, the boss of the dropped entry and the unused giver go
        self.assertEqual(sorted(kept["npcs"]), [60, 80])


if __name__ == "__main__":
    unittest.main()
