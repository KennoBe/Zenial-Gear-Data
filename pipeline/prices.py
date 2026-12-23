"""What a vendor pays for an item, in copper.

ItemSparse.SellPrice only counts for items with the flag "fixed price". For equipment without it the game
computes the price from item level, quality, slot and armor or weapon type; the stored number can be far off
(Well-Worn Pitchfork: stored 28348, in the game 11909). Checked 2026-12-23 against prices from the game client:
21 of 21 computed prices match to the copper."""
import math

from . import fetch
from .items import _i

FIXED_PRICE = 0x4000  # Flags_1
ROBE, CHEST, SHIELD = 20, 5, 14
# inventory type -> row of ImportPriceWeapon
WEAPONS = {21: 1, 22: 2, 13: 3, 17: 4, 15: 5, 26: 5}
ARMOR_COLUMN = {2: "LeatherModifier", 3: "ChainModifier", 4: "PlateModifier"}


class VendorPrices:
    def __init__(self, armor, quality, shield, weapon, base, classes):
        self.armor = {_i(r["ID"]): r for r in armor}
        self.quality = {_i(r["ID"]): float(r["Data"]) for r in quality}
        self.shield = {_i(r["ID"]): float(r["Data"]) for r in shield}
        self.weapon = {_i(r["ID"]): float(r["Data"]) for r in weapon}
        self.base = {_i(r["ItemLevel"]): r for r in base}
        self.classes = {_i(r["ClassID"]): float(r["PriceModifier"]) for r in classes}

    @classmethod
    def load(cls, build):
        return cls(*(list(fetch.read_csv(build, table)) for table in fetch.PRICE_TABLES))

    def _type_factor(self, slot, item_class, subclass):
        """(column of ItemPriceBase, factor) or None where the game keeps the stored price."""
        if slot in WEAPONS:
            return "Weapon", self.weapon.get(WEAPONS[slot])
        if slot == SHIELD:
            return "Armor", self.shield.get(2)
        row = self.armor.get(CHEST if slot == ROBE else slot)
        if row is None or item_class != 4:
            return None
        return "Armor", float(row[ARMOR_COLUMN.get(subclass, "ClothModifier")])

    @staticmethod
    def buy(sparse):
        """What one piece costs at a vendor, in copper (rounded up), or 0. Only for items with a fixed price."""
        if sparse is None or not _i(sparse["Flags_1"]) & FIXED_PRICE:
            return 0
        return math.ceil(_i(sparse["BuyPrice"]) / max(1, _i(sparse["VendorStackCount"])))

    def sell(self, sparse, item):
        stored = _i(sparse["SellPrice"])
        if _i(sparse["Flags_1"]) & FIXED_PRICE:
            return stored
        item_class = _i(item.get("ClassID"))
        kind = self._type_factor(_i(sparse["InventoryType"]), item_class, _i(item.get("SubclassID")))
        base = self.base.get(_i(sparse["ItemLevel"]))
        quality = self.quality.get(_i(sparse["OverallQualityID"]) + 1)
        if not kind or not kind[1] or base is None or not quality or item_class not in self.classes:
            return stored
        buy = float(sparse["PriceVariance"]) * kind[1] * float(base[kind[0]]) * quality * float(sparse["PriceRandomValue"])
        return math.floor(buy * self.classes[item_class] + 1e-4)
