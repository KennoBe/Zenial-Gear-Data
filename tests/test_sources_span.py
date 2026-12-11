import unittest

from pipeline import sources


class LevelSpan(unittest.TestCase):
    def test_outliers_do_not_widen_the_range(self):
        creatures = [{"lo": 1, "hi": 1}] + [{"lo": 30, "hi": 33}] * 18 + [{"lo": 63, "hi": 63}]
        self.assertEqual(sources.level_span(creatures), (30, 33))

    def test_a_single_creature(self):
        self.assertEqual(sources.level_span([{"lo": 5, "hi": 6}]), (5, 6))


if __name__ == "__main__":
    unittest.main()
