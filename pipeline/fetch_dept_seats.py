"""Per-org x DEPARTMENT exact seat counts + department-specific preprints.

Upgrades the drawer's per-department numbers from an apportionment (org
headcount split by paper share) to REAL distinct-author headcounts, and finds
the fresh preprints that sit IN each department we want to expand to (not just
preprints in a related modality).

For each institution, for its top subfields by paper volume (the beachhead +
expansion departments we display), we compute — all from OpenAlex, which carries
the institution ROR and a disambiguated author id on every authorship, so the
counts are exact, not fuzzy:

  reach  = distinct researchers (by author id) affiliated with the org (by ROR)
           who authored a biomedical paper IN THAT SUBFIELD in the last 12 months
  have   = distinct such researchers whose paper credited BioRender (fulltext)
  pre    = count of fresh PREPRINTS (bioRxiv/medRxiv etc.) in that subfield at the
           org in the last 12 months — department-specific incoming figure demand

Proxy-safe: basic page=N paging only (OpenAlex base64 cursor is 401'd by the
egress proxy). Page paging caps at 10,000 results; a department rarely exceeds
the per-dept PAGE_CAP below, and where it does the headcount is a floor, which we
mark. Resumable: every finished org is written to cache/dept_seats.json keyed by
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
import config as C                                     # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "dept_seats.json")
TEXTURE = os.path.join(C.CACHE_DIR, "org_texture.json")
OA = "https://api.openalex.org"
MAIL = "mailto=demand-mapper@example.com"             # generic polite-pool contact (non-personal)
_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"
PER = 200
PAGE_CAP = 12               # <=2,400 recent works per dept for the headcount (floor if exceeded)
TOP_SUBFIELDS = 6           # per org: covers the beachhead + expansion depts we display
BIOMED = "C86803240|C71924100"   # Biology + Medicine concepts — BioRender's domain


def _window_start(months=12):
    t = _dt.date.today()
    days = int(months * 30.4)
    return (t - _dt.timedelta(days=days)).isoformat()


WIN12 = _window_start(12)


def _get(params, tries=6):
    url = OA + "/works?" + urllib.parse.urlencode(params) + "&" + MAIL
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            if n == tries - 1:
                raise
            time.sleep(min(5.0 * (n + 1), 45))
        except Exception:                              # noqa: BLE001 — network blip
            if n == tries - 1:
                raise
            time.sleep(1.5 * (n + 1))
    return {}


def _subfield_id_map():
    out = {}
    for page in (1, 2):
        r = _get_path("/subfields", {"per-page": 200, "page": page})
        res = r.get("results") or []
        for s in res:
            nm = s.get("display_name")
            sid = (s.get("id") or "").rstrip("/").split("/")[-1]
            if nm and sid:
                out[nm] = sid
        if len(res) < 200:
            break
    return out


def _get_path(path, params, tries=5):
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


def _ror_bare(ror):
    return (ror or "").rstrip("/").split("/")[-1]


def _unique_authors(ror, sid, extra=None):
    """Distinct author ids affiliated with `ror` on its last-12mo works in
    subfield `sid` (optionally + `extra` filter). Returns ({author: n_papers},
    n_works, capped)."""
    filt = ("authorships.institutions.ror:%s,primary_topic.subfield.id:%s,"
            "from_publication_date:%s,%s" % (rollup.q(ror), sid, WIN12, rollup.field(ror, "concepts.id:" + BIOMED)))
    mem = rollup.members(ror)
    if extra:
        filt += "," + extra
    keys, works, pg, capped = {}, 0, 1, False
    while pg <= PAGE_CAP:
        page = _get({"filter": filt, "per-page": PER, "page": pg,
                     "select": "id,authorships"})
        res = page.get("results") or []
        if not res:
            break
        for w in res:
            works += 1
            for a in (w.get("authorships") or []):
                if any((inst.get("ror") in mem) for inst in (a.get("institutions") or [])):
                    aid = (a.get("author") or {}).get("id")
                    if aid:
                        keys[aid] = keys.get(aid, 0) + 1
        if len(res) < PER:
            break
        pg += 1
        if pg > PAGE_CAP:
            capped = True
        time.sleep(0.15)
    return keys, works, capped


def _count(ror, sid, extra):
    """meta.count of the org's last-12mo works in subfield `sid` + `extra`."""
    filt = ("institutions.ror:%s,primary_topic.subfield.id:%s,from_publication_date:%s,%s"
            % (rollup.q(ror, bare=True), sid, WIN12, extra))
    r = _get({"filter": filt, "per-page": 1, "select": "id"})
    return int((r.get("meta") or {}).get("count") or 0)


def _preprint_count(ror, sid):
    return _count(ror, sid, "type:preprint")


def _review_count(ror, sid):
    # Review articles are the most schematic-dense output a lab makes — a standing,
    # repeating pathway/mechanism-figure need; a strong per-department upsell signal.
    return _count(ror, sid, "type:review")


def scrape_org(ror, subnames, idmap):
    """Raw per-department headcounts PLUS exclusive ones (reach_x / have_x): each
    researcher is assigned to the ONE department they published most papers in
    (ties -> the department listed first, i.e. the larger one), so the exclusive
    counts never count a person twice. "On BioRender" is a property of the person:
    anyone with a BioRender-crediting paper in any of these departments."""
    depts, per, br_people = {}, {}, set()
    for nm in subnames:
        sid = idmap.get(nm)
        if not sid:
            continue
        reach_cnt, works, capped = _unique_authors(ror, sid)
        have_cnt, br_works, _ = _unique_authors(ror, sid, extra="fulltext.search:BioRender")
        have_keys = set(have_cnt) & set(reach_cnt) if reach_cnt else set(have_cnt)
        br_people |= have_keys
        per[nm] = reach_cnt
        reach = len(reach_cnt)
        have = min(len(have_keys), reach) if reach else len(have_keys)
        depts[nm] = {"reach": reach, "have": have, "flip": max(reach - have, 0),
                     "works": works, "br_works": br_works,
                     "preprints": _preprint_count(ror, sid),
                     "reviews": _review_count(ror, sid), "capped": capped}
    order = [nm for nm in subnames if nm in per]
    home = {}                                           # author -> (papers, dept)
    for nm in order:                                    # first listed wins ties
        for aid, k in per[nm].items():
            if aid not in home or k > home[aid][0]:
                home[aid] = (k, nm)
    for nm in order:
        mine = [aid for aid, (_k, d) in home.items() if d == nm]
        depts[nm]["reach_x"] = len(mine)
        depts[nm]["have_x"] = sum(1 for aid in mine if aid in br_people)
    return {"ror": ror, "depts": depts, "done": True, "x": True}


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
        idx = sys.argv.index("--only")
        only = [a.lower() for a in sys.argv[idx + 1:] if not a.startswith("--")]
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    with open(TEXTURE, encoding="utf-8") as f:
        tx = json.load(f)
    idmap = _subfield_id_map()
    print("subfield id map: %d" % len(idmap), flush=True)

    # build work list: each org -> its top TOP_SUBFIELDS subfields by paper volume
    orgs = []
    for ror, rec in tx.items():
        subs = rec.get("subfields") or []
        subs = [s for s in subs if (s.get("all") or 0) > 0]
        subs.sort(key=lambda s: -(s.get("all") or 0))
        subnames = [s["name"] for s in subs[:TOP_SUBFIELDS] if s.get("name") in idmap]
        if subnames:
            orgs.append((ror, rec.get("name", ""), subnames,
                         sum(s.get("all", 0) for s in subs)))
    orgs.sort(key=lambda t: -t[3])                      # biggest orgs first
    if only:
        orgs = [o for o in orgs if any(q in o[1].lower() for q in only)]
    if limit:
        orgs = orgs[:limit]

    cache = _load()
    total = len(orgs)
    done_already = sum(1 for o in orgs if cache.get(o[0], {}).get("x"))
    print("orgs to scrape: %d (already done: %d)" % (total, done_already), flush=True)
    import threading
    from concurrent.futures import ThreadPoolExecutor
    lock, t0, state = threading.Lock(), time.time(), {"n": done_already}
    todo = [o for o in orgs if not cache.get(o[0], {}).get("x")]

    def work(o):
        ror, name, subnames, _vol = o
        try:
            rec = scrape_org(ror, subnames, idmap)
            rec["name"] = name
            with lock:
                cache[ror] = rec
                _save(cache)
                state["n"] += 1
                print("[%d/%d] %s - %d depts, %d exclusive seats (%.0fs)"
                      % (state["n"], total, name[:40], len(rec["depts"]),
                         sum(d.get("reach_x", 0) for d in rec["depts"].values()),
                         time.time() - t0), flush=True)
        except Exception as e:                          # noqa: BLE001
            print("%s - ERROR %s" % (name[:40], e), flush=True)

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(work, todo))
    print("DONE - %d orgs exclusive" % sum(1 for v in cache.values() if v.get("x")), flush=True)


if __name__ == "__main__":
    main()
