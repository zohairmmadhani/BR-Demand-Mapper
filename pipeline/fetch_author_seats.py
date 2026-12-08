"""Scrape UNIQUE-AUTHOR seat counts per institution from Europe PMC.

Replaces the old made-up "seats_per_paper = 0.3" fudge with real headcounts:

  current_seats     = distinct researchers AT THE ORG who authored a
                      BioRender-crediting paper in the last 12 months
                      (people who have demonstrably used BioRender).
  addressable_seats = distinct researchers AT THE ORG who authored ANY paper
                      in the last 12 months. Europe PMC indexes only the
                      biomedical / life-science literature, so this is already
                      scoped to the fields BioRender is used in.
  upsell            = addressable - current.

Dedup key per author: ORCID when present, else normalised "first last".
An author only counts for an org when their OWN affiliation string matches the
org name (significant-token subset match) — so global co-authors on a paper
don't inflate the org's head count.

Resumable: every finished org is written to cache/author_seats.json; a re-run
skips orgs already done. Safe to kill and restart (e.g. a long background run).
"""
import os
import re
import sys
import json
import datetime as _dt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                   # noqa: E402
from fetch_sources import _get, EPMC                 # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "author_seats.json")
SEATS_WINDOW_MONTHS = 12          # "papers they published in the last year"
PAGE = 200

# org-name tokens that carry no identifying signal (same spirit as the ROR matcher)
_STOP = {"university", "universite", "universitat", "universidad", "universita",
         "the", "of", "and", "for", "at", "de", "del", "di", "da", "des", "der",
         "college", "school", "institute", "institut", "institution", "center",
         "centre", "hospital", "clinic", "clinical", "medical", "medicine",
         "health", "healthcare", "system", "systems", "department", "dept",
         "laboratory", "laboratories", "research", "national", "sciences",
         "science", "faculty", "foundation", "trust", "inc", "incorporated",
         "corp", "corporation", "co", "company", "ltd", "limited", "llc", "lp",
         "plc", "gmbh", "ag", "sa", "nv", "ab", "group", "global", "international"}


def _fold(s):
    s = (s or "").lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _needles(name):
    """Significant tokens of the org name — an author affiliation must contain
    ALL of them to count. Distinctive enough for most orgs; conservative
    (prefers a miss over mis-attributing another institution's author)."""
    toks = [t for t in _fold(name).split() if t not in _STOP and len(t) > 2]
    return toks or [t for t in _fold(name).split() if len(t) > 2]


def _window():
    end = _dt.date.today()
    try:
        start = end.replace(year=end.year - 1)
    except ValueError:                       # Feb 29 guard
        start = end.replace(year=end.year - 1, day=28)
    return f'FIRST_PDATE:[{start.isoformat()} TO {end.isoformat()}]'


def _author_key(a):
    aid = a.get("authorId")
    if isinstance(aid, dict) and str(aid.get("type")).upper() == "ORCID" and aid.get("value"):
        return "orcid:" + aid["value"]
    first = _fold(a.get("firstName"))
    last = _fold(a.get("lastName"))
    if last and first:
        return "name:%s %s" % (first, last)
    full = _fold(a.get("fullName"))
    return "name:" + full if full else None


def _author_at_org(a, needles):
    lst = (a.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []
    for d in lst:
        s = _fold(d.get("affiliation"))
        if s and all(n in s for n in needles):
            return True
    return False


def _unique_authors(query, needles, hard_cap_pages=400):
    """Distinct org-affiliated author keys matching the query. Returns
    (key_set, n_papers, n_pages)."""
    cursor, seen, keys, papers, pages = "*", set(), set(), 0, 0
    while pages < hard_cap_pages:
        page = _get(EPMC, {"query": query, "format": "json", "pageSize": PAGE,
                           "resultType": "core", "cursorMark": cursor},
                    "europepmc", tries=4, hard=90, sock=40)
        res = (page.get("resultList") or {}).get("result") or []
        if not res:
            break
        for rec in res:
            papers += 1
            for a in ((rec.get("authorList") or {}).get("author") or []):
                if _author_at_org(a, needles):
                    k = _author_key(a)
                    if k:
                        keys.add(k)
        pages += 1
        cur = page.get("nextCursorMark")
        if not cur or cur == cursor or cur in seen:
            break
        seen.add(cursor)
        cursor = cur
    return keys, papers, pages


def scrape_org(name):
    """Return the seat record for one org name (no cache)."""
    needles = _needles(name)
    win = _window()
    aff = 'AFF:"%s"' % name
    addr_keys, all_papers, p1 = _unique_authors("%s AND %s" % (aff, win), needles)
    cur_keys, br_papers, p2 = _unique_authors('"BioRender" AND %s AND %s' % (aff, win), needles)
    cur_keys &= addr_keys if addr_keys else cur_keys     # current ⊆ addressable
    addressable = len(addr_keys)
    current = min(len(cur_keys), addressable) if addressable else len(cur_keys)
    return {"name": name, "needles": needles,
            "addressable_seats": addressable, "current_seats": current,
            "upsell_seats": max(addressable - current, 0),
            "all_papers": all_papers, "br_papers": br_papers,
            "pages": p1 + p2, "done": True}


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
    pub = [i for i in insts if (i.get("pub_volume") or 0) > 0 and i.get("ror_id")]
    pub.sort(key=lambda i: -(i.get("pub_volume") or 0))     # biggest first
    if only:
        pub = [i for i in pub if any(o.lower() in i["name"].lower() for o in only)]
    if limit:
        pub = pub[:limit]
    cache = _load_cache()
    todo = [i for i in pub if cache.get(i["ror_id"], {}).get("done") is not True]
    print("author-seat scrape: %d orgs with papers, %d already done, %d to go"
          % (len(pub), len(pub) - len(todo), len(todo)), flush=True)
    for n, i in enumerate(todo, 1):
        try:
            rec = scrape_org(i["name"])
        except Exception as e:                           # noqa: BLE001
            print("  ! %s failed: %s" % (i["name"][:40], e), flush=True)
            continue
        cache[i["ror_id"]] = rec
        _save_cache(cache)
        print("  [%d/%d] %-42s have %5d / reach %6d  (%d papers, %d pages)"
              % (n, len(todo), i["name"][:42], rec["current_seats"],
                 rec["addressable_seats"], rec["all_papers"], rec["pages"]), flush=True)
    print("done. %d orgs cached." % len(cache), flush=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--inst", default=os.path.join(C.DATA_DIR, "institutions.json"))
    ap.add_argument("--only", nargs="*", help="substring filter on org names (testing)")
    ap.add_argument("--limit", type=int, help="cap number of orgs (testing)")
    a = ap.parse_args()
    main(a.inst, only=a.only, limit=a.limit)
