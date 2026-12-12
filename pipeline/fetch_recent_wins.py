"""Most-recent BioRender-crediting paper per org, with its publication DATE, so
the app can fire a "recent win -> reach out now" badge (a success-milestone is
the moment to ask for a case study / referral and to expand).

org_texture's top_br_papers are sorted by CITATIONS (impact), so they skew old.
This pull sorts by publication_date DESC instead, to find the freshest win. One
cheap single-page call per org (no cursor paging). Resumable:
cache/recent_wins.json keyed by ror_id.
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
import config as C                                     # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "recent_wins.json")
TEXTURE = os.path.join(C.CACHE_DIR, "org_texture.json")
OA = "https://api.openalex.org/works"
MAIL = "mailto=demand-mapper@example.com"
BIOMED = "C86803240|C71924100"
_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"


def _window_start(years=2):
    t = _dt.date.today()
    try:
        return t.replace(year=t.year - years).isoformat()
    except ValueError:
        return t.replace(year=t.year - years, day=28).isoformat()


def _get(params, tries=6):
    url = OA + "?" + urllib.parse.urlencode(params) + "&" + MAIL
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError:
            if n == tries - 1:
                raise
            time.sleep(min(5.0 * (n + 1), 45))
        except Exception:                              # noqa: BLE001
            if n == tries - 1:
                raise
            time.sleep(1.5 * (n + 1))
    return {}


def recent_win(ror):
    base = ("authorships.institutions.ror:%s,from_publication_date:%s,%s,"
            "fulltext.search:biorender" % (rollup.q(ror), _window_start(), rollup.field(ror, "concepts.id:" + BIOMED)))
    r = _get({"filter": base, "sort": "publication_date:desc", "per-page": 3,
              "select": "id,title,publication_date,cited_by_count,primary_location"})
    out = []
    for w in (r.get("results") or []):
        loc = (w.get("primary_location") or {}).get("source") or {}
        out.append({
            "date": w.get("publication_date"),
            "title": (w.get("title") or "")[:160],
            "cites": w.get("cited_by_count", 0),
            "venue": (loc.get("display_name") or "")[:80],
            "id": w.get("id"),
        })
    return out


def _load(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save(obj):
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, CACHE)


def main(limit=None, only=None):
    tx = _load(TEXTURE)
    # only orgs that actually credit BioRender can have a recent BioRender win
    targets = [(ror, rec) for ror, rec in tx.items() if rec.get("br_works", 0) > 0]
    targets.sort(key=lambda kv: -kv[1].get("br_works", 0))
    if only:
        targets = [(r, v) for r, v in targets if any(o.lower() in (v.get("name") or "").lower() for o in only)]
    if limit:
        targets = targets[:limit]
    cache = _load(CACHE)
    todo = [(r, v) for r, v in targets if r not in cache]
    print("recent-wins: %d BR-using orgs, %d done, %d to go"
          % (len(targets), len(targets) - len(todo), len(todo)), flush=True)
    t0 = time.time()
    for n, (ror, v) in enumerate(todo, 1):
        try:
            cache[ror] = recent_win(ror)
        except Exception as e:                         # noqa: BLE001
            print("  ! %s failed: %s" % ((v.get("name") or ror)[:36], e), flush=True)
            continue
        _save(cache)
        newest = (cache[ror][0]["date"] if cache[ror] else "-")
        if n % 25 == 0 or n == len(todo):
            print("  [%d/%d] %-36s newest %s [%.0fs]"
                  % (n, len(todo), (v.get("name") or ror)[:36], newest, time.time() - t0), flush=True)
        time.sleep(0.15)
    print("done. %d orgs cached." % len(cache), flush=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    main(limit=a.limit, only=a.only)
