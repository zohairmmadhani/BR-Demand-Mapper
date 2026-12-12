"""Enrich each institution with department texture, a schematic-adjusted
penetration denominator, and notable BioRender-crediting papers (peer proof).

For every org (by ROR) over its last-12mo Biology+Medicine output we pull, from
OpenAlex, four cheap single-page / group_by calls (no cursor paging, so none of
the 401 trouble the author-seat pull hit):

  all_works        = total biomed papers (denominator floor)
  br_works         = papers that credit BioRender in full text (= used it)
  schematic_works  = papers whose full text says "schematic" (a conceptual-figure
                     proxy — the HONEST denominator: most biomed papers carry no
                     schematic, so penetration against this is the real rate)
  subfields[]      = per-subfield {all, br} counts -> where BioRender is deep
                     (beachhead) vs high-volume-but-absent (expansion) INSIDE the org
  top_br_papers[]  = the org's most-cited BioRender papers (journal + citations)
                     -> named peer proof for the upsell ("your colleagues, in Nature")

Resumable: one record per ror_id in cache/org_texture.json; a re-run skips done orgs.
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

CACHE = os.path.join(C.CACHE_DIR, "org_texture.json")
OA = "https://api.openalex.org/works"
MAIL = "mailto=demand-mapper@example.com"
BIOMED = "C86803240|C71924100"
TOP_SUBFIELDS = 15                                     # keep the biggest N subfields per org
_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"


def _window_start():
    t = _dt.date.today()
    try:
        return t.replace(year=t.year - 1).isoformat()
    except ValueError:
        return t.replace(year=t.year - 1, day=28).isoformat()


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


def _base(ror):
    return "authorships.institutions.ror:%s,from_publication_date:%s,%s" % (
        rollup.q(ror), _window_start(), rollup.field(ror, "concepts.id:" + BIOMED))


def _count(filt):
    # per-page=1 is fine for a plain count (we only read meta.count)
    return (_get({"filter": filt, "per-page": 1}).get("meta") or {}).get("count", 0)


def _by_subfield(filt):
    # NB: do NOT set per-page=1 here — it truncates group_by to a single bucket.
    # And OpenAlex rejects `select` together with `group_by` (HTTP 400), so we let
    # the (unused) default results array come back and just read group_by + meta.
    r = _get({"filter": filt, "group_by": "primary_topic.subfield.id"})
    out = {}
    for g in (r.get("group_by") or []):
        name = g.get("key_display_name")
        if name and name.lower() != "unknown":
            out[name] = g.get("count", 0)
    total = (r.get("meta") or {}).get("count", 0)
    return out, total


def org_texture(ror):
    base = _base(ror)
    all_sf, all_works = _by_subfield(base)
    time.sleep(0.2)
    br_sf, br_works = _by_subfield(base + ",fulltext.search:biorender")
    time.sleep(0.2)
    schematic_works = _count(base + ",fulltext.search:schematic")
    time.sleep(0.2)
    top = _get({"filter": base + ",fulltext.search:biorender",
                "sort": "cited_by_count:desc", "per-page": 5,
                "select": "id,title,publication_year,cited_by_count,primary_location"})
    papers = []
    for w in (top.get("results") or []):
        loc = (w.get("primary_location") or {}).get("source") or {}
        papers.append({
            "title": (w.get("title") or "")[:160],
            "year": w.get("publication_year"),
            "cites": w.get("cited_by_count", 0),
            "venue": (loc.get("display_name") or "")[:80],
            "id": w.get("id"),
        })
    # merge the two subfield maps into the top-N biggest subfields by total output
    subs = []
    for name in sorted(all_sf, key=lambda k: -all_sf[k])[:TOP_SUBFIELDS]:
        subs.append({"name": name, "all": all_sf[name], "br": br_sf.get(name, 0)})
    return {"ror": ror, "all_works": all_works, "br_works": br_works,
            "schematic_works": schematic_works, "subfields": subs,
            "top_br_papers": papers, "done": True}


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
    pub.sort(key=lambda i: -(i.get("pub_volume") or 0))
    if only:
        pub = [i for i in pub if any(o.lower() in i["name"].lower() for o in only)]
    if limit:
        pub = pub[:limit]
    cache = _load_cache()
    todo = [i for i in pub if cache.get(i["ror_id"], {}).get("done") is not True]
    print("org-texture scrape: %d orgs with papers, %d done, %d to go"
          % (len(pub), len(pub) - len(todo), len(todo)), flush=True)
    t0 = time.time()
    for n, i in enumerate(todo, 1):
        try:
            rec = org_texture(i["ror_id"])
        except Exception as e:                         # noqa: BLE001
            print("  ! %s failed: %s" % (i["name"][:40], e), flush=True)
            continue
        rec["name"] = i["name"]
        cache[i["ror_id"]] = rec
        _save_cache(cache)
        pen = (100.0 * rec["br_works"] / rec["schematic_works"]) if rec["schematic_works"] else 0
        print("  [%d/%d] %-38s schem %5d/%6d  BR %4d  = %4.0f%% of schematic [%.0fs]"
              % (n, len(todo), i["name"][:38], rec["schematic_works"], rec["all_works"],
                 rec["br_works"], pen, time.time() - t0), flush=True)
    print("done. %d orgs cached." % len(cache), flush=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--inst", default=os.path.join(C.DATA_DIR, "institutions.json"))
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    main(a.inst, only=a.only, limit=a.limit)
