"""Download and cache the open data sources.

Everything fetched here is untrusted data. Files are only ever parsed as data
(CSV, a small Lua table literal parser, read-only SQLite) and never executed.
"""
import csv
import html
import io
import json
import os
import pathlib
import re
import shutil
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

USER_AGENT = "zenial-gear-data/1.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".cache")

WAGO_PRODUCT = "wowf"
WAGO_BUILDS_URL = "https://wago.tools/api/builds"
WAGO_CSV_URL = "https://wago.tools/db2/{table}/csv?build={build}&locale={locale}"
WAGO_HOTFIX_URL = "https://wago.tools/hotfixes?product={product}&search={search}&page={page}"
# Rows that reach the game client as hotfixes, not in the table files: new items and changed values.
HOTFIX_TABLES = ("ItemSparse",)
HOTFIX_LOCALES = ("enUS", "deDE")
MAX_HOTFIX_PAGE_BYTES = 4 * 1024 * 1024
MAX_HOTFIX_PAGES = 20000
QUESTIE_REPO = "Questie/QuestieDB"
QUESTIE_FILES = ["foreverItemDB.lua", "foreverNpcDB.lua", "foreverObjectDB.lua", "foreverQuestDB.lua"]
ATT_REPO = "ATTWoWAddon/AllTheThings"
ATT_FOLDER = ".contrib/.db/forever/dungeons & raids/"
VMANGOS_RELEASE_URL = "https://api.github.com/repos/vmangos/core/releases/tags/db_latest"

MAX_CSV_BYTES = 80 * 1024 * 1024
MAX_LUA_BYTES = 40 * 1024 * 1024
MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_SQLITE_BYTES = 900 * 1024 * 1024

# Tables read from wago.tools and the locales they are needed in.
WAGO_TABLES = {
    "Item": ["enUS"],
    "ItemSparse": ["enUS", "deDE"],
    "RandPropPoints": ["enUS"],
    "ItemDamageOneHand": ["enUS"],
    "ItemDamageOneHandCaster": ["enUS"],
    "ItemDamageTwoHand": ["enUS"],
    "ItemDamageTwoHandCaster": ["enUS"],
    "ItemDamageRanged": ["enUS"],
    "ItemDamageThrown": ["enUS"],
    "ItemDamageWand": ["enUS"],
    "ItemArmorTotal": ["enUS"],
    "ItemArmorQuality": ["enUS"],
    "ItemArmorShield": ["enUS"],
    "ArmorLocation": ["enUS"],
    "ItemModifiedAppearance": ["enUS"],
    "ItemAppearance": ["enUS"],
    "ItemXItemEffect": ["enUS"],
    "ItemEffect": ["enUS"],
    "SpellEffect": ["enUS"],
    "Spell": ["enUS", "deDE"],
    "SpellName": ["enUS", "deDE"],
    "SpellAuraOptions": ["enUS"],
    "SpellProcsPerMinute": ["enUS"],
    "SpellMisc": ["enUS"],
    "SpellDuration": ["enUS"],
    "SkillLineAbility": ["enUS"],
    "SpellReagents": ["enUS"],
    "SpellEquippedItems": ["enUS"],
    "SkillLine": ["enUS", "deDE"],
    "AreaTable": ["enUS", "deDE"],
    "UiMap": ["enUS"],
    "UiMapAssignment": ["enUS"],
    "Map": ["enUS", "deDE"],
    "Faction": ["enUS", "deDE"],
    "ItemSet": ["enUS", "deDE"],
    "DungeonEncounter": ["enUS", "deDE"],
}

# Tables of the vendor price (pipeline/prices.py), in the order VendorPrices takes them.
PRICE_TABLES = ("ImportPriceArmor", "ImportPriceQuality", "ImportPriceShield", "ImportPriceWeapon", "ItemPriceBase",
                "ItemClass")
WAGO_TABLES.update({table: ["enUS"] for table in PRICE_TABLES})


class FetchError(RuntimeError):
    pass


class HotfixesIncomplete(FetchError):
    """The time budget ran out before all hotfix pages were read; the next run goes on where this one stopped."""


def _get(url, limit, accept=None):
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers)
    last = None
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                buf = io.BytesIO()
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    buf.write(chunk)
                    if buf.tell() > limit:
                        raise FetchError("download exceeds size limit: " + url)
                return buf.getvalue()
        except FetchError:
            raise
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise FetchError("download failed: %s (%s)" % (url, last))


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def latest_wago_build():
    data = json.loads(_get(WAGO_BUILDS_URL, 5 << 20).decode("utf-8"))
    builds = data.get(WAGO_PRODUCT) or []
    if not builds:
        raise FetchError("no wago build for product " + WAGO_PRODUCT)
    version = builds[0].get("version")
    # The value ends up in URLs, paths and the workflow, so nothing but a plain build number is accepted.
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){3}", version):
        raise FetchError("unexpected wago build number")
    return version


def wago_dir(build):
    return os.path.join(CACHE, "wago", build)


def wago_csv_path(build, table, locale):
    return os.path.join(wago_dir(build), "%s.%s.csv" % (table, locale))


def fetch_wago(build, offline=False):
    """Make sure all wago tables of `build` are cached. Polite: 1 s between requests."""
    first = True
    for table, locales in WAGO_TABLES.items():
        for locale in locales:
            path = wago_csv_path(build, table, locale)
            if os.path.exists(path):
                continue
            if offline:
                raise FetchError("offline and missing cache: " + path)
            if not first:
                time.sleep(1.0)
            first = False
            url = WAGO_CSV_URL.format(table=table, build=build, locale=locale)
            data = _get(url, MAX_CSV_BYTES)
            head = data[:200].lstrip().lower()
            if head.startswith(b"<") or head.startswith(b"{") or b"," not in data[:2000]:
                raise FetchError("unexpected (non-CSV) answer for %s" % url)
            _write(path, data)


def hotfix_path(build, table):
    return os.path.join(CACHE, "hotfix", build, table + ".json")


_DATA_PAGE = re.compile(r'data-page="([^"]*)"')


def parse_hotfix_page(text):
    """The hotfix list embedded in one page of wago.tools/hotfixes (a JSON attribute, read as data)."""
    m = _DATA_PAGE.search(text)
    if not m:
        raise FetchError("no hotfix list in the page")
    page = json.loads(html.unescape(m.group(1)))
    hf = (page.get("props") or {}).get("hotfixes") if isinstance(page, dict) else None
    if not isinstance(hf, dict) or not isinstance(hf.get("data"), list):
        raise FetchError("unexpected hotfix page")
    return hf


HOTFIX_STATE_VERSION = 2


def _push(r):
    p = r.get("push_id")
    return p if isinstance(p, int) else 0


def collect_hotfix_rows(rows, data, table, build_no, known_top):
    """Add the rows of one page to `rows` ("locale:record" -> [push id, id, status, data]). The newest row of
    a record is the one of the latest push (wago re-reads old pushes, so its row ids do not tell the order).
    Returns (stop, top): stop once a row is reached that an earlier complete run has seen."""
    top = 0
    for r in data:
        if not isinstance(r, dict) or not isinstance(r.get("id"), int):
            continue
        rid = r["id"]
        if known_top and rid <= known_top:
            return True, top
        top = max(top, rid)
        if r.get("table_name") != table or r.get("build") != build_no or r.get("locale") not in HOTFIX_LOCALES:
            continue
        if not isinstance(r.get("record_id"), int):
            continue
        key = "%s:%d" % (r["locale"], r["record_id"])
        old = rows.get(key)
        if old is None or (old[0], old[1]) < (_push(r), rid):
            rows[key] = [_push(r), rid, r.get("status"), r.get("data")]
    return False, top


def _block(r):
    """The import a row belongs to. wago lists one import after the other, each of a single locale."""
    return (r.get("created_at"), r.get("locale"), r.get("region_id"))


def other_block(data):
    """The import key if the whole page belongs to one import of a locale that is not used, else None."""
    rows = [r for r in data if isinstance(r, dict)]
    if not rows:
        return None
    key = _block(rows[0])
    if key[1] in HOTFIX_LOCALES or _block(rows[-1]) != key:
        return None
    return key


def skip_block(get_first, page, last, key):
    """The last page from `page` on whose first row still belongs to import `key` (pages in between are wholly
    inside it and need no reading). Steps forward 1, 2, 4 ... pages, then halves the gap.
    Rows added meanwhile only move rows to later pages, so no used row is skipped."""
    lo, step, hi = page, 1, None
    while lo < last:
        probe = min(page + step, last)
        if get_first(probe) == key:
            lo = probe
            step *= 2
        else:
            hi = probe
            break
    if hi is None:
        return lo
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if get_first(mid) == key:
            lo = mid
        else:
            hi = mid
    return lo


def fetch_hotfixes(build, offline=False, budget=None):
    """Cache the hotfix rows of `build` for HOTFIX_TABLES from wago.tools (newest import first, 25 per page,
    1 s between requests). Imports of other locales are stepped over. A later run only reads up to the newest
    row the last complete run has seen. With `budget` (seconds) the first reading stops in time, keeps what it
    has and raises HotfixesIncomplete; the next run goes on from that page (rows added meanwhile only push older
    rows back, so none are missed)."""
    build_no = int(build.rsplit(".", 1)[1])
    started = time.monotonic()
    for table in HOTFIX_TABLES:
        path = hotfix_path(build, table)
        fresh = {"v": HOTFIX_STATE_VERSION, "complete": False, "top": 0, "rows": {}}
        state = fresh
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
            if state.get("v") != HOTFIX_STATE_VERSION:
                state = fresh
        if offline:
            if not os.path.exists(path):
                print("offline: no hotfixes cached for", build, table)
            elif not state.get("complete"):
                print("offline: hotfixes of", build, table, "are not complete")
            continue
        complete = bool(state.get("complete"))
        known_top = state["top"] if complete else 0
        rows, top = state.get("rows") or {}, state.get("top") or 0
        search = urllib.parse.quote("%d %s" % (build_no, table.lower()))
        page = 1 if complete else max(1, int(state.get("page") or 1))
        fetched = 0

        def save(done, next_page=None):
            data = {"v": HOTFIX_STATE_VERSION, "complete": done, "top": top, "rows": rows}
            if not done:
                data["page"] = next_page
            _write(path, json.dumps(data, separators=(",", ":")).encode("utf-8"))

        def get(p):
            nonlocal fetched
            if p > MAX_HOTFIX_PAGES:
                raise FetchError("too many hotfix pages for " + table)
            if fetched:
                time.sleep(1.0)
            fetched += 1
            url = WAGO_HOTFIX_URL.format(product=WAGO_PRODUCT, search=search, page=p)
            return parse_hotfix_page(_get(url, MAX_HOTFIX_PAGE_BYTES).decode("utf-8"))

        def get_first(p):
            data = [r for r in get(p)["data"] if isinstance(r, dict)]
            return _block(data[0]) if data else None

        report = 100
        while True:
            if budget is not None and time.monotonic() - started > budget:
                save(False, page)
                raise HotfixesIncomplete("hotfixes of %s %s: stopped at page %d, rows so far: %d"
                                         % (build, table, page, len(rows)))
            hf = get(page)
            stop, page_top = collect_hotfix_rows(rows, hf["data"], table, build_no, known_top)
            top = max(top, page_top)
            last = hf.get("last_page")
            if stop or not hf["data"] or not isinstance(last, int) or page >= last:
                break
            key = other_block(hf["data"])
            nxt = skip_block(get_first, page, last, key) if key else page
            page = nxt if nxt > page else page + 1
            if fetched >= report:
                report = fetched + 100
                print("hotfixes", table, "page", page, "of", last, "requests", fetched, flush=True)
                if not complete:
                    save(False, page)
        print("hotfixes", table, "pages up to:", page, "requests:", fetched, "rows kept:", len(rows), flush=True)
        save(True)


def read_hotfixes(build, table):
    """locale -> {record id: data list} of the valid newest hotfix rows; empty if none are cached."""
    path = hotfix_path(build, table)
    out = {loc: {} for loc in HOTFIX_LOCALES}
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    if state.get("v") != HOTFIX_STATE_VERSION or not state.get("complete"):
        raise HotfixesIncomplete("hotfixes of %s %s are not complete yet" % (build, table))
    rows = state.get("rows") or {}
    for key, (_push_id, _rid, status, data) in rows.items():
        locale, _, record = key.partition(":")
        if locale in out and status == 1 and isinstance(data, list):
            out[locale][int(record)] = data
    return out


def csv_header(build, table, locale="enUS"):
    with open(wago_csv_path(build, table, locale), "r", encoding="utf-8", newline="") as fh:
        return next(csv.reader(fh))


def read_csv(build, table, locale="enUS"):
    """Return a list of dict rows (all values are str)."""
    path = wago_csv_path(build, table, locale)
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def cached_builds():
    base = os.path.join(CACHE, "wago")
    if not os.path.isdir(base):
        return []
    return sorted(os.listdir(base))


def fetch_questie(offline=False):
    """Return (directory, commit sha). Files are cached per commit."""
    base = os.path.join(CACHE, "questie")
    if offline:
        if not os.path.isdir(base):
            raise FetchError("offline and no Questie cache")
        shas = sorted(os.listdir(base), key=lambda s: os.path.getmtime(os.path.join(base, s)))
        for sha in reversed(shas):
            if all(os.path.exists(os.path.join(base, sha, f)) for f in QUESTIE_FILES):
                return os.path.join(base, sha), sha
        raise FetchError("offline and incomplete Questie cache")
    info = json.loads(_get("https://api.github.com/repos/%s/commits/HEAD" % QUESTIE_REPO, 5 << 20,
                           "application/vnd.github+json").decode("utf-8"))
    sha = info["sha"]
    if not all(c in "0123456789abcdef" for c in sha):
        raise FetchError("bad commit sha")
    folder = os.path.join(base, sha)
    for name in QUESTIE_FILES:
        path = os.path.join(folder, name)
        if not os.path.exists(path):
            url = "https://raw.githubusercontent.com/%s/%s/data/Forever/%s" % (QUESTIE_REPO, sha, name)
            _write(path, _get(url, MAX_LUA_BYTES))
    return folder, sha


def fetch_att(files, offline=False):
    """Return ({key: file text}, version) for `files` (key -> name in the AllTheThings folder of dungeons and raids).
    Files are cached per commit that last changed them; the version changes only when one of the files does."""
    base = os.path.join(CACHE, "att")
    texts, shas = {}, []
    for key, name in sorted(files.items()):
        path = ATT_FOLDER + name
        if offline:
            cached = [s for s in (os.listdir(base) if os.path.isdir(base) else [])
                      if os.path.exists(os.path.join(base, s, name))]
            if not cached:
                raise FetchError("offline and no AllTheThings cache for " + name)
            sha = max(cached, key=lambda s: os.path.getmtime(os.path.join(base, s, name)))
        else:
            url = "https://api.github.com/repos/%s/commits?per_page=1&path=%s" % (ATT_REPO, urllib.parse.quote(path))
            commits = json.loads(_get(url, 5 << 20, "application/vnd.github+json").decode("utf-8"))
            sha = commits[0]["sha"] if commits else ""
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise FetchError("no AllTheThings commit for " + name)
        local = os.path.join(base, sha, name)
        if not os.path.exists(local):
            _write(local, _get("https://raw.githubusercontent.com/%s/%s/%s" % (ATT_REPO, sha, urllib.parse.quote(path)),
                               MAX_LUA_BYTES))
        with open(local, "r", encoding="utf-8") as fh:
            texts[key] = fh.read()
        shas.append(sha[:12])
    return texts, "+".join(shas)


def fetch_vmangos(offline=False):
    """Return (sqlite path, version label). Downloads the db-sqlite-*.zip release asset."""
    base = os.path.join(CACHE, "vmangos")
    if offline:
        if not os.path.isdir(base):
            raise FetchError("offline and no vmangos cache")
        tags = sorted(os.listdir(base), key=lambda s: os.path.getmtime(os.path.join(base, s)))
        for tag in reversed(tags):
            p = os.path.join(base, tag, "mangos.sqlite")
            if os.path.exists(p):
                return p, tag
        raise FetchError("offline and incomplete vmangos cache")
    rel = json.loads(_get(VMANGOS_RELEASE_URL, 5 << 20, "application/vnd.github+json").decode("utf-8"))
    asset = None
    for a in rel.get("assets", []):
        if a["name"].startswith("db-sqlite-") and a["name"].endswith(".zip"):
            asset = a
            break
    if asset is None:
        raise FetchError("vmangos db-sqlite asset not found")
    # asset name carries the commit, e.g. db-sqlite-a01f5fd.zip
    tag = asset["name"][len("db-sqlite-"):-len(".zip")]
    if not tag.isalnum():
        raise FetchError("unexpected vmangos asset name")
    out = os.path.join(base, tag, "mangos.sqlite")
    if not os.path.exists(out):
        if asset["size"] > MAX_ZIP_BYTES:
            raise FetchError("vmangos asset too large")
        data = _get(asset["browser_download_url"], MAX_ZIP_BYTES)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [i for i in zf.infolist()
                       if not i.is_dir() and i.filename.split("/")[-1] == "mangos.sqlite"]
            if len(members) != 1:
                raise FetchError("expected exactly one mangos.sqlite in the archive")
            info = members[0]
            if info.file_size > MAX_SQLITE_BYTES:
                raise FetchError("sqlite file too large")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".part"
            with zf.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            os.replace(tmp, out)
    return out, tag


def open_sqlite_readonly(path):
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn
