"""Field-level peer proof: for each OpenAlex subfield, the most-cited
BioRender-crediting papers across ALL institutions (last ~2 years), each named
to its organisation + journal. This is category-level, NOT per-org: it answers
"how do oncology teams everywhere use BioRender, and who are the big names?" so a
rep can tell one org's oncology group that peer oncology groups already rely on it.

One cheap single-page call per subfield (sorted by citations) — no cursor paging,
so none of the 401 proxy trouble. Resumable: cache/field_wins.json keyed by
subfield name.
"""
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

CACHE = os.path.join(C.CACHE_DIR, "field_wins.json")
OA = "https://api.openalex.org"
MAIL = "mailto=demand-mapper@example.com"
BIOMED = "C86803240|C71924100"
_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"


def _window_start(years=2):
    t = _dt.date.today()
    try:
        return t.replace(year=t.year - years).isoformat()
    except ValueError:
        return t.replace(year=t.year - years, day=28).isoformat()


def _get(path, params, tries=6):
    url = OA + path + "?" + urllib.parse.urlencode(params) + "&" + MAIL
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


def subfield_id_map():
    """name -> short OpenAlex subfield id (e.g. '1306'). ~252 subfields, per-page
    max is 200, so page through."""
    out = {}
    for page in (1, 2):
        r = _get("/subfields", {"per-page": 200, "page": page})
        results = r.get("results") or []
        for s in results:
            nm = s.get("display_name")
            sid = (s.get("id") or "").rstrip("/").split("/")[-1]
            if nm and sid:
                out[nm] = sid
        if len(results) < 200:
            break
    return out


def _paper(w):
    """One BioRender-crediting paper as a mini case study: who, where, how cited,
    and who funded it (OpenAlex `funders`)."""
    loc = (w.get("primary_location") or {}).get("source") or {}
    au = w.get("authorships") or []
    org = ""
    for a in au:
        insts = a.get("institutions") or []
        if insts:
            org = insts[0].get("display_name") or ""
            break
    corr = [a for a in au if a.get("is_corresponding")]
    lead = (corr[-1] if corr else (au[-1] if au else {})).get("author") or {}
    return {
        "title": (w.get("title") or "")[:160],
        "year": w.get("publication_year"),
        "cites": w.get("cited_by_count", 0),
        "venue": (loc.get("display_name") or "")[:80],
        "org": org[:60],
        "id": w.get("doi") or w.get("id"),
        "type": w.get("type") or "",
        "lead": (lead.get("display_name") or "")[:40],
        "funders": [f.get("display_name") for f in (w.get("funders") or []) if f.get("display_name")][:3],
    }


WIN_SELECT = ("id,doi,title,type,publication_year,cited_by_count,"
              "primary_location,authorships,funders")


def field_wins(subfield_id, n=6):
    base = ("from_publication_date:%s,concepts.id:%s,primary_topic.subfield.id:%s,"
            "fulltext.search:biorender" % (_window_start(), BIOMED, subfield_id))
    r = _get("/works", {"filter": base, "sort": "cited_by_count:desc", "per-page": n,
                        "select": WIN_SELECT})
    return [_paper(w) for w in (r.get("results") or [])]


def _load():
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save(obj):
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, CACHE)


def _target_fields():
    """The subfields worth pulling: those with real BioRender usage in our
    org-texture cache (union of everything we might display)."""
    from collections import defaultdict
    tpath = os.path.join(C.CACHE_DIR, "org_texture.json")
    with open(tpath, encoding="utf-8") as f:
        tx = json.load(f)
    br = defaultdict(int)
    for rec in tx.values():
        for s in (rec.get("subfields") or []):
            br[s["name"]] += s.get("br", 0)
    # keep fields with any BR usage, biggest first
    return [nm for nm, c in sorted(br.items(), key=lambda kv: -kv[1]) if c > 0]


def main(limit=None, only=None):
    idmap = subfield_id_map()
    print("subfield id map: %d fields" % len(idmap), flush=True)
    fields = _target_fields()
    if only:
        fields = [f for f in fields if any(o.lower() in f.lower() for o in only)]
    if limit:
        fields = fields[:limit]
    cache = _load()
    todo = [f for f in fields if f not in cache]
    print("field-wins: %d target fields, %d done, %d to go"
          % (len(fields), len(fields) - len(todo), len(todo)), flush=True)
    t0 = time.time()
    for n, nm in enumerate(todo, 1):
        sid = idmap.get(nm)
        if not sid:
            print("  ? no id for %s — skipped" % nm, flush=True)
            cache[nm] = []
            _save(cache)
            continue
        try:
            papers = field_wins(sid)
        except Exception as e:                         # noqa: BLE001
            print("  ! %s failed: %s" % (nm[:36], e), flush=True)
            continue
        cache[nm] = papers
        _save(cache)
        print("  [%d/%d] %-42s %d wins [%.0fs]"
              % (n, len(todo), nm[:42], len(papers), time.time() - t0), flush=True)
        time.sleep(0.2)
    print("done. %d fields cached." % len(cache), flush=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    main(limit=a.limit, only=a.only)
