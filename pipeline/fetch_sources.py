"""
fetch_sources.py — THE DOWNLOADER.

Pulls every real public dataset into pipeline/cache/ so builds are reproducible
and offline after the first run. All network access lives in this file; build.py
is pure offline logic on top of these caches.

Stages (each cached; re-running only fetches what's missing):
  1. corrections  — recent correction/erratum notices from Europe PMC
                     (two queries: all corrections + the figure-term subset).
  2. geocode      — each distinct affiliation string -> a canonical institution
                     (name, country, city, lat/long, org type) via ROR v2.
  3. enrich       — for the busiest institutions, publication volume and existing
                     BioRender-usage counts from Europe PMC.

Usage:   python3 fetch_sources.py            (uses cache where present)
         FORCE=1 python3 fetch_sources.py    (ignore cache, refetch everything)
"""

from __future__ import annotations
import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

import config as C

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
ROR = "https://api.ror.org/v2/organizations"

FORCE = os.environ.get("FORCE") == "1"

# TLS: trust the agent proxy's CA bundle when present.
_CA = "/root/.ccr/ca-bundle.crt"
_SSL = ssl.create_default_context(cafile=_CA) if os.path.exists(_CA) else ssl.create_default_context()


# --------------------------------------------------------------------------
# Low-level HTTP with retries + polite delay
# --------------------------------------------------------------------------
def _get(url: str, params: dict) -> dict:
    qs = urllib.parse.urlencode(params)
    full = f"{url}?{qs}"
    last = None
    for attempt in range(C.FETCH["max_retries"]):
        try:
            req = urllib.request.Request(full, headers={"User-Agent": C.USER_AGENT})
            with urllib.request.urlopen(req, timeout=60, context=_SSL) as r:
                data = r.read().decode("utf-8", "replace")
            time.sleep(C.FETCH["polite_delay_s"])
            return json.loads(data)
        except Exception as e:  # noqa: BLE001 — public endpoints are flaky; retry
            last = e
            time.sleep(2.5 * (attempt + 1))  # 2.5,5,7.5,… ride out 503 bursts
    raise RuntimeError(f"GET failed after retries: {full}\n  last error: {last}")


def _load_cache(name: str):
    path = os.path.join(C.CACHE_DIR, name)
    if os.path.exists(path) and not FORCE:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def _save_cache(name: str, obj) -> None:
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    path = os.path.join(C.CACHE_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


# --------------------------------------------------------------------------
# Stage 1 — corrections
# --------------------------------------------------------------------------
def _epmc_pages(query: str, result_type: str, target: int):
    """Yield Europe PMC result records for a query, paging by cursorMark.

    Resilient: a page that keeps failing (e.g. a 503 under load) ends the
    pagination gracefully with whatever we already have, rather than crashing.
    """
    cursor = "*"
    got = 0
    seen_cursor = set()
    while got < target:
        try:
            page = _get(EPMC, {
                "query": query,
                "format": "json",
                "pageSize": C.FETCH["page_size"],
                "resultType": result_type,
                "cursorMark": cursor,
            })
        except Exception as e:  # noqa: BLE001
            print(f"      ! page fetch failed ({e}); stopping with {got} records so far")
            break
        results = (page.get("resultList") or {}).get("result") or []
        if not results:
            break
        for rec in results:
            yield rec
            got += 1
            if got >= target:
                break
        cursor = page.get("nextCursorMark")
        if not cursor or cursor in seen_cursor:
            break
        seen_cursor.add(cursor)


def _corr_query(figure_only: bool) -> str:
    base = (f'(PUB_TYPE:"Published Erratum" OR TITLE:"Correction" OR TITLE:"Corrigendum" '
            f'OR TITLE:"Author Correction" OR TITLE:"Publisher Correction") '
            f'AND FIRST_PDATE:[{C.WINDOW_START} TO {C.WINDOW_END}]')
    if figure_only:
        terms = " OR ".join(f'"{t}"' for t in C.FIGURE_TERMS)
        base = f"({base}) AND ({terms})"
    return base


def fetch_corrections() -> list:
    cached = _load_cache("corrections.json")
    if cached is not None:
        print(f"  [cache] corrections: {len(cached)} records")
        return cached

    # Figure-term IDs are cached on their own so a later failure never loses them.
    fid_cache = _load_cache("figure_ids.json")
    if fid_cache is not None:
        figure_ids = {tuple(x) for x in fid_cache}
        print(f"  [cache] figure-term correction IDs: {len(figure_ids)}")
    else:
        print("  fetching figure-term correction IDs (the MEASURED 'about a picture' subset)...")
        figure_ids = set()
        for rec in _epmc_pages(_corr_query(True), "idlist", C.FETCH["corrections_target"]):
            figure_ids.add((rec.get("source"), rec.get("id")))
        _save_cache("figure_ids.json", [list(x) for x in figure_ids])
        print(f"    -> {len(figure_ids)} figure-flagged corrections")

    print("  fetching all recent corrections (with affiliations + grants)...")
    out = []
    for rec in _epmc_pages(_corr_query(False), "core", C.FETCH["corrections_target"]):
        key = (rec.get("source"), rec.get("id"))
        aff = rec.get("affiliation")
        # author-level affiliations as a fallback list
        authors = (rec.get("authorList") or {}).get("author") or []
        author_affs = [a.get("affiliation") for a in authors if a.get("affiliation")]
        grants = (rec.get("grantsList") or {}).get("grant") or []
        agencies = sorted({g.get("agency") for g in grants if g.get("agency")})
        title = rec.get("title") or ""
        text_figure = any(t in title.lower() for t in C.FIGURE_TERMS)
        out.append({
            "id": rec.get("id"),
            "source": rec.get("source"),
            "doi": rec.get("doi"),
            "title": title,
            "journal": ((rec.get("journalInfo") or {}).get("journal") or {}).get("title"),
            "date": rec.get("firstPublicationDate") or rec.get("electronicPublicationDate"),
            "affiliation": aff,
            "author_affiliations": author_affs,
            "grant_agencies": agencies,
            "figure_measured": (key in figure_ids) or text_figure,
            "is_open_access": rec.get("isOpenAccess") == "Y",
        })
        if len(out) % 400 == 0:
            _save_cache("corrections.json", out)  # checkpoint against flaky endpoints

    _save_cache("corrections.json", out)
    print(f"    -> saved {len(out)} corrections")
    return out


# --------------------------------------------------------------------------
# Stage 2 — geocode distinct affiliation strings via ROR
# --------------------------------------------------------------------------
def _ror_match(aff: str):
    try:
        resp = _get(ROR, {"affiliation": aff})
    except Exception as e:  # noqa: BLE001
        print(f"      ! ROR error for {aff[:40]!r}: {e}")
        return None
    best = None
    for item in resp.get("items", []):
        if item.get("chosen") or (item.get("score", 0) >= C.FETCH["ror_score_min"]):
            if best is None or item.get("score", 0) > best.get("score", 0):
                best = item
    if not best:
        return None
    org = best["organization"]
    names = ([n["value"] for n in org.get("names", []) if "ror_display" in n.get("types", [])]
             or [n["value"] for n in org.get("names", [])])
    locs = org.get("locations") or [{}]
    geo = (locs[0].get("geonames_details") or {})
    types = org.get("types") or ["other"]
    return {
        "ror_id": org.get("id"),
        "name": names[0] if names else aff[:60],
        "types": types,
        "lat": geo.get("lat"),
        "lng": geo.get("lng"),
        "country": geo.get("country_name"),
        "country_code": geo.get("country_code"),
        "city": geo.get("name"),
        "score": round(best.get("score", 0), 3),
    }


def geocode(corrections: list) -> dict:
    cache = _load_cache("geocode.json") or {}
    affs = []
    for c in corrections:
        if c.get("affiliation"):
            affs.append(c["affiliation"])
        elif c.get("author_affiliations"):
            affs.append(c["author_affiliations"][0])
    distinct = [a for a in dict.fromkeys(affs)]  # preserve order, dedup
    todo = [a for a in distinct if a not in cache]
    print(f"  geocoding {len(todo)} new affiliation strings via ROR "
          f"({len(distinct) - len(todo)} cached, {len(distinct)} distinct)...")
    for i, aff in enumerate(todo, 1):
        cache[aff] = _ror_match(aff)
        if i % 25 == 0:
            print(f"    ...{i}/{len(todo)}")
            _save_cache("geocode.json", cache)
    _save_cache("geocode.json", cache)
    matched = sum(1 for v in cache.values() if v)
    print(f"    -> {matched}/{len(cache)} affiliation strings matched to an institution")
    return cache


# --------------------------------------------------------------------------
# Stage 3 — enrich busiest institutions (publication volume + BioRender usage)
# --------------------------------------------------------------------------
def _hitcount(query: str) -> int:
    page = _get(EPMC, {"query": query, "format": "json", "pageSize": 1})
    return int(page.get("hitCount") or 0)


def enrich(corrections: list, geo: dict) -> dict:
    cache = _load_cache("enrich.json") or {}

    # count corrections per institution to choose whom to enrich
    counts = Counter()
    name_of = {}
    for c in corrections:
        aff = c.get("affiliation") or (c.get("author_affiliations") or [None])[0]
        inst = geo.get(aff) if aff else None
        if inst and inst.get("ror_id"):
            counts[inst["ror_id"]] += 1
            name_of[inst["ror_id"]] = inst["name"]

    ranked = [r for r, n in counts.most_common()
              if n >= C.MIN_CORRECTIONS_FOR_ENRICH][:C.MAX_INSTITUTIONS_TO_ENRICH]
    todo = [r for r in ranked if r not in cache]
    print(f"  enriching {len(todo)} institutions (publication volume + BioRender usage), "
          f"{len(ranked) - len(todo)} cached...")
    win = f'FIRST_PDATE:[{C.WINDOW_START} TO {C.WINDOW_END}]'
    for i, ror_id in enumerate(todo, 1):
        name = name_of[ror_id].replace('"', "")
        try:
            pub = _hitcount(f'AFF:"{name}" AND {win}')
            br = _hitcount(f'"BioRender" AND AFF:"{name}"')
        except Exception as e:  # noqa: BLE001
            print(f"      ! enrich error for {name[:40]!r}: {e}")
            continue
        cache[ror_id] = {"pub_volume": pub, "biorender_mentions": br}
        if i % 20 == 0:
            print(f"    ...{i}/{len(todo)}")
            _save_cache("enrich.json", cache)
    _save_cache("enrich.json", cache)
    print(f"    -> enriched {len(cache)} institutions")
    return cache


# --------------------------------------------------------------------------
def main():
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    print("== BioRender Demand Mapper :: fetch_sources ==")
    print(f"   window: {C.WINDOW_START} .. {C.WINDOW_END}")
    corrections = fetch_corrections()
    geo = geocode(corrections)
    enrich(corrections, geo)
    print("Done. Next: python3 build.py")


if __name__ == "__main__":
    sys.exit(main())
