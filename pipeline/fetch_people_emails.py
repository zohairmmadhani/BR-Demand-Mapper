"""Public emails for the named people in cache/dept_people.json.

OpenAlex has no emails. PubMed often prints one inside an author's own
affiliation line ("... Electronic address: x@y.edu"). For every named person who
has a paper with a PubMed id, we fetch that record and keep an email ONLY when it
sits in that same author's affiliation text AND looks like their name (so a
co-author's address is never pinned on the wrong person).

Output: cache/pubmed_emails.json  { pmid: { surname_key: email } }
Resumable: PubMed ids already fetched are skipped.

  python3 fetch_people_emails.py
"""
import os
import re
import sys
import json
import time
import html
import unicodedata
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402

PEOPLE = os.path.join(C.CACHE_DIR, "dept_people.json")
CACHE = os.path.join(C.CACHE_DIR, "pubmed_emails.json")
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
UA = "biorender-demand-mapper/1.0 (mailto:demand-mapper@example.com)"
BATCH = 150
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"[^a-z]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def surname_key(display_name):
    parts = (display_name or "").replace(",", " ").split()
    return norm(parts[-1]) if parts else ""


def email_fits(email, display_name):
    """True when the address plausibly belongs to this person: its local part
    contains their surname, or a first name of 4+ letters."""
    if not email or not display_name:
        return False
    local = norm(email.split("@")[0])
    parts = [norm(p) for p in display_name.replace(",", " ").split()]
    parts = [p for p in parts if p]
    if not parts:
        return False
    sur, first = parts[-1], parts[0]
    if len(sur) >= 3 and sur in local:
        return True
    if len(first) >= 4 and first in local:
        return True
    if len(sur) >= 5 and sur[:5] in local:            # truncated surnames (e.g. benabdel)
        return True
    return False


def _fetch(pmids):
    data = urllib.parse.urlencode({"db": "pubmed", "id": ",".join(pmids), "retmode": "xml",
                                   "tool": "demand-mapper",
                                   "email": "demand-mapper@example.com"}).encode()
    req = urllib.request.Request(EFETCH, data=data, headers={"User-Agent": UA})
    for n in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:                               # noqa: BLE001
            if n == 3:
                return ""
            time.sleep(3 * (n + 1))
    return ""


def _parse(xml):
    out = {}
    for art in xml.split("<PubmedArticle>")[1:]:
        m = re.search(r"<PMID[^>]*>(\d+)</PMID>", art)
        if not m:
            continue
        found = {}
        for au in re.findall(r"<Author [^>]*>.*?</Author>", art, re.S):
            ln = re.search(r"<LastName>(.*?)</LastName>", au, re.S)
            fn = re.search(r"<ForeName>(.*?)</ForeName>", au, re.S)
            if not ln:
                continue
            name = "%s %s" % (html.unescape(fn.group(1)) if fn else "", html.unescape(ln.group(1)))
            for aff in re.findall(r"<Affiliation>(.*?)</Affiliation>", au, re.S):
                for e in _EMAIL.findall(html.unescape(aff)):
                    e = e.lower().rstrip(".,;)")
                    if email_fits(e, name):
                        found[surname_key(name)] = e
        out[m.group(1)] = found
    return out


def wanted_pmids():
    with open(PEOPLE, encoding="utf-8") as f:
        people = json.load(f)
    pm = set()
    for rec in people.values():
        for d in (rec.get("depts") or {}).values():
            for p in (d.get("never") or []) + (d.get("borrowed") or []):
                if email_fits(p.get("email"), p.get("name")):
                    continue
                for x in (p.get("ps") or []):
                    if x.get("pm") and (x.get("corr") or x.get("pos") in ("last", "first")):
                        pm.add(x["pm"])
        for rows in (rec.get("champs") or {}).values():
            for p in rows:
                if not email_fits(p.get("email"), p.get("name")) and (p.get("p") or {}).get("pm"):
                    pm.add(p["p"]["pm"])
    return pm


def main():
    cache = {}
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    todo = sorted(wanted_pmids() - set(cache))
    print("PubMed records to read: %d (cached %d)" % (len(todo), len(cache)), flush=True)
    t0 = time.time()
    for k in range(0, len(todo), BATCH):
        chunk = todo[k:k + BATCH]
        got = _parse(_fetch(chunk))
        for p in chunk:
            cache[p] = got.get(p, {})
        if (k // BATCH) % 10 == 0 or k + BATCH >= len(todo):
            tmp = CACHE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cache, f)
            os.replace(tmp, CACHE)
            print("  %d/%d  emails so far %d  (%.0fs)" % (
                min(k + BATCH, len(todo)), len(todo),
                sum(len(v) for v in cache.values()), time.time() - t0), flush=True)
        time.sleep(0.4)
    print("DONE - %d records, %d emails" % (len(cache), sum(len(v) for v in cache.values())), flush=True)


if __name__ == "__main__":
    main()
