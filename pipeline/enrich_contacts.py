"""
enrich_contacts.py — DEEPER, RANKED CONTACTS (offline-cached, resumable).

The main fetch keeps only ONE corresponding author per record. Account teams
asked for a longer list, ranked toward the people who actually own the figure
budget (the corresponding author and the senior / last author = lab PI).

This script re-reads the trigger DOIs we already collected, queries Europe PMC
"core" records (which carry the full author list + public emails the authors
themselves printed), and extracts a ranked contact list per DOI into
  cache/contacts_by_doi.json   { doi: [ {name,email,corr,pos}, ... ] }

Nothing is invented: every name/email comes straight from the published record.
Resumable and time-boxed, so it is safe to stop and re-run.

  python3 enrich_contacts.py            # full resumable pass
  python3 enrich_contacts.py --test 6   # validate shape on a few DOIs
"""
from __future__ import annotations
import json
import os
import re
import sys
import time

import config as C
import fetch_sources as fs

EPMC = fs.EPMC
CACHE = os.path.join(C.CACHE_DIR, "contacts_by_doi.json")
COAFF_CACHE = os.path.join(C.CACHE_DIR, "coaff_by_doi.json")
SRC_FILES = ["corrections.json", "retractions.json", "inpress.json"]
ERROR_FILES = ["corrections.json", "retractions.json"]   # provenance: errors only
PREPRINT_FILE = "preprints.json"
BATCH = 30                      # DOIs per core query (x~2 versions < pageSize 100)
SAVE_EVERY = 15                 # save cache every N batches
TIME_BUDGET_S = 2400            # ~40 min hard wall-clock cap, then save + exit

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _collect_dois(src_files=None):
    """Unique DOIs across the given records, original case preserved."""
    seen = {}
    for fn in (src_files or SRC_FILES):
        path = os.path.join(C.CACHE_DIR, fn)
        if not os.path.exists(path):
            continue
        for r in json.load(open(path, encoding="utf-8")):
            if r.get("ref_kind") == "doi" and r.get("ref"):
                seen.setdefault(r["ref"].lower(), r["ref"])
    return seen  # {lower: original}


def _clean_email(s):
    m = _EMAIL.search(s or "")
    return m.group(0).lower().rstrip(".,;)") if m else None


def _author_aff(a):
    """Flatten an author's affiliation text (EPMC nests it a few ways)."""
    parts = []
    det = (a.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []
    for d in det:
        if d.get("affiliation"):
            parts.append(d["affiliation"])
    if a.get("affiliation"):
        parts.append(a["affiliation"])
    return " ".join(parts)


def _contacts_from_record(rec):
    """Ranked contacts from one EPMC core record. Keep only people worth a
    note: the corresponding author, anyone with a public email, and the
    first/last author (lead + senior/PI). Nothing fabricated — every name and
    email is copied straight from the published record."""
    authors = ((rec.get("authorList") or {}).get("author")) or []
    n = len(authors)

    # the corresponding author's email is usually printed in the record-level
    # affiliation string; attach it to the author whose surname it matches,
    # else to the first author (EPMC lists the corresponding author first).
    rec_email = _clean_email(rec.get("affiliation"))
    rec_email_owner = None
    if rec_email:
        local = rec_email.split("@")[0]
        for idx, a in enumerate(authors):
            ln = (a.get("lastName") or "").lower()
            if len(ln) >= 3 and ln in local:
                rec_email_owner = idx
                break
        if rec_email_owner is None and authors:
            rec_email_owner = 0

    out = []
    for idx, a in enumerate(authors):
        name = (a.get("fullName") or "").strip()
        if not name:
            continue
        email = _clean_email(_author_aff(a)) or (a.get("email") or None)
        corr = False
        flag = str(a.get("authorCorrespondenceStatus") or a.get("corresponding") or "").lower()
        if flag in ("y", "yes", "true", "1"):
            corr = True
        if idx == rec_email_owner:
            email = email or rec_email
            corr = True
        pos = "first" if idx == 0 else ("last" if idx == n - 1 else "mid")
        if not (corr or email or pos in ("first", "last")):
            continue
        out.append({"name": name, "email": email, "corr": corr, "pos": pos})
    # rank: corresponding+email, then any email, then senior(last)=PI, then lead(first)
    def key(c):
        return (
            0 if (c["corr"] and c["email"]) else 1,
            0 if c["email"] else 1,
            0 if c["corr"] else 1,
            {"last": 0, "first": 1, "mid": 2}[c["pos"]],
        )
    out.sort(key=key)
    return out[:6]


def _query_batch(dois_original):
    q = " OR ".join('DOI:"%s"' % d for d in dois_original)
    data = fs._get(
        EPMC,
        {"query": q, "resultType": "core", "format": "json", "pageSize": 100},
        "europepmc", tries=4, hard=40, sock=35,
    )
    if isinstance(data, (bytes, bytearray)):
        data = json.loads(data.decode("utf-8", "replace"))
    res = (data.get("resultList") or {}).get("result") or []
    by_doi = {}
    for rec in res:
        d = (rec.get("doi") or "").lower()
        if not d:
            continue
        # keep the record with the most authors if a DOI appears twice
        c = _contacts_from_record(rec)
        if d not in by_doi or len(c) > len(by_doi[d]):
            by_doi[d] = c
    return by_doi


# ---------------------------------------------------------------------------
# PROVENANCE / CO-AFFILIATION: which COMPANIES co-authored an academic error
# paper (but were NOT the corresponding author). Error papers are attributed to
# the corresponding author's org (usually an academic PI), so a company that
# co-authored a corrected paper is invisible in the normal attribution. This
# surfaces that link — the user's "a paper we co-authored needed fixing" pitch —
# with zero name-guessing: it only reads affiliation strings off the record.
# Narrow, suffix-based company detector; academic strings are excluded so a
# "Department of Biosciences, University of X" never counts as a company.
_COMPANY = re.compile(
    r"\b(Inc\.?|LLC|L\.L\.C|Ltd\.?|GmbH|Corp\.?|Co\.,? ?Ltd|Pharmaceutical|Pharma\b|"
    r"Therapeutics|Biopharm|Biosciences Inc|Genentech|Pfizer|Novartis|Roche\b|"
    r"AstraZeneca|Merck|Amgen|Gilead|Regeneron|Moderna|BioNTech|Sanofi|AbbVie|"
    r"Bristol[- ]Myers|GSK|GlaxoSmithKline|Eli Lilly|Boehringer|Takeda|Bayer|"
    r"Vertex|Biogen|Illumina|Sinovac|Janssen|Genmab|BeiGene|WuXi)\b")
_ACADEMIC = re.compile(
    r"Universit|College|\bInstitut|Hospital|School of|Academ|\bCentre\b|\bCenter\b|"
    r"\bNIH\b|CNRS|Max Planck|Faculty|Klinik|Ospedale|Universidad|Université",
    re.I)


def _company_affils(rec):
    """Distinct company affiliation strings among the authors of one record,
    returned only when the CORRESPONDING author is not themselves at a company
    (so we surface companies that co-authored, not company-led papers)."""
    rec_aff = rec.get("affiliation") or ""
    corr_is_company = bool(_COMPANY.search(rec_aff) and not _ACADEMIC.search(rec_aff))
    if corr_is_company:
        return [], True
    out = []
    seen = set()
    for a in ((rec.get("authorList") or {}).get("author") or []):
        s = _author_aff(a)
        if not s:
            continue
        # consider each comma-free institution chunk so a mixed string is judged fairly
        for chunk in re.split(r";|†|\|", s):
            chunk = chunk.strip()
            if _COMPANY.search(chunk) and not _ACADEMIC.search(chunk):
                key = chunk.lower()[:80]
                if key not in seen:
                    seen.add(key)
                    out.append(chunk[:160])
    return out, False


def _coaff_batch(dois_original):
    q = " OR ".join('DOI:"%s"' % d for d in dois_original)
    data = fs._get(EPMC, {"query": q, "resultType": "core", "format": "json", "pageSize": 100},
                   "europepmc", tries=4, hard=40, sock=35)
    if isinstance(data, (bytes, bytearray)):
        data = json.loads(data.decode("utf-8", "replace"))
    res = (data.get("resultList") or {}).get("result") or []
    by_doi = {}
    for rec in res:
        d = (rec.get("doi") or "").lower()
        if not d:
            continue
        comps, corr_co = _company_affils(rec)
        prev = by_doi.get(d)
        rowc = {"companies": comps, "title": (rec.get("title") or "")[:200],
                "corr_is_company": corr_co}
        if prev is None or len(comps) > len(prev.get("companies", [])):
            by_doi[d] = rowc
    return by_doi


def run_coaff(limit=0):
    """Resumable pass over ERROR DOIs capturing company co-affiliations."""
    dois = _collect_dois(ERROR_FILES)
    cache = {}
    if os.path.exists(COAFF_CACHE):
        cache = json.load(open(COAFF_CACHE, encoding="utf-8"))
    todo = [(lo, o) for lo, o in dois.items() if lo not in cache]
    if limit:
        todo = todo[:limit]
    print(f"co-aff: {len(dois)} error DOIs | cached {len(dois)-len([1 for lo in dois if lo not in cache])} | to fetch {len(todo)}", flush=True)
    start = time.time()
    batches = [todo[i:i+BATCH] for i in range(0, len(todo), BATCH)]
    done = 0
    for bi, batch in enumerate(batches):
        if time.time() - start > TIME_BUDGET_S:
            print(f"  time budget hit after {done} — saving", flush=True)
            break
        try:
            got = _coaff_batch([o for _, o in batch])
        except Exception as e:  # noqa: BLE001
            print(f"  ! batch {bi} failed: {e}", flush=True)
            got = {}
        for lo, orig in batch:
            cache[lo] = got.get(lo, {"companies": [], "title": "", "corr_is_company": False})
            done += 1
        if (bi + 1) % SAVE_EVERY == 0:
            json.dump(cache, open(COAFF_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
            withco = sum(1 for v in cache.values() if v.get("companies"))
            print(f"  …{done}/{len(todo)} · {withco} papers with a company co-author · saved", flush=True)
    json.dump(cache, open(COAFF_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    withco = sum(1 for v in cache.values() if v.get("companies"))
    print(f"co-aff done. {len(cache)} error DOIs cached · {withco} with a company co-author", flush=True)
    return 0


def main():
    if "--coaff" in sys.argv:
        i = sys.argv.index("--coaff")
        lim = int(sys.argv[i + 1]) if i + 1 < len(sys.argv) and sys.argv[i + 1].isdigit() else 0
        return run_coaff(lim)
    test_n = 0
    if "--test" in sys.argv:
        i = sys.argv.index("--test")
        test_n = int(sys.argv[i + 1]) if i + 1 < len(sys.argv) else 6

    # --probe <file> <n>: sample n DOIs from one cache file and show extraction
    if "--probe" in sys.argv:
        i = sys.argv.index("--probe")
        fn = sys.argv[i + 1]
        n = int(sys.argv[i + 2]) if i + 2 < len(sys.argv) else 8
        pool = list(_collect_dois([fn]).items())
        sample = pool[:n]
        got = _query_batch([o for _, o in sample])
        hit = sum(1 for lo, _ in sample if got.get(lo))
        print(f"probe {fn}: {len(pool)} unique DOIs; sampled {len(sample)}, {hit} returned a contact", flush=True)
        for lo, orig in sample:
            cs = got.get(lo, [])
            print(f"\n{orig}  ->  {len(cs)} contacts")
            for c in cs:
                print(f"   - {c['name']:<26} email={c['email'] or '-'}  corr={c['corr']}  pos={c['pos']}")
        return 0

    src = list(SRC_FILES)
    if "--with-preprints" in sys.argv:
        src.append(PREPRINT_FILE)
    dois = _collect_dois(src)
    cache = {}
    if os.path.exists(CACHE):
        cache = json.load(open(CACHE, encoding="utf-8"))

    todo = [(lo, orig) for lo, orig in dois.items() if lo not in cache]
    print(f"unique DOIs: {len(dois)} | already cached: {len(dois) - len(todo)} | to fetch: {len(todo)}", flush=True)

    if test_n:
        sample = todo[:test_n] or list(dois.items())[:test_n]
        got = _query_batch([o for _, o in sample])
        for lo, orig in sample:
            cs = got.get(lo, [])
            print(f"\n{orig}  ->  {len(cs)} contacts")
            for c in cs:
                print(f"   - {c['name']:<28} email={c['email'] or '-'}  corr={c['corr']}  pos={c['pos']}")
        return 0

    start = time.time()
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    done = 0
    for bi, batch in enumerate(batches):
        if time.time() - start > TIME_BUDGET_S:
            print(f"  time budget hit after {done} DOIs — saving and exiting (resumable)", flush=True)
            break
        try:
            got = _query_batch([o for _, o in batch])
        except Exception as e:  # noqa: BLE001
            print(f"  ! batch {bi} failed: {e}", flush=True)
            got = {}
        for lo, orig in batch:
            cache[lo] = got.get(lo, [])   # [] marks "looked, none found" so we don't re-query
            done += 1
        if (bi + 1) % SAVE_EVERY == 0:
            json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
            withc = sum(1 for v in cache.values() if v)
            print(f"  …{done}/{len(todo)} fetched · {withc} DOIs with a contact · saved", flush=True)

    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    withc = sum(1 for v in cache.values() if v)
    names = sum(len(v) for v in cache.values())
    print(f"done. {len(cache)} DOIs cached · {withc} with >=1 contact · {names} contact rows total", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
