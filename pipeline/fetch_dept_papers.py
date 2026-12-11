"""Per-org x department representative papers — the raw material for a
semantically-matched case study in the drawer.

For each institution, for its top subfields by paper volume (the beachhead +
expansion departments we display), pull the handful of most-cited recent papers
and keep their titles. build.py then matches those titles, by topic/keyword
overlap, against that field's pre-found "banger" BioRender papers (field_wins)
so the win we show a given org's department is the one closest to what that
group actually researches.

One cheap single-page call per (org, subfield) — sorted by citations, no cursor
paging, so no 401 proxy trouble. Resumable: cache/dept_papers.json keyed by ROR.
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

CACHE = os.path.join(C.CACHE_DIR, "dept_papers.json")
TEXTURE = os.path.join(C.CACHE_DIR, "org_texture.json")
OA = "https://api.openalex.org"
MAIL = "mailto=demand-mapper@example.com"
_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"

TOP_SUBFIELDS = 4          # per org: cover beachhead + expansion departments
PAPERS_PER = 6             # representative recent papers per department


def _window_start(years=3):
    t = _dt.date.today()
    try:
        return t.replace(year=t.year - years).isoformat()
    except ValueError:
        return t.replace(year=t.year - years, day=28).isoformat()


def _get(path, params, tries=5):
    url = OA + path + "?" + urllib.parse.urlencode(params) + "&" + MAIL
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404 or n == tries - 1:
                return {}
            time.sleep(min(4.0 * (n + 1), 30))
        except Exception:                              # noqa: BLE001
            if n == tries - 1:
                return {}
            time.sleep(1.5 * (n + 1))
    return {}


def _subfield_id_map():
    out = {}
    for page in (1, 2):
        r = _get("/subfields", {"per-page": 200, "page": page})
        res = r.get("results") or []
        for s in res:
            nm = s.get("display_name")
            sid = (s.get("id") or "").rstrip("/").split("/")[-1]
            if nm and sid:
                out[nm] = sid
        if len(res) < 200:
            break
    return out


def _ror_bare(ror):
    return (ror or "").rstrip("/").split("/")[-1]


def _dept_papers(ror, sid):
    base = ("institutions.ror:%s,primary_topic.subfield.id:%s,from_publication_date:%s"
            % (rollup.q(ror, bare=True), sid, _window_start()))
    r = _get("/works", {"filter": base, "sort": "cited_by_count:desc",
                        "per-page": PAPERS_PER, "select": "title,cited_by_count"})
    out = []
    for w in (r.get("results") or []):
        t = (w.get("title") or "").strip()
        if t:
            out.append({"t": t[:180], "c": w.get("cited_by_count", 0)})
    return out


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


def main():
    only = None
    if "--only" in sys.argv:
        i = sys.argv.index("--only")
        only = [a.lower() for a in sys.argv[i + 1:] if not a.startswith("--")]
    with open(TEXTURE, encoding="utf-8") as f:
        tx = json.load(f)
    idmap = _subfield_id_map()
    print("subfield id map: %d" % len(idmap), flush=True)

    # order orgs by total paper volume (biggest first = most likely displayed)
    orgs = []
    for ror, rec in tx.items():
        subs = [s for s in (rec.get("subfields") or []) if (s.get("all") or 0) > 0]
        if not subs or not ror:
            continue
        subs.sort(key=lambda s: -(s.get("all") or 0))
        orgs.append((ror, rec.get("name", ""), subs[:TOP_SUBFIELDS]))
    orgs.sort(key=lambda o: -sum(s.get("all", 0) for s in o[2]))
    if only:
        orgs = [o for o in orgs if any(k in o[1].lower() for k in only)]

    cache = _load()
    todo = [o for o in orgs if o[0] not in cache]
    print("dept-papers: %d orgs, %d to do" % (len(orgs), len(todo)), flush=True)
    done = 0
    for ror, name, subs in todo:
        rec = {}
        for s in subs:
            sid = idmap.get(s["name"])
            if not sid:
                continue
            papers = _dept_papers(ror, sid)
            if papers:
                rec[s["name"]] = papers
        cache[ror] = {"name": name, "depts": rec}
        done += 1
        if done % 25 == 0:
            _save(cache)
            print("  %d/%d (%s)" % (done, len(todo), name[:30]), flush=True)
    _save(cache)
    print("dept-papers done: %d orgs cached" % len(cache), flush=True)


if __name__ == "__main__":
    main()
