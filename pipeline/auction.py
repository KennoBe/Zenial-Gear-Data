"""Item names for the auction house feed: data/auction.json and data/auction-manifest.json.

Format: companion/contracts/auction-feed.v1.md, section "Item names". Built from the same tables and hotfixes
as data/gear.json (ItemSparse with hotfixes), without touching it."""
import hashlib
import json
import os

from . import items as itemlib

SCHEMA = 1
COLUMNS = ["en", "de", "icon", "quality", "class", "subclass", "slot", "level", "sell"]
BIND_ON_PICKUP = 1
QUEST_BOUND = 4


def german_names(*sections):
    """item id -> (English, German) from finished records with "n" and "de". The build has already filled them
    from the previous data where wago has no German hotfix rows."""
    return {int(k): (r["n"], r["de"]) for s in sections for k, r in s.items() if r.get("de") and r.get("n")}


def auction_items(tables, german=None, prices=None):
    """item id -> row in COLUMNS order. Every item with a name in ItemSparse (hotfixes included) that is not
    bind on pickup or quest bound and not a test/placeholder item. Items without an Item row get class and
    subclass 0. `german` (see german_names) fills a missing German name if the English one is the same.
    `prices` (prices.VendorPrices) gives the vendor price; without it the stored one is used."""
    german = german or {}
    out = {}
    for iid, sp in tables.sparse.items():
        name = (sp.get("Display_lang") or "").strip()
        if not name or itemlib._BAD_NAME.search(name):
            continue
        if itemlib._i(sp["Bonding"]) in (BIND_ON_PICKUP, QUEST_BOUND):
            continue
        it = tables.item.get(iid) or {}
        de = ((tables.sparse_de.get(iid) or {}).get("Display_lang") or "").strip()
        if not de and german.get(iid, ("",))[0] == name:
            de = german[iid][1].strip()
        out[iid] = [
            name,
            de if de and de != name else None,
            itemlib.icon_of(tables, iid) or 0,
            itemlib._i(sp["OverallQualityID"]),
            itemlib._i(it.get("ClassID")),
            itemlib._i(it.get("SubclassID")),
            itemlib._i(sp["InventoryType"]),
            itemlib._i(sp["RequiredLevel"]),
            prices.sell(sp, it) if prices else itemlib._i(sp["SellPrice"]),
        ]
    return out


def render(game, rows):
    """One record per line, sorted by id, LF, no timestamps."""
    head = '{"schema":%d,"game":%s,\n"columns":%s,\n"items":{' % (
        SCHEMA, json.dumps(game, ensure_ascii=False), json.dumps(COLUMNS, separators=(",", ":")))
    body = ",\n".join('"%d":%s' % (k, json.dumps(rows[k], ensure_ascii=False, separators=(",", ":")))
                      for k in sorted(rows))
    return head + ("\n" + body + "\n" if body else "") + "}}\n"


def manifest(game, data):
    sha = hashlib.sha256(data).hexdigest()
    return {"schema": SCHEMA, "revision": sha[:16], "sha256": sha, "bytes": len(data), "game": game}


def write(tables, game, out_dir, german=None, prices=None):
    """Write auction.json and auction-manifest.json to `out_dir`. Returns (manifest, item count)."""
    rows = auction_items(tables, german, prices)
    data = render(game, rows).encode("utf-8")
    with open(os.path.join(out_dir, "auction.json"), "wb") as fh:
        fh.write(data)
    man = manifest(game, data)
    with open(os.path.join(out_dir, "auction-manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(man, ensure_ascii=False, indent=1) + "\n")
    return man, len(rows)
