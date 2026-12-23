import unittest

from pipeline.prices import VendorPrices


def row(**kw):
    out = {"SellPrice": "28348", "Flags_1": "4", "InventoryType": "17", "ItemLevel": "38", "OverallQualityID": "2",
           "PriceVariance": "1", "PriceRandomValue": "1.0076999664307"}
    out.update(kw)
    return out


PRICES = VendorPrices(
    [{"ID": "8", "ClothModifier": "0.75", "LeatherModifier": "0.93999999762", "ChainModifier": "1.12999999523", "PlateModifier": "1.3"},
     {"ID": "5", "ClothModifier": "1", "LeatherModifier": "1.25", "ChainModifier": "1.5", "PlateModifier": "1.75"}],
    [{"ID": "3", "Data": "1.25"}], [{"ID": "1", "Data": "1.3"}, {"ID": "2", "Data": "1.6"}], [{"ID": "4", "Data": "1.25"}],
    [{"ItemLevel": "38", "Armor": "15127", "Weapon": "37818"}, {"ItemLevel": "28", "Armor": "5940", "Weapon": "14850"}],
    [{"ClassID": "2", "PriceModifier": "0.20000000298"}, {"ClassID": "4", "PriceModifier": "0.20000000298"}])
WEAPON, LEATHER = {"ClassID": "2", "SubclassID": "6"}, {"ClassID": "4", "SubclassID": "2"}


class VendorPriceTest(unittest.TestCase):
    def test_computed_like_the_game(self):
        self.assertEqual(PRICES.sell(row(), WEAPON), 11909)  # Well-Worn Pitchfork: 1g 19s in the game
        self.assertEqual(PRICES.sell(row(SellPrice="1675", InventoryType="8", ItemLevel="28", PriceRandomValue="1"), LEATHER), 1395)

    def test_fixed_price_is_kept(self):
        self.assertEqual(PRICES.sell(row(Flags_1="16388"), WEAPON), 28348)
        self.assertEqual(PRICES.sell(row(Flags_1="-2147459068"), WEAPON), 28348)

    def test_buy_price_of_one_piece(self):
        vial = row(Flags_1="16384", BuyPrice="2500", VendorStackCount="5")
        self.assertEqual([VendorPrices.buy(vial), VendorPrices.buy(row(BuyPrice="9", VendorStackCount="1")), VendorPrices.buy(None)], [500, 0, 0])

    def test_robe_counts_as_chest(self):
        self.assertEqual(PRICES.sell(row(InventoryType="20"), LEATHER), PRICES.sell(row(InventoryType="5"), LEATHER))

    def test_without_a_rule_the_stored_price_stays(self):
        self.assertEqual(PRICES.sell(row(InventoryType="0"), {"ClassID": "7", "SubclassID": "5"}), 28348)
        self.assertEqual(PRICES.sell(row(ItemLevel="999"), WEAPON), 28348)
        self.assertEqual(PRICES.sell(row(InventoryType="28"), LEATHER), 28348)


if __name__ == "__main__":
    unittest.main()
