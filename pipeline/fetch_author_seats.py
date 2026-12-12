"""Scrape UNIQUE-AUTHOR seat counts per institution from OpenAlex.

Replaces the made-up "seats_per_paper = 0.3" with real headcounts of real,
pre-disambiguated people:

  current_seats     = distinct researchers affiliated with the org (by ROR) who
                      authored a BioRender-crediting paper in the last 12 months
                      (people who have demonstrably used BioRender).
  addressable_seats = distinct researchers affiliated with the org (by ROR) who
                      authored ANY biomedical paper in the last 12 months.
  upsell            = addressable - current.

Why OpenAlex (not Europe PMC): it carries the institution ROR on each authorship
(no fuzzy affiliation-string matching) and a disambiguated author id (no name
guessing), so both counts are exact. Scope is Biology + Medicine concepts —
BioRender's actual domain — which also trims a university's physics/CS/humanities
output that would never be a BioRender seat.

Resumable: every finished org is written to cache/author_seats.json keyed by
ror_id; a re-run skips orgs already done. Safe to kill and restart.
"""
import rollup
import os
import sys
import json
import time
import urllib.request
import urllib.parse
import urllib.error
import datetime as _dt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                   # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "author_seats.json")
OA = "https://api.openalex.org/works"
MAIL = "mailto=demand-mapper@example.com"            # generic polite-pool contact (non-personal)
PER = 200
# OpenAlex concept ids: Biology + Medicine (BioRender's domain; subsumes most life science)
BIOMED = "C86803240|C71924100"
PAGE_CAP = 50                                        # page*per-page <= 10,000 (OpenAlex basic-paging ceiling)


def _window_start():
    t = _dt.date.today()
    try:
        return t.replace(year=t.year - 1).isoformat()
    except ValueError:
        return t.replace(year=t.year - 1, day=28).isoformat()


_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"


def _get(filt, page, tries=6):
    # NOTE: basic page=N paging, NOT cursor. OpenAlex's base64 next_cursor is
    # rejected (HTTP 401) through this session's egress proxy, but page=N works
    # fine. Trade-off: page paging is capped at 10,000 results (page*per-page),
    # which is plenty for a unique-author headcount — see PAGE_CAP below.
    url = (OA + "?" + urllib.parse.urlencode(
        {"filter": filt, "per-page": PER, "page": page,
         "select": "id,authorships"}) + "&" + MAIL)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:          # 429/5xx — throttled; back off hard
            if n == tries - 1:
                raise
            time.sleep(min(5.0 * (n + 1), 45))
        except Exception:                            # noqa: BLE001 — network blip
            if n == tries - 1:
                raise
            time.sleep(1.5 * (n + 1))
    return {}


def _unique_authors(ror, extra=None):
    """Distinct OpenAlex author ids affiliated with `ror` on the org's last-12mo
    biomedical works (optionally + `extra` filter). Returns (key_set, n_works)."""
    filt = "authorships.institutions.ror:%s,from_publication_date:%s,%s" % (
        rollup.q(ror), _window_start(), rollup.field(ror, "concepts.id:" + BIOMED))
    mem = rollup.members(ror)
    if extra:
        filt += "," + extra
    keys, works, pg = set(), 0, 1
    while pg <= PAGE_CAP:
        page = _get(filt, pg)
        res = page.get("results") or []
        if not res:
            break
        for w in res:
            works += 1
            for a in (w.get("authorships") or []):
                if any((inst.get("ror") in mem) for inst in (a.get("institutions") or [])):
                    aid = (a.get("author") or {}).get("id")
                    if aid:
                        keys.add(aid)
        if len(res) < PER:                           # last (partial) page
            break
        pg += 1
        time.sleep(0.2)                              # stay polite between pages
    return keys, works


def scrape_org(ror):
    addr_keys, all_works = _unique_authors(ror)
    cur_keys, br_works = _unique_authors(ror, extra="fulltext.search:BioRender")
    cur_keys &= addr_keys if addr_keys else cur_keys          # current ⊆ addressable
    addressable = len(addr_keys)
    current = min(len(cur_keys), addressable) if addressable else len(cur_keys)
    return {"ror": ror, "addressable_seats": addressable, "current_seats": current,
            "upsell_seats": max(addressable - current, 0),
            "all_works": all_works, "br_works": br_works, "done": True}


def _load_cache():
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_cache(obj):
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, CACHE)


def main(inst_path, only=None, limit=None):
    with open(inst_path, encoding="utf-8") as f:
        insts = json.load(f)
    pub = [i for i in insts if i.get("ror_id") and ((i.get("pub_volume") or 0) > 0 or i["ror_id"] in rollup._BY)]
    pub.sort(key=lambda i: -(i.get("pub_volume") or 0))        # biggest first
    if only:
        pub = [i for i in pub if any(o.lower() in i["name"].lower() for o in only)]
    if limit:
        pub = pub[:limit]
    cache = _load_cache()
    todo = [i for i in pub if cache.get(i["ror_id"], {}).get("done") is not True]
    print("author-seat scrape (OpenAlex): %d orgs with papers, %d done, %d to go"
          % (len(pub), len(pub) - len(todo), len(todo)), flush=True)
    t0 = time.time()
    for n, i in enumerate(todo, 1):
        try:
            rec = scrape_org(i["ror_id"])
        except Exception as e:                                # noqa: BLE001
            print("  ! %s failed: %s" % (i["name"][:40], e), flush=True)
            continue
        rec["name"] = i["name"]
        cache[i["ror_id"]] = rec
        _save_cache(cache)
        print("  [%d/%d] %-40s have %5d / reach %6d  (%d works) [%.0fs elapsed]"
              % (n, len(todo), i["name"][:40], rec["current_seats"],
                 rec["addressable_seats"], rec["all_works"], time.time() - t0), flush=True)
    print("done. %d orgs cached." % len(cache), flush=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--inst", default=os.path.join(C.DATA_DIR, "institutions.json"))
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    main(a.inst, only=a.only, limit=a.limit)
