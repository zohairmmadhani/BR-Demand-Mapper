"""
fetch_sources.py — THE DOWNLOADER (multi-layer "Visual Bottleneck Radar").

Pulls every real public dataset into pipeline/cache/ so builds are reproducible
and offline after the first run. All network access lives in this file; build.py
is pure offline logic on top of these caches.

Layers (each cached independently; a failure in one never loses the others):
  corrections.json  Europe PMC    figure/visual corrections & errata
  retractions.json  Crossref      retractions (Retraction Watch via Crossref)
  inpress.json      Crossref      just-accepted / in-press papers
  patents.json      USPTO ODP     biotech applications with drawing objections
  geocode.json      ROR           affiliation/applicant string -> institution
  enrich.json       EPMC + NIH    publication volume, BioRender usage, NIH $

Each trigger record has a uniform shape:
  {type, org_key, date, title, venue, ref, ref_kind, figure_measured, extra}

Usage:   python3 fetch_sources.py          (uses cache where present)
         FORCE=1 python3 fetch_sources.py  (ignore cache, refetch everything)
"""

from __future__ import annotations
import csv
import io
import json
import os
import re
import signal
import ssl
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter

import config as C

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
ROR = "https://api.ror.org/v2/organizations"
CROSSREF = "https://api.crossref.org/works"
USPTO = "https://api.uspto.gov/api/v1/patent/applications/search"
NIH = "https://api.reporter.nih.gov/v2/projects/search"
CTGOV = "https://clinicaltrials.gov/api/v2/studies"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_FRAMES = "https://data.sec.gov/api/xbrl/frames/us-gaap"
# Retraction Watch Database, distributed openly by Crossref Labs. Carries a
# structured reason taxonomy (incl. a family of image/figure reason codes) that
# the plain Crossref update records do NOT, letting us isolate figure-CAUSED
# retractions. The endpoint requires any mailto; we send a generic one, never
# the user's own address.
RW_DATA = "https://api.labs.crossref.org/data/retractionwatch"
RW_CONTACT = "demand-mapper@example.com"

FORCE = os.environ.get("FORCE") == "1"
_CA = "/root/.ccr/ca-bundle.crt"
_SSL = ssl.create_default_context(cafile=_CA) if os.path.exists(_CA) else ssl.create_default_context()


# --------------------------------------------------------------------------
# HTTP (GET + POST) with retries, 429/503 backoff, per-host polite delay
# --------------------------------------------------------------------------
# A HARD wall-clock deadline per request. urllib's own timeout is PER socket
# read, so a server that trickles one byte at a time keeps resetting it and the
# call hangs forever (we hit exactly that on slow Crossref/Europe PMC responses).
# SIGALRM fires regardless of socket activity, guaranteeing we give up and retry.
class _HardTimeout(Exception):
    pass


def _on_alarm(signum, frame):  # noqa: ARG001
    raise _HardTimeout()


signal.signal(signal.SIGALRM, _on_alarm)


def _request(url, host, data=None, headers=None, tries=None, hard=45, sock=30):
    hdrs = {"User-Agent": C.USER_AGENT}
    if headers:
        hdrs.update(headers)
    tries = tries if tries is not None else C.FETCH["max_retries"]
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs,
                                         method="POST" if data else "GET")
            signal.alarm(int(hard))  # hard deadline for the whole urlopen+read
            try:
                with urllib.request.urlopen(req, timeout=sock, context=_SSL) as r:
                    body = r.read().decode("utf-8", "replace")
            finally:
                signal.alarm(0)       # always clear the alarm
            time.sleep(C.FETCH["delay"].get(host, 0.4))
            return json.loads(body)
        except urllib.error.HTTPError as e:  # noqa: PERF203
            last = e
            if e.code in (401, 403):
                raise  # auth problem — surface immediately (e.g. missing key)
            if e.code in (429, 503, 502, 500):
                time.sleep(3.0 * (attempt + 1))  # ride out throttling / blips
            else:
                time.sleep(1.5 * (attempt + 1))
        except _HardTimeout as e:
            last = f"hard timeout after {hard}s"
            # no extra sleep — we already waited the full deadline
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"request failed after retries: {url}\n  last: {last}")


def _request_bytes(url, host, headers=None, tries=3, hard=240, sock=120):
    """Like _request but returns raw bytes (for bulk zip/file downloads), not JSON.
    Same hard wall-clock deadline via SIGALRM so a trickling transfer can't hang."""
    hdrs = {"User-Agent": C.USER_AGENT}
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=hdrs, method="GET")
            signal.alarm(int(hard))
            try:
                with urllib.request.urlopen(req, timeout=sock, context=_SSL) as r:
                    data = r.read()
            finally:
                signal.alarm(0)
            time.sleep(C.FETCH["delay"].get(host, 0.4))
            return data
        except _HardTimeout:
            last = f"hard timeout after {hard}s"
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"byte request failed after retries: {url}\n  last: {last}")


def _get(url, params, host, **kw):
    return _request(f"{url}?{urllib.parse.urlencode(params)}", host, **kw)


def _post(url, body, host, headers=None, **kw):
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    return _request(url, host, data=json.dumps(body).encode("utf-8"), headers=hdrs, **kw)


def _load(name):
    path = os.path.join(C.CACHE_DIR, name)
    if os.path.exists(path) and not FORCE:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def _save(name, obj):
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    with open(os.path.join(C.CACHE_DIR, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


# DOI -> affiliation lookups (for attributing Crossref triggers), cached
_DOI_AFF = _load("doi_affiliation.json") or {}


def _epmc_affiliation_by_doi(doi):
    if not doi:
        return None
    if doi in _DOI_AFF:
        return _DOI_AFF[doi]
    try:
        # best-effort attribution: few tries, short hard deadline — never block
        # the whole pipeline on one slow DOI lookup.
        page = _get(EPMC, {"query": f'DOI:"{doi}"', "format": "json",
                           "resultType": "core", "pageSize": 1}, "europepmc",
                    tries=2, hard=18, sock=15)
        r = (page.get("resultList") or {}).get("result") or [{}]
        aff = r[0].get("affiliation")
    except Exception:  # noqa: BLE001
        aff = None
    _DOI_AFF[doi] = aff
    return aff


def _figure_terms_hit(text):
    t = (text or "").lower()
    return any(term in t for term in C.FIGURE_TERMS)


# ==========================================================================
# LAYER 1 — figure corrections / errata (Europe PMC)
# ==========================================================================
def _epmc_pages(query, result_type, target):
    cursor, got, seen = "*", 0, set()
    while got < target:
        try:
            page = _get(EPMC, {"query": query, "format": "json",
                               "pageSize": C.FETCH["page_size"],
                               "resultType": result_type, "cursorMark": cursor}, "europepmc")
        except Exception as e:  # noqa: BLE001
            print(f"      ! page failed ({e}); stopping with {got}")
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
        if not cursor or cursor in seen:
            break
        seen.add(cursor)


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _extract_contact(rec):
    """Pull the corresponding author's name + public email from an EPMC core
    record. These are the contact details the authors themselves printed in
    the paper so readers can reach them; we only surface what is already
    public. Returns {name, email} with None where not found. No extra request:
    the record is one the corrections fetch already downloaded.
    """
    authors = ((rec.get("authorList") or {}).get("author")) or []
    name = email = None
    # Prefer an author explicitly flagged corresponding; else first author
    # that carries an email; else first author with a name.
    for a in authors:
        flag = str(a.get("authorCorrespondenceStatus") or a.get("corresponding") or "").lower()
        em = a.get("email")
        if not em:
            # EPMC sometimes tucks the email inside the affiliation string.
            aff = a.get("affiliation") or ""
            m = _EMAIL_RE.search(aff) if isinstance(aff, str) else None
            em = m.group(0) if m else None
        is_corr = flag in ("y", "yes", "true", "1") or a.get("authorCorrespondenceStatus") == "Y"
        if is_corr and em:
            return {"name": a.get("fullName"), "email": em}
        if email is None and em:
            name, email = a.get("fullName"), em
    if email:
        return {"name": name, "email": email}
    # Last resort: scan the record-level affiliation / correspondence text.
    for key in ("affiliation",):
        txt = rec.get(key)
        if isinstance(txt, str):
            m = _EMAIL_RE.search(txt)
            if m:
                first = authors[0].get("fullName") if authors else None
                return {"name": first, "email": m.group(0)}
    first = authors[0].get("fullName") if authors else None
    return {"name": first, "email": None}


def _corr_query(figure_only=False, terms=None):
    base = (f'(PUB_TYPE:"Published Erratum" OR TITLE:"Correction" OR TITLE:"Corrigendum" '
            f'OR TITLE:"Author Correction" OR TITLE:"Publisher Correction") '
            f'AND FIRST_PDATE:[{C.WINDOW_START} TO {C.WINDOW_END}]')
    extra = terms if terms is not None else (C.FIGURE_TERMS if figure_only else None)
    if extra:
        joined = " OR ".join(f'"{t}"' for t in extra)
        base = f"({base}) AND ({joined})"
    return base


def _biorender_terms_hit(text):
    t = (text or "").lower()
    return any(term in t for term in C.BIORENDER_TERMS)


def fetch_biorender_correction_dois():
    """DOIs of corrections whose notice is about a BIORENDER-ADDRESSABLE visual
    (schematic / mechanism-pathway diagram / graphical abstract / illustration) —
    the subset BioRender could actually have made. Same EPMC full-text approach as
    figure_ids, but AND-ing only BIORENDER_TERMS, and read as DOIs so it can be
    joined to the cached corrections. Cached once."""
    cached = _load("biorender_correction_dois.json")
    if cached is not None:
        print(f"  [cache] biorender-addressable correction DOIs: {len(cached)}")
        return {_norm_doi(d) for d in cached}
    # Cover the FULL BioRender-addressable universe (~5k) with the light "lite"
    # result type (fast, and it carries the DOI), so the membership test on our
    # corrections sample is complete rather than a capped slice.
    print("  corrections: fetching full BioRender-addressable DOI universe...")
    dois = set()
    for rec in _epmc_pages(_corr_query(terms=C.BIORENDER_TERMS), "lite", 6000):
        d = rec.get("doi")
        if d:
            dois.add(_norm_doi(d))
    _save("biorender_correction_dois.json", sorted(dois))
    print(f"    -> {len(dois)} BioRender-addressable correction DOIs")
    return dois


def _annotate_biorender(records):
    """Flag each correction `biorender_helpable`: the notice is about a figure AND
    that figure is the kind BioRender makes. True when the DOI is in the
    BioRender-addressable set OR the title names a BioRender-type visual. This is
    the honest 'could BioRender have helped?' gate on the scored demand signal."""
    br = fetch_biorender_correction_dois()
    n = 0
    for r in records:
        hit = (_norm_doi(r.get("ref")) in br) or _biorender_terms_hit(r.get("title"))
        r["biorender_helpable"] = bool(hit)
        if hit:
            n += 1
    _save("corrections.json", records)
    print(f"    corrections: {n} BioRender-addressable (scored demand subset)")
    return records


def fetch_corrections():
    cached = _load("corrections.json")
    if cached is not None:
        print(f"  [cache] corrections: {len(cached)}")
        return _annotate_biorender(cached)
    fid = _load("figure_ids.json")
    if fid is not None:
        figure_ids = {tuple(x) for x in fid}
    else:
        print("  corrections: fetching figure-term IDs...")
        figure_ids = set()
        for rec in _epmc_pages(_corr_query(True), "idlist", C.FETCH["corrections_target"]):
            figure_ids.add((rec.get("source"), rec.get("id")))
        _save("figure_ids.json", [list(x) for x in figure_ids])
    print("  corrections: fetching records...")
    out = []
    for rec in _epmc_pages(_corr_query(False), "core", C.FETCH["corrections_target"]):
        key = (rec.get("source"), rec.get("id"))
        aff = rec.get("affiliation") or ((rec.get("authorList") or {}).get("author") or [{}])[0].get("affiliation")
        title = rec.get("title") or ""
        contact = _extract_contact(rec)
        out.append({
            "type": "correction", "org_key": aff,
            "date": rec.get("firstPublicationDate") or rec.get("electronicPublicationDate"),
            "title": title,
            "venue": ((rec.get("journalInfo") or {}).get("journal") or {}).get("title"),
            "ref": rec.get("doi"), "ref_kind": "doi",
            "figure_measured": (key in figure_ids) or _figure_terms_hit(title),
            "contact_name": contact["name"],
            "contact_email": contact["email"],
            "extra": {"open_access": rec.get("isOpenAccess") == "Y"},
        })
        if len(out) % 400 == 0:
            _save("corrections.json", out)
    _save("corrections.json", out)
    print(f"    -> {len(out)} corrections")
    return _annotate_biorender(out)


# --------------------------------------------------------------------------
# Crossref deep paging via cursor — many SMALL requests instead of one huge,
# slow one (a single rows=1000 call can hang on a trickled response). Each page
# is ~100 rows, so it completes fast; we print progress and stop at the target.
# --------------------------------------------------------------------------
def _crossref_cursor(filter_str, select, target, label, rows=100):
    items = []
    cursor = "*"
    max_pages = (target // rows) + 2
    for page in range(max_pages):
        try:
            resp = _get(CROSSREF, {
                "filter": filter_str, "rows": rows, "cursor": cursor,
                "select": select,
            }, "crossref")
        except Exception as e:  # noqa: BLE001
            print(f"    ! {label}: page {page} failed ({e}); keeping {len(items)} so far", flush=True)
            break
        msg = resp.get("message", {})
        batch = msg.get("items", []) or []
        items.extend(batch)
        cursor = msg.get("next-cursor")
        print(f"    {label}: {len(items)} fetched...", flush=True)
        if not batch or not cursor or len(items) >= target:
            break
    return items[:target]


# ==========================================================================
# LAYER 2 — retractions (Crossref / Retraction Watch)
# ==========================================================================
def _norm_doi(d):
    return (d or "").strip().lower().replace("https://doi.org/", "").replace("http://doi.org/", "")


def fetch_retraction_reasons():
    """Retraction Watch reason taxonomy (open via Crossref Labs). Returns
    {normalised_doi: [image_reason, ...]} for every record that carries at least
    one IMAGE/figure reason (duplication of image, manipulation of images, error
    in image, falsification/fabrication of image, concerns about image, …). Keyed
    by BOTH the retraction-notice DOI and the original-paper DOI, so a retraction
    we already have can be matched on either. This is what lets us flag figure-
    CAUSED retractions — a far more precise 'their visuals failed' signal than a
    title keyword scan. Cached; downloads the ~66 MB CSV only on a cold run."""
    cached = _load("rw_figure_reasons.json")
    if cached is not None:
        print(f"  [cache] RW figure reasons: {len(cached)} DOIs")
        return cached
    print("  retraction reasons: downloading Retraction Watch DB (Crossref Labs)...", flush=True)
    try:
        raw = _request_bytes(f"{RW_DATA}?{RW_CONTACT}", "crossref-labs")
    except Exception as e:  # noqa: BLE001
        print(f"    ! RW download failed ({e}); figure-caused retractions unavailable")
        _save("rw_figure_reasons.json", {})
        return {}
    out = {}
    rdr = csv.DictReader(io.StringIO(raw.decode("utf-8", "replace")))
    for row in rdr:
        reasons = [x.strip().lstrip("+").strip()
                   for x in (row.get("Reason") or "").split(";") if x.strip()]
        img = [r for r in reasons if "image" in r.lower()]
        if not img:
            continue
        for key in (row.get("RetractionDOI"), row.get("OriginalPaperDOI")):
            k = _norm_doi(key)
            if k and k != "unavailable":
                out[k] = img
    _save("rw_figure_reasons.json", out)
    print(f"    -> {len(out)} DOIs with an image/figure retraction reason")
    return out


def fetch_retractions():
    cached = _load("retractions.json")
    if cached is not None:
        out = cached
        print(f"  [cache] retractions: {len(out)}")
        return _annotate_figure_caused(out)
    print("  retractions: fetching from Crossref (cursor-paged)...", flush=True)
    out, lookups = [], 0
    items = _crossref_cursor(
        filter_str=f"update-type:retraction,from-update-date:{C.WINDOW_START}",
        select="DOI,title,update-to,container-title,author,published",
        target=C.FETCH["retractions_target"], label="retractions")
    if not items:
        _save("retractions.json", [])
        return []
    for it in items:
        authors = it.get("author") or []
        aff = None
        for a in authors:
            if a.get("affiliation"):
                aff = a["affiliation"][0].get("name")
                break
        # fall back: look up the ORIGINAL paper's affiliation via update-to DOI
        if not aff and lookups < C.FETCH["attribution_lookup_cap"]:
            orig = (it.get("update-to") or [{}])[0].get("DOI")  # Retraction-Watch link to original
            aff = _epmc_affiliation_by_doi(orig)
            lookups += 1
        dp = (it.get("published") or {}).get("date-parts") or [[None]]
        date = "-".join(f"{p:02d}" if i else str(p) for i, p in enumerate(dp[0]) if p)
        title = (it.get("title") or ["Retraction"])[0]
        out.append({
            "type": "retraction", "org_key": aff, "date": date or C.WINDOW_START,
            "title": title, "venue": (it.get("container-title") or [None])[0],
            "ref": it.get("DOI"), "ref_kind": "doi",
            "figure_measured": _figure_terms_hit(title), "extra": {},
        })
        if len(out) % 200 == 0:
            _save("retractions.json", out)
            _save("doi_affiliation.json", _DOI_AFF)
    _save("doi_affiliation.json", _DOI_AFF)
    _save("retractions.json", out)
    print(f"    -> {len(out)} retractions ({sum(1 for r in out if r['org_key'])} attributed)")
    return _annotate_figure_caused(out)


def _is_duplication(reason):
    r = (reason or "").lower()
    return "duplicat" in r and "image" in r      # "Duplication of/in Image"


def _annotate_figure_caused(records):
    """Tag each retraction by joining its DOI to the Retraction Watch reason set.
    figure_caused — the SCORED signal — is now narrowed to the single reason
    'Duplication of/in Image' (a reused / copy-pasted / relabelled figure panel:
    a figure-WORKFLOW failure, the most on-message and least accusatory). The
    broader image reasons (manipulation, falsification, error) are kept on the
    record as `image_reasons` for context/display, but do NOT drive the score."""
    reasons = fetch_retraction_reasons()
    if not reasons:
        for r in records:
            r.setdefault("figure_caused", False)
            r.setdefault("image_reasons", [])
            r.setdefault("reasons", [])
        return records
    ndup = nimg = 0
    for r in records:
        img = reasons.get(_norm_doi(r.get("ref"))) or []
        dup = [x for x in img if _is_duplication(x)]
        r["image_reasons"] = img            # all image reasons (context only)
        r["figure_caused"] = bool(dup)      # SCORED: image-duplication only
        r["reasons"] = dup                  # what the drawer flag shows
        if img:
            r["figure_measured"] = True
            nimg += 1
        if dup:
            ndup += 1
    _save("retractions.json", records)
    print(f"    retractions: {ndup} image-DUPLICATION (scored) of {nimg} with any image reason")
    return records


# ==========================================================================
# LAYER 3 — in-press / just-accepted papers (Crossref)
# ==========================================================================
def fetch_inpress():
    cached = _load("inpress.json")
    if cached is not None:
        print(f"  [cache] in-press: {len(cached)}")
        return cached
    print("  in-press: fetching just-accepted papers from Crossref (cursor-paged)...", flush=True)
    out = []
    items = _crossref_cursor(
        filter_str=(f"from-accepted-date:{C.WINDOW_START},until-accepted-date:{C.WINDOW_END},"
                    f"type:journal-article"),
        select="DOI,title,author,container-title,accepted,funder",
        target=C.FETCH["inpress_target"], label="in-press")
    for n, it in enumerate(items, 1):
        aff = None
        for a in (it.get("author") or []):
            if a.get("affiliation"):
                aff = a["affiliation"][0].get("name")
                break
        if not aff:
            continue
        dp = (it.get("accepted") or {}).get("date-parts") or [[None]]
        date = "-".join(f"{p:02d}" if i else str(p) for i, p in enumerate(dp[0]) if p)
        out.append({
            "type": "in_press", "org_key": aff, "date": date,
            "title": (it.get("title") or ["Accepted article"])[0],
            "venue": (it.get("container-title") or [None])[0],
            "ref": it.get("DOI"), "ref_kind": "doi", "figure_measured": False,
            "extra": {"funded": bool(it.get("funder"))},
        })
        if n % 500 == 0:
            _save("inpress.json", out)
    _save("inpress.json", out)
    print(f"    -> {len(out)} in-press papers (with affiliation)", flush=True)
    return out


# ==========================================================================
# LAYER — preprints (bioRxiv / medRxiv): the earliest public demand signal.
# A just-posted preprint needs figures / a graphical abstract within weeks.
# The API prints a corresponding-author institution on every record, which we
# attribute (exact / normalised name) to an org already on the map — reusing
# the ROR geocoding the other layers already did (no extra ROR calls).
# ==========================================================================
def _preprint_org_index(geo):
    """normalized org name -> a representative org_key that already resolves."""
    idx = {}
    for k, v in geo.items():
        if not (v and v.get("ror_id") and v.get("lat") is not None and v.get("name")):
            continue
        n = C.normalize_company_name(v["name"])
        if len(n.split()) >= 2 and n not in idx:
            idx[n] = k
    return idx


def _attribute_preprint(inst, idx, known):
    if not inst:
        return None
    for seg in inst.split(","):                       # exact match on a segment
        n = C.normalize_company_name(seg)
        if n in idx:
            return idx[n]
    whole = " " + C.normalize_company_name(inst) + " "  # known org name as substring
    for k in known:                                   # longest (most specific) first
        if " " + k + " " in whole:
            return idx[k]
    return None


def fetch_preprints():
    cached = _load("preprints.json")
    if cached is not None:
        print(f"  [cache] preprints: {len(cached)}")
        return enrich_complex_preprints(cached)
    geo = _load("geocode.json") or {}
    if not geo:
        print("  preprints: geocode.json not built yet — skipping this run")
        return []
    idx = _preprint_org_index(geo)
    known = sorted(idx.keys(), key=len, reverse=True)
    print(f"  preprints: bioRxiv/medRxiv {C.PREPRINT_START}..{C.PREPRINT_END}, "
          f"attributing to {len(idx)} mapped orgs...", flush=True)
    seen = {}                                          # doi -> record (latest version)
    scanned = 0
    for server in C.PREPRINT_SERVERS:
        page = 0
        while page < C.PREPRINT_MAX_PAGES:
            url = f"{C.PREPRINT_API}/{server}/{C.PREPRINT_START}/{C.PREPRINT_END}/{page * 30}"
            try:
                d = _request(url, "biorxiv", tries=3, hard=40, sock=30)
            except Exception as e:  # noqa: BLE001
                print(f"    ! {server} page {page}: {e}")
                break
            coll = d.get("collection", [])
            if not coll:
                break
            for c in coll:
                scanned += 1
                inst = (c.get("author_corresponding_institution") or "").strip()
                ok = _attribute_preprint(inst, idx, known)
                if not ok:
                    continue
                doi = (c.get("doi") or "").strip()
                date = (c.get("date") or "")[:10]
                key = doi or ((c.get("title") or "") + date)
                prev = seen.get(key)
                if prev and date <= prev["date"]:
                    continue
                seen[key] = {
                    "type": "preprint", "org_key": ok, "date": date,
                    "title": c.get("title") or "Preprint",
                    "venue": "bioRxiv" if server == "biorxiv" else "medRxiv",
                    "ref": doi or None, "ref_kind": "doi", "figure_measured": False,
                    "extra": {"category": c.get("category"),
                              "corresponding_institution": inst},
                }
            page += 1
            if page % 50 == 0:
                _save("preprints.json", list(seen.values()))
                print(f"    ...{server} {page} pages, {len(seen)} kept / {scanned} scanned", flush=True)
        print(f"    {server}: {page} pages scanned", flush=True)
    out = list(seen.values())
    _save("preprints.json", out)
    print(f"    -> {len(out)} attributed preprints (deduped) from {scanned} scanned", flush=True)
    return enrich_complex_preprints(out)


# --- complex-modality preprint enrichment: version history, dates, contact ---
_PRE_MODALITY = {f: [k.lower() for k in kws] for f, kws in C.MODALITY_TERMS.items()}
# whole-word matching, so "bite" does not fire on "trilobite"
_PRE_MODALITY_RX = {f: re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % "|".join(re.escape(k.strip()) for k in kws))
                    for f, kws in _PRE_MODALITY.items()}
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _text_modalities(*texts):
    blob = " ".join(t for t in texts if t).lower()
    return sorted(f for f, rx in _PRE_MODALITY_RX.items() if rx.search(blob))


def _scrape_corr_email(jatsxml_url):
    """Best-effort corresponding-author email from a preprint's JATS XML. The
    bioRxiv API does NOT expose an email, so we read it from the public XML the
    authors themselves published, preferring an address inside a <corresp> block.
    Returns '' when none is found (so we don't retry)."""
    if not jatsxml_url:
        return ""
    try:
        raw = _request_bytes(jatsxml_url, "biorxiv", tries=2, hard=30, sock=25).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    m = re.search(r"<corresp.*?</corresp>", raw, re.S)
    found = _EMAIL_RE.findall(m.group(0)) if m else []
    if not found:
        found = _EMAIL_RE.findall(raw)
    return found[0] if found else ""


def enrich_complex_preprints(records, email_cap=150):
    """For the COMPLEX-MODALITY preprints (the scored subset) pull bioRxiv/medRxiv
    version history so a rep knows the timing: n_versions, the v1 date (when the
    science first went public), the latest version + its date (a v2/v3 means the
    figures are being redone right now), whether it has been published in a journal
    yet (window still open?), the corresponding author + institution, a direct link,
    and a best-effort email. Bounded to the complex-modality subset and cached."""
    cache = _load("preprint_enrich.json") or {}
    targets = [r for r in records if r.get("ref") and _text_modalities(r.get("title"))]
    print(f"  preprints: enriching {len(targets)} complex-modality preprints (versions/dates/contact)...", flush=True)
    emailed = 0
    for i, r in enumerate(targets, 1):
        doi = _norm_doi(r.get("ref"))
        server = "biorxiv" if r.get("venue") == "bioRxiv" else "medrxiv"
        info = cache.get(doi)
        if info is None:
            try:
                d = _request(f"{C.PREPRINT_API}/{server}/{doi}", "biorxiv", tries=2, hard=35, sock=25)
                coll = d.get("collection") or []
            except Exception:  # noqa: BLE001
                coll = []
            if coll:
                vers = sorted(coll, key=lambda c: int(c.get("version") or 0))
                last = vers[-1]
                pub = last.get("published")
                info = {
                    "n_versions": len(coll),
                    "v1_date": (vers[0].get("date") or "")[:10],
                    "latest_version": last.get("version"),
                    "latest_date": (last.get("date") or "")[:10],
                    "authors": last.get("authors"),            # full author list (always present)
                    "corr_author": last.get("author_corresponding"),
                    "corr_inst": last.get("author_corresponding_institution"),
                    "published_doi": pub if pub and pub != "NA" else None,
                    "link": f"https://www.{server}.org/content/{doi}v{last.get('version')}",
                    "jatsxml": last.get("jatsxml"),
                    "corr_email": None,
                }
            else:
                info = {"n_versions": 1, "link": None, "jatsxml": None, "corr_email": ""}
            cache[doi] = info
            if i % 40 == 0:
                _save("preprint_enrich.json", cache)
        if not info.get("corr_email") and info.get("jatsxml") and emailed < email_cap:
            info["corr_email"] = _scrape_corr_email(info["jatsxml"])
            emailed += 1
            cache[doi] = info
        ex = r.setdefault("extra", {})
        for k in ("n_versions", "v1_date", "latest_version", "latest_date", "authors", "corr_author",
                  "corr_inst", "published_doi", "link", "corr_email"):
            if info.get(k) is not None:
                ex[k] = info[k]
    _save("preprint_enrich.json", cache)
    _save("preprints.json", records)
    gotmail = sum(1 for r in targets if (r.get("extra") or {}).get("corr_email"))
    print(f"    preprints enriched; {gotmail} with an email ({emailed} XML scrapes this run)", flush=True)
    return records


# ==========================================================================
# LAYER 4 — USPTO drawing objections (ODP; needs free API key)
# ==========================================================================
def _within_window(date_str):
    return bool(date_str) and (C.WINDOW_START <= date_str[:10] <= C.WINDOW_END)


def fetch_patents():
    cached = _load("patents.json")
    done = set(_load("patents_progress.json") or [])
    # Fully done already? (every planned page scanned, and we have a cache)
    planned = {f"{u}:{p}" for u in C.USPTO_ART_UNITS for p in range(C.FETCH["uspto_pages_per_unit"])}
    if cached is not None and planned <= done:
        print(f"  [cache] patents: {len(cached)} (all {len(planned)} pages scanned)")
        return cached
    out = cached or []
    seen_refs = {r.get("ref") for r in out}
    print(f"  patents: scanning USPTO biotech apps (TC 1600), resumable "
          f"[{len(done)}/{len(planned)} pages already done]...")
    key_missing = False
    pages_this_run = 0
    for unit in C.USPTO_ART_UNITS:
        if key_missing:
            break
        for pg in range(C.FETCH["uspto_pages_per_unit"]):
            tag = f"{unit}:{pg}"
            if tag in done:
                continue
            body = {"q": f"applicationMetaData.groupArtUnitNumber:{unit}",
                    "sort": [{"field": "applicationMetaData.filingDate", "order": "desc"}],
                    "pagination": {"offset": pg * C.FETCH["uspto_page_size"],
                                   "limit": C.FETCH["uspto_page_size"]}}
            try:
                resp = _post(USPTO, body, "uspto")
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    print("    ! USPTO auth error — no/invalid ODP API key. Skipping patent layer.")
                    key_missing = True
                    break
                print(f"    ! USPTO page error ({e}); skipping unit {unit} page {pg}")
                continue
            except Exception as e:  # noqa: BLE001
                print(f"    ! USPTO error ({e}); skipping unit {unit} page {pg}")
                continue
            recs = resp.get("patentFileWrapperDataBag") or []
            done.add(tag)
            pages_this_run += 1
            if not recs:
                # no more apps in this unit — mark the rest of its pages done
                for rest in range(pg, C.FETCH["uspto_pages_per_unit"]):
                    done.add(f"{unit}:{rest}")
                break
            for w in recs:
                md = w.get("applicationMetaData") or {}
                apps = md.get("applicantBag") or []
                if not apps:
                    continue
                ap = apps[0]
                addr = (ap.get("correspondenceAddressBag") or [{}])[0]
                # find a drawing-objection event within the window
                draw_ev = None
                oa_count = 0
                for e in (w.get("eventDataBag") or []):
                    code = e.get("eventCode") or ""
                    desc = (e.get("eventDescriptionText") or "")
                    dl = desc.lower()
                    if code in C.USPTO_OA_CODES:
                        oa_count += 1
                    is_draw = (code in C.USPTO_DRAWING_EVENT_CODES
                               or ("drawing" in dl and any(p in dl for p in ("correct", "replace", "object", "informal")))
                               or "corrected application papers" in dl)
                    if is_draw and _within_window(e.get("eventDate")):
                        if draw_ev is None or (e.get("eventDate") or "") > (draw_ev.get("eventDate") or ""):
                            draw_ev = e
                if not draw_ev:
                    continue  # only keep applications with a real drawing objection
                ref = w.get("applicationNumberText")
                if ref in seen_refs:
                    continue
                seen_refs.add(ref)
                out.append({
                    "type": "patent_drawing",
                    "org_key": ap.get("applicantNameText"),
                    "date": draw_ev.get("eventDate"),
                    "title": md.get("inventionTitle"),
                    "venue": f"USPTO art unit {unit}",
                    "ref": w.get("applicationNumberText"), "ref_kind": "appnum",
                    "figure_measured": True,  # by definition this trigger is about drawings
                    "extra": {
                        "event_code": draw_ev.get("eventCode"),
                        "event_desc": draw_ev.get("eventDescriptionText"),
                        "art_unit": unit, "office_actions": oa_count,
                        "country": addr.get("countryName"), "country_code": addr.get("countryCode"),
                        "city": addr.get("cityName"),
                    },
                })
            if pages_this_run % 10 == 0:          # checkpoint periodically
                _save("patents.json", out)
                _save("patents_progress.json", sorted(done))
    _save("patents.json", out)
    _save("patents_progress.json", sorted(done))
    print(f"    -> {len(out)} applications with drawing objections "
          f"({pages_this_run} pages scanned this run)")
    return out


# ==========================================================================
# GEOCODE — every distinct org string -> a canonical institution (ROR v2)
# ==========================================================================
# ==========================================================================
# DEMAND SIDE — ClinicalTrials.gov modality pipeline momentum
# For each complex modality we pull its trials (newest start first, within the
# window) and credit the LEAD SPONSOR. An org launching these trials now is a
# "rising demand" account — exactly where bespoke figure work will be needed.
# ==========================================================================
def _ct_contacts(cl):
    """The people a rep would actually reach out to for one trial, straight off the
    public ClinicalTrials.gov record — no inference, no enrichment:
      - central contact(s): the "contact us about this study" person, usually with
        a direct email / phone (present on most actively recruiting trials)
      - overall official(s): the principal investigator / study director — the
        scientific owner whose figures the readout will need.
    Central (contactable) first, then the PI; dedup by name; at most two."""
    out, seen = [], set()

    def add(name, role, email=None, phone=None, aff=None):
        name = (name or "").strip()
        key = name.lower()
        if not name or key in seen:
            return
        seen.add(key)
        out.append({"name": name, "role": role,
                    "email": (email or "").strip() or None,
                    "phone": (phone or "").strip() or None,
                    "affiliation": (aff or "").strip() or None})

    for c in (cl.get("centralContacts") or []):
        add(c.get("name"), "Study contact", c.get("email"), c.get("phone"))
    for o in (cl.get("overallOfficials") or []):
        role = (o.get("role") or "").replace("_", " ").title() or "Study official"
        add(o.get("name"), role, None, None, o.get("affiliation"))
    return out[:2]


def _ct_pages(term, target):
    token, got = None, 0
    while got < target:
        params = {
            "query.term": f"{term} AND AREA[StartDate]RANGE[{C.WINDOW_START},MAX]",
            "fields": ("NCTId|LeadSponsorName|LeadSponsorClass|StartDate|PrimaryCompletionDate"
                       "|Phase|OverallStatus|Condition|CentralContactName|CentralContactEMail"
                       "|CentralContactPhone|OverallOfficialName|OverallOfficialAffiliation"
                       "|OverallOfficialRole"),
            "pageSize": C.FETCH["ct_page_size"], "sort": "StartDate:desc",
        }
        if token:
            params["pageToken"] = token
        try:
            page = _get(CTGOV, params, "clinicaltrials", tries=3, hard=30, sock=20)
        except Exception as e:  # noqa: BLE001
            print(f"      ! CT {term!r}: page failed ({e}); stopping with {got}")
            break
        studies = page.get("studies") or []
        if not studies:
            break
        for s in studies:
            ps = s.get("protocolSection") or {}
            idm = ps.get("identificationModule") or {}
            sp = (ps.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}
            sm = ps.get("statusModule") or {}
            st = sm.get("startDateStruct") or {}
            dm = ps.get("designModule") or {}
            cond = (ps.get("conditionsModule") or {}).get("conditions") or []
            phases = dm.get("phases") or []
            meta = {
                "phase": "/".join(p.replace("PHASE", "Phase ").replace("_", " ").title()
                                  for p in phases) or None,
                "status": (sm.get("overallStatus") or "").replace("_", " ").title() or None,
                "condition": cond[0] if cond else None,
                # readout = primary-completion date: the data-readout moment that
                # drives the investor / regulatory / publication figure crunch.
                "readout": (sm.get("primaryCompletionDateStruct") or {}).get("date"),
                # who to reach out to, straight off the public record
                "contacts": _ct_contacts(ps.get("contactsLocationsModule") or {}),
            }
            yield idm.get("nctId"), sp.get("name"), sp.get("class"), st.get("date"), meta
            got += 1
            if got >= target:
                break
        token = page.get("nextPageToken")
        if not token:
            break


def fetch_ct_trials():
    cached = _load("ct_trials.json")
    if cached is not None:
        print(f"  [cache] ct_trials: {len(cached)}")
        return cached
    by_nct = {}   # nctId -> record; merge modality fields when a trial matches many terms
    for field, terms in C.CT_MODALITY_QUERIES.items():
        for term in terms:
            n0 = len(by_nct)
            for nct, sponsor, cls, start, meta in _ct_pages(term, C.FETCH["ct_target_per_term"]):
                if not nct or not sponsor:
                    continue
                rec = by_nct.get(nct)
                if rec is None:
                    rec = {"type": "ct_trial", "nct": nct, "org_key": sponsor,
                           "sponsor_class": cls, "date": start, "modalities": [],
                           "phase": meta["phase"], "status": meta["status"],
                           "condition": meta["condition"], "readout": meta["readout"],
                           "contacts": meta.get("contacts") or []}
                    by_nct[nct] = rec
                if field not in rec["modalities"]:
                    rec["modalities"].append(field)
            print(f"    CT {field} / {term!r}: +{len(by_nct) - n0} new (total {len(by_nct)})", flush=True)
            _save("ct_trials.json", list(by_nct.values()))
    out = list(by_nct.values())
    for r in out:                      # normalise YYYY-MM -> YYYY-MM-01 so dates parse
        for k in ("date", "readout"):
            d = r.get(k) or ""
            if len(d) == 7:
                r[k] = d + "-01"
    _save("ct_trials.json", out)
    classes = Counter(r.get("sponsor_class") for r in out)
    print(f"    -> {len(out)} unique modality trials  (sponsor classes: {dict(classes)})")
    return out


_ROR_STOP = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited",
             "llc", "lp", "plc", "gmbh", "ag", "sa", "nv", "ab", "oyj", "spa", "bv", "the",
             "of", "and", "for", "der", "die", "und", "las", "los", "del", "dei", "degli",
             "university", "universitat", "universite", "universidad", "universita", "universitat",
             "department", "dept", "institute", "institut", "college", "school", "center",
             "centre", "hospital", "clinic", "laboratory", "laboratories", "lab", "research"}


def _ascii_fold(s):
    """Lowercase + strip accents/diacritics so 'Adıyaman'/'München' compare across
    languages (ROR often stores an English display name for a non-English org)."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _sig_tokens(s):
    s = _ascii_fold(s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return {t for t in s.split() if len(t) >= 3 and t not in _ROR_STOP}


def _name_overlap_ok(query, names):
    """Guard against ROR's confident-but-wrong matches (e.g. 'SYSTIMMUNE, INC.'
    -> 'Nike' at score 0.89). Require the matched org to share a meaningful word
    with the query, across ANY of its names/aliases (acronyms included), or a
    substring containment. Precision over recall: an unattributed trigger beats a
    mis-attributed one."""
    q = _sig_tokens(query)
    if not q:
        return True  # nothing distinctive to check (rare) — don't block
    qjoin = " ".join(sorted(q))
    for nm in names:
        nt = _sig_tokens(nm)
        if nt and (q & nt):
            return True
        njoin = " ".join(sorted(nt))
        if njoin and (qjoin in njoin or njoin in qjoin):
            return True
        # acronym: query is an all-caps token matching the name's initials
        folded = _ascii_fold(nm)
        initials = "".join(w[0] for w in re.sub(r"[^a-z ]", " ", folded).split() if w)
        for tok in q:
            if len(tok) >= 2 and tok == initials[:len(tok)]:
                return True
    return False


# --- strict NAME matching, used for clinical-trial sponsors ---------------
# A sponsor is a short organisation NAME ("Beijing Biotech"), not a long
# affiliation line, and for those the shared-word test above is far too loose:
# ROR scores "Beijing Biotech" 0.91 against "Song Biotechnologies" and
# "Mabwell (Shanghai) Bioscience" 0.95 against "SK bioscience", and one shared
# word ("biotech", "bioscience", "Shanghai") let them through. For sponsors the
# WHOLE name has to agree with one of the organisation's names.
_NAME_DROP = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited",
              "llc", "lp", "plc", "gmbh", "ag", "sa", "nv", "ab", "oyj", "spa", "bv", "as", "kk",
              "srl", "sas", "sl", "pty", "pvt", "usa", "the", "of", "and", "for", "at", "in",
              "with", "de", "des", "du", "la", "le", "der", "die", "und", "las", "los", "del",
              "dei", "degli", "di"}
# filler words companies add to / drop from their own name — never a reason to match
_NAME_WEAK = {"bio", "biotech", "biotechnology", "biotechnologies", "pharma", "pharmaceutical",
              "pharmaceuticals", "biopharma", "biopharmaceutical", "biopharmaceuticals",
              "bioscience", "biosciences", "biologics", "biomedical", "biomed", "biomedicine",
              "therapeutics", "biotherapeutics", "medicine", "medicines", "science", "sciences",
              "technology", "technologies", "tech", "development", "group", "holding",
              "holdings", "international", "global", "research", "r", "d", "rd"}
_NAME_SPELL = {"centre": "center", "peoples": "people", "tumour": "tumor",
               "organisation": "organization", "institut": "institute"}
_NAME_SPLIT = re.compile(r"[,;/]| - | at | affiliated (?:to|with) | with |(?<=hospital) of ", re.I)
# A country written as its own comma-part of the sponsor string ("National Cancer
# Center, China") must be the organisation's country (not the one in South Korea).
_COUNTRY_SAME = {"usa": "united states", "us": "united states", "uk": "united kingdom",
                 "england": "united kingdom", "scotland": "united kingdom", "korea": "south korea",
                 "republic of korea": "south korea", "netherlands": "the netherlands",
                 "russian federation": "russia", "pr china": "china", "p.r. china": "china"}
_COUNTRIES = set(_COUNTRY_SAME) | set(_COUNTRY_SAME.values()) | {
    "argentina", "australia", "austria", "bangladesh", "belgium", "brazil", "bulgaria", "canada",
    "chile", "china", "colombia", "croatia", "czech republic", "czechia", "denmark", "egypt",
    "estonia", "finland", "france", "georgia", "germany", "greece", "hong kong", "hungary",
    "india", "indonesia", "iran", "iraq", "ireland", "israel", "italy", "japan", "jordan",
    "kazakhstan", "kenya", "latvia", "lebanon", "lithuania", "malaysia", "mexico", "morocco",
    "new zealand", "nigeria", "norway", "pakistan", "peru", "philippines", "poland", "portugal",
    "romania", "saudi arabia", "serbia", "singapore", "slovakia", "slovenia", "south africa",
    "spain", "sweden", "switzerland", "taiwan", "thailand", "tunisia", "turkey", "uganda",
    "ukraine", "united arab emirates", "vietnam"}


def _name_seq(s, drop_weak=False):
    """Organisation name -> ordered list of its meaningful words. Brackets go
    ("Innovent Biologics (Suzhou) Co. Ltd." and ROR's "Innovent Biologics (China)"
    are the same company), 'M.D.' becomes 'md', legal suffixes are dropped."""
    s = _ascii_fold(s)
    bare = re.sub(r"\([^)]*\)", " ", s)
    s = bare if re.search(r"[a-z0-9]", bare) else s
    s = re.sub(r"\b([a-z])\.(?=[a-z]\b)", r"\1", s)        # m.d. -> md.
    s = re.sub(r"['’]s\b", "s", s).replace("&", " and ")
    out = []
    for t in re.sub(r"[^a-z0-9]+", " ", s).split():
        t = _NAME_SPELL.get(t, t)
        if t in _NAME_DROP or (drop_weak and t in _NAME_WEAK):
            continue
        out.append(t)
    return out


def _name_parts(s):
    """The separate names inside an affiliation-style string: 'Union Hospital,
    Tongji Medical College, Huazhong University of Science and Technology' ->
    three parts. Only parts of two or more distinctive words are returned."""
    parts = [_name_seq(p, True) for p in _NAME_SPLIT.split(s or "")]
    return [p for p in parts if len(p) >= 2]


def _name_countries(s):
    """Countries the sponsor string states as a comma-part of their own."""
    out = set()
    for part in _ascii_fold(s).split(","):
        part = re.sub(r"\s+", " ", part.strip(" ."))
        if part in _COUNTRIES:
            out.add(_COUNTRY_SAME.get(part, part))
    return out


def _is_prefix(short, long_):
    return 2 <= len(short) < len(long_) and long_[:len(short)] == short


def _name_agreement(query, name, city=(), country=()):
    """How well a sponsor name and ONE organisation name agree. `city` / `country`
    are the organisation's own location words.
      4  the same name (legal suffixes, brackets, hyphens and spacing aside)
      3  the same once filler words (biotech, pharma, group...) and the
         organisation's own city / country are dropped from the sponsor:
         "Shanghai Junshi Bioscience Co., Ltd." is ROR's "Junshi Biosciences",
         which is in Shanghai
      2  the same distinctive words but DIFFERENT filler ("Precision BioSciences"
         / "Precision Biotech") — two companies can share one ordinary word, so
         the caller only accepts this when ROR itself is confident
      1  one name is a whole comma-separated part of the other ("Union Hospital,
         Tongji Medical College, Huazhong University of Science and Technology"
         names "Huazhong University of Science and Technology"), or the start of
         it ("City of Hope Medical Center" / "City of Hope"). A name merely found
         somewhere inside a longer one does not count: "Sichuan Cancer Hospital
         and Research Institute" is not the "Cancer Hospital and Research
         Institute" in Gwalior.
      0  anything else — including sharing only a filler word or a city."""
    q, n = _name_seq(query), _name_seq(name)
    if not q or not n:
        return 0
    if q == n or "".join(q) == "".join(n):
        return 4
    qd, nd = _name_seq(query, True), _name_seq(name, True)
    if not qd or not nd:
        return 0          # nothing distinctive on one side ("Biotech Pharmaceutical Co.")
    place = set(city) | set(country)
    for q_try in (qd, [t for t in qd if t not in country], [t for t in qd if t not in place]):
        if q_try and sorted(q_try) == sorted(nd):   # word order aside: "Institut Jules Bordet"
            filler = lambda seq: sorted(t.rstrip("s") for t in seq if t in _NAME_WEAK)  # noqa: E731
            return 3 if filler(q) == filler(n) or q_try != qd else 2
    if nd in _name_parts(query) or qd in _name_parts(name):
        return 1
    if _is_prefix(nd, qd) or _is_prefix(qd, nd):
        return 1
    return 0


def _ror_org_record(aff, item):
    org = item["organization"]
    names = ([n["value"] for n in org.get("names", []) if "ror_display" in n.get("types", [])]
             or [n["value"] for n in org.get("names", [])])
    geo = ((org.get("locations") or [{}])[0].get("geonames_details") or {})
    return {"ror_id": org.get("id"), "name": names[0] if names else aff[:60],
            "types": org.get("types") or ["other"], "lat": geo.get("lat"), "lng": geo.get("lng"),
            "country": geo.get("country_name"), "country_code": geo.get("country_code"),
            "city": geo.get("name"), "score": round(item.get("score", 0), 3)}


def _pick_sponsor(aff, items):
    """Strict pick among ROR candidates for a sponsor NAME. Best name agreement
    wins; ties go to the organisation whose city/country is named in the sponsor
    string ("Shanghai Zhongshan Hospital" -> the Zhongshan Hospital in Shanghai,
    not the one in Guangzhou), then to ROR's own score. None when no candidate's
    name agrees: an unattributed trial beats a trial on the wrong account."""
    q_words, q_countries = set(_name_seq(aff)), _name_countries(aff)
    best, best_key = None, None
    for item in items or []:
        score = item.get("score") or 0
        if not (item.get("chosen") or score >= C.FETCH["ror_score_min"]):
            continue
        org = item.get("organization") or {}
        geo = ((org.get("locations") or [{}])[0].get("geonames_details") or {})
        country_name = _ascii_fold(geo.get("country_name") or "")
        if q_countries and country_name and country_name not in q_countries:
            continue      # the sponsor names a different country
        city, country = set(_name_seq(geo.get("name") or "")), set(_name_seq(country_name))
        agree = max((_name_agreement(aff, n.get("value") or "", city, country)
                     for n in org.get("names") or []), default=0)
        if agree == 2 and not (item.get("chosen") or score >= 0.95):
            agree = 0
        if not agree:
            continue
        key = (agree, 1 if ((city | country) & q_words) else 0, score)
        if best_key is None or key > best_key:
            best, best_key = item, key
    return best


def _ror_match(aff, strict=False):
    try:
        resp = _get(ROR, {"affiliation": aff}, "ror", tries=3, hard=25, sock=20)
    except Exception as e:  # noqa: BLE001
        print(f"      ! ROR error for {aff[:40]!r}: {e}")
        return None
    if strict:
        best = _pick_sponsor(aff, resp.get("items", []))
        # "match": "name" marks the entry as strictly checked — also when nothing
        # matched, so the sponsor is not asked again on the next run.
        rec = _ror_org_record(aff, best) if best else {"ror_id": None}
        rec["match"] = "name"
        return rec
    best = None
    for item in resp.get("items", []):
        if not (item.get("chosen") or item.get("score", 0) >= C.FETCH["ror_score_min"]):
            continue
        all_names = [n["value"] for n in (item.get("organization", {}).get("names") or [])]
        if not _name_overlap_ok(aff, all_names):
            continue  # confident-but-wrong ROR match — skip it
        if best is None or item.get("score", 0) > best.get("score", 0):
            best = item
    if not best:
        return None
    return _ror_org_record(aff, best)


def geocode(all_triggers):
    cache = _load("geocode.json") or {}
    keys = [t["org_key"] for t in all_triggers if t.get("org_key")]
    distinct = list(dict.fromkeys(keys))
    # Trial sponsors are organisation NAMES and get the strict name check. Entries
    # cached by the older, looser matcher carry no "match" mark and are redone.
    sponsors = {t["org_key"] for t in all_triggers if t.get("type") == "ct_trial" and t.get("org_key")}
    todo = [k for k in distinct
            if k not in cache or (k in sponsors and (cache[k] or {}).get("match") != "name")]
    print(f"  geocoding {len(todo)} new org strings via ROR "
          f"({len(distinct) - len(todo)} cached, {len(distinct)} distinct)...")
    for i, aff in enumerate(todo, 1):
        cache[aff] = _ror_match(aff, strict=aff in sponsors)
        if i % 25 == 0:
            print(f"    ...{i}/{len(todo)}")
            _save("geocode.json", cache)
    _save("geocode.json", cache)
    matched = sum(1 for v in cache.values() if v and v.get("ror_id"))
    print(f"    -> {matched}/{len(cache)} org strings matched")
    return cache


# ==========================================================================
# ENRICH — publication volume, BioRender usage (EPMC) + NIH funding $
# ==========================================================================
def _hitcount(query):
    page = _get(EPMC, {"query": query, "format": "json", "pageSize": 1}, "europepmc",
                tries=3, hard=25, sock=20)
    return int(page.get("hitCount") or 0)


def _nih_funding(name):
    try:
        resp = _post(NIH, {"criteria": {"org_names_exact_match": [name.upper()],
                                        "fiscal_years": C.NIH_FISCAL_YEARS},
                           "include_fields": ["AwardAmount"], "limit": 500}, "nih",
                     tries=3, hard=25, sock=20)
    except Exception:  # noqa: BLE001
        return 0
    return int(sum((r.get("award_amount") or 0) for r in resp.get("results", [])))


# NIH institute 2-letter codes -> short readable names (the common funders).
_NIH_IC = {
    "CA": "NCI", "AI": "NIAID", "HL": "NHLBI", "NS": "NINDS", "DK": "NIDDK",
    "GM": "NIGMS", "MH": "NIMH", "AG": "NIA", "EY": "NEI", "DE": "NIDCR",
    "HD": "NICHD", "AR": "NIAMS", "DA": "NIDA", "AA": "NIAAA", "EB": "NIBIB",
    "DC": "NIDCD", "ES": "NIEHS", "HG": "NHGRI", "TR": "NCATS", "OD": "NIH OD",
    "MD": "NIMHD", "AT": "NCCIH", "RR": "NCRR", "LM": "NLM", "FD": "FDA",
}
_SBIR_CODES = {"R41", "R42", "R43", "R44", "U43", "U44", "UT1", "UT2"}
_PROJNUM_RE = __import__("re").compile(r"^\d*([A-Z][A-Z0-9]{2})([A-Z]{2})\d")


def _grant_program(project_num):
    """Turn an NIH application id (e.g. '5U01AI163087-05') into a readable
    program label: activity code + funding institute, flagging SBIR/STTR."""
    m = _PROJNUM_RE.match(str(project_num or "").strip())
    if not m:
        return None
    act, ic = m.group(1), m.group(2)
    inst = _NIH_IC.get(ic, ic)
    if act in _SBIR_CODES:
        return f"SBIR/STTR ({act}) · {inst}"
    return f"{act} · {inst}"


def _titlecase_org(name):
    small = {"of", "the", "and", "for", "at", "in"}
    out = []
    for i, w in enumerate(str(name or "").split()):
        lw = w.lower()
        out.append(lw if (lw in small and i) else (w if w.isupper() and len(w) <= 4 else w.capitalize()))
    return " ".join(out)


def fetch_grant_intel():
    """Cross-customer grant intelligence: per complex modality, the biggest recent
    NIH awards (title-matched), deduped to one per winning org — the specific,
    named programs peers in that modality are landing. A handful of calls total."""
    if not getattr(C, "GRANT_INTEL_ENABLED", False):
        return {}
    cache = _load("grant_intel.json")
    if cache:
        return cache
    print("  grant intelligence (NIH RePORTER — top awards per modality)...")
    out = {}
    for modality, terms in C.CT_MODALITY_QUERIES.items():
        by_num = {}
        for term in terms:
            try:
                resp = _post(NIH, {
                    "criteria": {
                        "advanced_text_search": {"operator": "and",
                                                 "search_field": "projecttitle",
                                                 "search_text": term},
                        "fiscal_years": C.NIH_FISCAL_YEARS},
                    "include_fields": ["ProjectTitle", "Organization", "AwardAmount",
                                       "FiscalYear", "ProjectNum"],
                    "sort_field": "award_amount", "sort_order": "desc",
                    "limit": C.GRANT_INTEL_QUERY_LIMIT}, "nih", tries=3, hard=30, sock=20)
            except Exception as e:  # noqa: BLE001
                print(f"      ! grant-intel query failed for {term!r}: {e}")
                continue
            for r in resp.get("results", []):
                num = r.get("project_num")
                amt = int(r.get("award_amount") or 0)
                if not num or amt <= 0:
                    continue
                if num not in by_num or amt > by_num[num]["amount"]:
                    org = (r.get("organization") or {}).get("org_name") or ""
                    by_num[num] = {
                        "org": _titlecase_org(org), "org_raw": org.upper(),
                        "title": (r.get("project_title") or "").strip(),
                        "amount": amt, "fy": r.get("fiscal_year"),
                        "program": _grant_program(num), "project_num": num}
        # keep the single biggest award per winning org, then the top N by $
        per_org = {}
        for g in by_num.values():
            k = g["org_raw"]
            if k and (k not in per_org or g["amount"] > per_org[k]["amount"]):
                per_org[k] = g
        top = sorted(per_org.values(), key=lambda g: g["amount"], reverse=True)[:C.GRANT_INTEL_PER_MODALITY]
        for g in top:
            g.pop("org_raw", None)
        out[modality] = top
        print(f"    {modality.split(' (')[0][:36]:36} {len(top)} awards "
              f"(top ${top[0]['amount']:,} — {top[0]['org'][:28]})" if top else f"    {modality[:36]}: none")
    _save("grant_intel.json", out)
    return out


def enrich(all_triggers, geo):
    cache = _load("enrich.json") or {}
    counts, name_of = Counter(), {}
    for t in all_triggers:
        inst = geo.get(t.get("org_key")) if t.get("org_key") else None
        if inst and inst.get("ror_id"):
            counts[inst["ror_id"]] += 1
            name_of[inst["ror_id"]] = inst["name"]
    ranked = [r for r, n in counts.most_common() if n >= C.MIN_TRIGGERS_FOR_ENRICH][:C.MAX_INSTITUTIONS_TO_ENRICH]
    win = f'FIRST_PDATE:[{C.WINDOW_START} TO {C.WINDOW_END}]'
    todo = [r for r in ranked if r not in cache or "nih_funding_usd" not in (cache.get(r) or {})]
    print(f"  enriching {len(todo)} institutions (pub volume + BioRender + NIH $)...")
    for i, ror_id in enumerate(todo, 1):
        name = name_of[ror_id].replace('"', "")
        rec = cache.get(ror_id) or {}
        try:
            if "pub_volume" not in rec:
                rec["pub_volume"] = _hitcount(f'AFF:"{name}" AND {win}')
            if "biorender_mentions" not in rec:
                rec["biorender_mentions"] = _hitcount(f'"BioRender" AND AFF:"{name}"')
            rec["nih_funding_usd"] = _nih_funding(name)
        except Exception as e:  # noqa: BLE001
            print(f"      ! enrich error for {name[:40]!r}: {e}")
        cache[ror_id] = rec
        if i % 20 == 0:
            print(f"    ...{i}/{len(todo)}")
            _save("enrich.json", cache)
    _save("enrich.json", cache)
    print(f"    -> enriched {len(cache)} institutions")
    return cache


# ==========================================================================
# BUDGET + URGENCY — SEC EDGAR public-company R&D spend and capital raised.
# Structured XBRL "frames": one value per filer per period, one request each.
# No geocoding — matched to our company orgs by exact normalised name in build.
# ==========================================================================
def _sec_get(url):
    return _request(url, "sec", headers={"User-Agent": C.SEC_USER_AGENT},
                    tries=4, hard=40, sock=30)


def _sec_frame(concept, period):
    """One XBRL frame: {cik: value} for every filer that reported `concept` in
    `period` (e.g. CY2024). Returns {} on any error — SEC is a bonus layer."""
    try:
        d = _sec_get(f"{SEC_FRAMES}/{concept}/USD/{period}.json")
    except Exception as e:  # noqa: BLE001
        print(f"      ! SEC frame {concept}/{period} failed ({e})")
        return {}
    out = {}
    for row in d.get("data", []):
        cik = row.get("cik")
        val = row.get("val")
        if cik is not None and val is not None:
            out[int(cik)] = {"val": val, "name": row.get("entityName")}
    return out


def fetch_sec():
    if not C.SEC_ENABLED:
        return {}
    cached = _load("sec_by_name.json")
    if cached is not None:
        print(f"  [cache] sec: {len(cached)} companies")
        return cached
    print("  SEC EDGAR: tickers + R&D + capital-raised frames...")
    # 1) CIK -> ticker/name
    try:
        tickers = _sec_get(SEC_TICKERS)
    except Exception as e:  # noqa: BLE001
        print(f"    ! SEC tickers failed ({e}); skipping SEC layer")
        return {}
    cik_ticker = {}
    for v in tickers.values():
        cik_ticker[int(v["cik_str"])] = {"ticker": v.get("ticker"), "title": v.get("title")}
    # 2) R&D expense (latest year wins) and 3) capital raised (largest across concepts/years)
    rd, raised = {}, {}
    for period in C.SEC_YEARS:
        for cik, rec in _sec_frame(C.SEC_RD_CONCEPT, period).items():
            if cik not in rd:                       # SEC_YEARS newest-first
                rd[cik] = {"val": rec["val"], "name": rec["name"], "period": period}
    for concept in C.SEC_RAISE_CONCEPTS:
        for period in C.SEC_YEARS:
            for cik, rec in _sec_frame(concept, period).items():
                cur = raised.get(cik)
                if cur is None or rec["val"] > cur["val"]:
                    raised[cik] = {"val": rec["val"], "name": rec["name"], "period": period}
    # 4) build normalised-name -> record (only companies with R&D or a raise)
    by_name = {}
    for cik in set(rd) | set(raised):
        meta = cik_ticker.get(cik, {})
        name = (rd.get(cik) or raised.get(cik) or {}).get("name") or meta.get("title")
        norm = C.normalize_company_name(name)
        if not norm:
            continue
        rec = {"cik": cik, "name": name, "ticker": meta.get("ticker"),
               "rd_usd": (rd.get(cik) or {}).get("val"),
               "rd_period": (rd.get(cik) or {}).get("period"),
               "raised_usd": (raised.get(cik) or {}).get("val"),
               "raised_period": (raised.get(cik) or {}).get("period")}
        # on a normalised-name collision keep the bigger R&D filer (more likely the match)
        prev = by_name.get(norm)
        if prev is None or (rec["rd_usd"] or 0) > (prev["rd_usd"] or 0):
            by_name[norm] = rec
    _save("sec_by_name.json", by_name)
    print(f"    -> {len(by_name)} SEC companies (R&D for {sum(1 for r in by_name.values() if r['rd_usd'])}, "
          f"capital-raise for {sum(1 for r in by_name.values() if r['raised_usd'])})")
    return by_name


# ==========================================================================
# BUDGET (non-US) — CORDIS EU research funding (Horizon Europe / ERC / Marie
# Curie / EIC). NIH is US-only, so European orgs would otherwise score zero on
# funding. CORDIS publishes an OPEN, dated bulk dataset (organization.csv) with
# the EC contribution per participating org. One download -> {norm name -> EUR},
# matched to our orgs by exact normalised name in build (the non-US NIH).
# ==========================================================================
def _eur_amount(s):
    """Parse a CORDIS ecContribution. Values are plain integer EUR (e.g. '299250'),
    but be robust to European decimal/thousands formatting just in case."""
    if not s:
        return 0.0
    s = s.strip().replace(" ", "").replace(" ", "")
    if "," in s and "." in s:          # 1.234.567,89 -> 1234567.89
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:                      # 1234567,89 -> 1234567.89
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def fetch_cordis():
    if not C.CORDIS_ENABLED:
        return {}
    cached = _load("cordis_by_name.json")
    if cached is not None:
        print(f"  [cache] cordis: {len(cached)} EU orgs")
        return cached
    print("  CORDIS: downloading Horizon Europe organizations (~38MB, open data)...")
    import zipfile
    import io
    try:
        raw = _request_bytes(C.CORDIS_HE_URL, "cordis", hard=300, sock=150)
    except Exception as e:  # noqa: BLE001
        print(f"    ! CORDIS download failed ({e}); skipping EU-funding layer")
        return {}
    csv.field_size_limit(10_000_000)
    by_name = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            with z.open("organization.csv") as fh:
                text = io.TextIOWrapper(fh, encoding="utf-8-sig", newline="")
                for r in csv.DictReader(text, delimiter=";"):
                    name = (r.get("name") or "").strip()
                    if not name:
                        continue
                    norm = C.normalize_company_name(name)
                    if not norm:
                        continue
                    eur = _eur_amount(r.get("ecContribution"))
                    rec = by_name.get(norm)
                    if rec is None:
                        rec = by_name[norm] = {"eur": 0.0, "name": name,
                                               "country": r.get("country"),
                                               "n_projects": 0, "activity_types": {}}
                    rec["eur"] += eur
                    rec["n_projects"] += 1
                    at = (r.get("activityType") or "").strip()
                    if at:
                        rec["activity_types"][at] = rec["activity_types"].get(at, 0) + 1
    except Exception as e:  # noqa: BLE001
        print(f"    ! CORDIS parse failed ({e}); skipping EU-funding layer")
        return {}
    for rec in by_name.values():
        rec["eur"] = round(rec["eur"])
        rec["activity_types"] = sorted(rec["activity_types"], key=rec["activity_types"].get, reverse=True)
    _save("cordis_by_name.json", by_name)
    print(f"    -> {len(by_name)} CORDIS orgs ({sum(1 for v in by_name.values() if v['eur'] > 0)} with EC funding)")
    return by_name


# ==========================================================================
def main():
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    print("== BioRender Demand Mapper :: fetch_sources (Visual Bottleneck Radar) ==")
    print(f"   window: {C.WINDOW_START} .. {C.WINDOW_END}")
    triggers = []
    if C.LAYERS_ENABLED["figure_corrections"]:
        triggers += fetch_corrections()
    if C.LAYERS_ENABLED["retractions"]:
        triggers += fetch_retractions()
    if C.LAYERS_ENABLED["in_press"]:
        triggers += fetch_inpress()
    if C.LAYERS_ENABLED["patent_drawings"]:
        triggers += fetch_patents()
    print(f"  total trigger events: {len(triggers)}")
    ct_trials = []
    if C.LAYERS_ENABLED.get("clinical_demand", True):
        print("  clinical-trials demand momentum (ClinicalTrials.gov)...")
        ct_trials = fetch_ct_trials()
    # geocode both trigger affiliations AND clinical-trial sponsors in one ROR pass
    geo = geocode(triggers + ct_trials)
    # preprints attribute to orgs already geocoded above (no extra ROR calls),
    # so they run AFTER geocode and are NOT part of the geocode pass.
    if C.LAYERS_ENABLED.get("preprints", True):
        fetch_preprints()
    enrich(triggers, geo)
    if getattr(C, "GRANT_INTEL_ENABLED", False):
        fetch_grant_intel()
    if C.SEC_ENABLED:
        fetch_sec()
    if C.CORDIS_ENABLED:
        fetch_cordis()
    print("Done. Next: python3 build.py")


if __name__ == "__main__":
    sys.exit(main())
