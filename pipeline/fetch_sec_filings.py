"""SEC EDGAR filings beyond public-company financials — the private + event layer.

The existing SEC layer (fetch_sources.fetch_sec) reads XBRL *financial frames*:
R&D spend and capital raised for companies that file full financial statements,
i.e. PUBLIC companies. That misses two things this tool wants:

  * PRIVATE biotech raises  -> Form D (exempt-offering notice; what a private
                               company files when it raises a round). This is how
                               we catch a Colossal-type private, well-funded
                               company that has no papers and no public filings.
  * Fresh budget / events   -> S-1 (IPO registration = about to get a cash
                               infusion) and 8-K merger/acquisition notices
                               (M&A = consolidation + budget event).

Source: EDGAR full-text search JSON (efts.sec.gov/LATEST/search-index), which is
free, needs only a descriptive User-Agent, and indexes every filing. We query
biotech name-words (therapeutics, biosciences, ...) restricted by form type and a
recent date window, dedupe by accession, and for Form D fetch the filing's
primary_doc.xml to pull the actual dollar amount raised and the issuer's own
industry tag.

Honest limits: keyword matching on name-words catches most but not all biotechs
(one without "therapeutics"/"bio"/etc. in its name is missed), and Form D reports
amount raised + investor count but NOT valuation or deal terms. Every record is a
real, dated filing with a direct EDGAR link — no estimation.

Output: cache/sec_filings.json -> {"form_d":[...], "s1":[...], "m8k":[...]} where
each record is {name, cik, date, url, amount_usd?, industry?}.
"""
import os
import sys
import json
import time
import re
import urllib.request
import urllib.parse
import datetime as _dt
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "sec_filings.json")
FTS = "https://efts.sec.gov/LATEST/search-index"
ARCH = "https://www.sec.gov/Archives/edgar/data"
UA = C.SEC_USER_AGENT

# Name-words that overwhelmingly indicate a life-science / biotech issuer.
BIOTECH_TERMS = [
    "therapeutics", "biosciences", "biopharma", "biopharmaceuticals",
    "biotherapeutics", "pharmaceuticals", "oncology", "genomics", "biologics",
    "bioscience", "immuno", "genetics", "biotech", "cell therapy", "gene therapy",
]
# How far back each form is interesting (days).
WINDOW = {"D": 240, "S-1": 240, "8-K": 180}
# 8-K is enormous; only M&A-flavoured ones matter.
MA_PHRASE = '"merger agreement"'
PER_FORM_CAP = 400          # hard cap on filings kept per form (politeness)
AMOUNT_CAP = 250            # how many Form D docs to open for dollar amounts


def _get(url, as_json=True, tries=4):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/json"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                body = r.read()
                return json.loads(body) if as_json else body
        except Exception as e:                         # noqa: BLE001
            if n == tries - 1:
                print(f"    ! {url[:80]} failed: {e}", flush=True)
                return None
            time.sleep(2.5 * (n + 1))
    return None


def _ago(days):
    return (_dt.date.today() - _dt.timedelta(days=days)).isoformat()


def _search(form, term, startdt):
    """Yield (name, cik, date, accession) for a form+term over the window."""
    enddt = _dt.date.today().isoformat()
    frm, seen = 0, 0
    while True:
        q = {"q": term, "forms": form, "startdt": startdt, "enddt": enddt}
        if frm:
            q["from"] = frm
        d = _get(FTS + "?" + urllib.parse.urlencode(q))
        if not d:
            return
        hits = (d.get("hits") or {}).get("hits") or []
        if not hits:
            return
        for h in hits:
            src = h.get("_source") or {}
            ciks = src.get("ciks") or []
            names = src.get("display_names") or []
            name = names[0] if names else (src.get("entity") or "")
            # display_names look like "Acme Therapeutics Inc. (CIK 0001234567)"
            name = re.sub(r"\s*\(CIK[^)]*\)\s*$", "", name).strip()
            date = src.get("file_date") or src.get("filed") or ""
            acc = (h.get("_id") or "").split(":")[0]
            yield name, (ciks[0] if ciks else ""), date, acc
            seen += 1
            if seen >= PER_FORM_CAP:
                return
        frm += len(hits)
        total = ((d.get("hits") or {}).get("total") or {}).get("value") or 0
        if frm >= total or frm >= PER_FORM_CAP:
            return
        time.sleep(0.3)


def _form_d_amount(cik, acc):
    """Open a Form D primary_doc.xml and read total offering / sold + industry."""
    if not cik or not acc:
        return None, None
    accn = acc.replace("-", "")
    url = f"{ARCH}/{int(cik)}/{accn}/primary_doc.xml"
    body = _get(url, as_json=False)
    if not body:
        return None, None
    try:
        root = ET.fromstring(body)
    except Exception:                                  # noqa: BLE001
        return None, None
    # Strip namespaces for simple tag lookups.
    for el in root.iter():
        el.tag = el.tag.rsplit("}", 1)[-1]
    def _txt(tag):
        el = root.find(f".//{tag}")
        return el.text if el is not None and el.text else None
    industry = _txt("industryGroupType")
    sold = _txt("totalAmountSold")
    offered = _txt("totalOfferingAmount")
    amt = None
    for v in (sold, offered):
        try:
            iv = int(float(v))
            if iv > 0:
                amt = iv
                break
        except (TypeError, ValueError):
            continue
    return amt, industry


def _dedupe(records):
    out, seen = [], set()
    for r in records:
        key = (r["cik"], r["date"]) if r["cik"] else (r["name"].lower(), r["date"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def main():
    out = {"form_d": [], "s1": [], "m8k": []}

    print("SEC Form D (private raises)...", flush=True)
    fd = []
    for term in BIOTECH_TERMS:
        for name, cik, date, acc in _search("D", f'"{term}"', _ago(WINDOW["D"])):
            fd.append({"name": name, "cik": cik, "date": date, "acc": acc,
                       "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=D"})
        time.sleep(0.3)
    fd = _dedupe(fd)
    print(f"  {len(fd)} unique Form D filings; pulling amounts for up to {AMOUNT_CAP}...", flush=True)
    # Biggest signal first: open docs for dollar amounts (bounded).
    for i, r in enumerate(fd):
        if i < AMOUNT_CAP:
            amt, ind = _form_d_amount(r["cik"], r.pop("acc", None))
            r["amount_usd"] = amt
            r["industry"] = ind
            time.sleep(0.2)
        else:
            r.pop("acc", None)
            r["amount_usd"] = None
            r["industry"] = None
    out["form_d"] = fd

    print("SEC S-1 (IPO registrations)...", flush=True)
    s1 = []
    for term in ["\"clinical-stage\"", "\"therapeutics\"", "\"biosciences\""]:
        for name, cik, date, acc in _search("S-1", term, _ago(WINDOW["S-1"])):
            s1.append({"name": name, "cik": cik, "date": date,
                       "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=S-1"})
        time.sleep(0.3)
    out["s1"] = _dedupe(s1)
    print(f"  {len(out['s1'])} unique S-1 filings", flush=True)

    print("SEC 8-K (M&A events)...", flush=True)
    m8k = []
    for term in [f'{MA_PHRASE} "therapeutics"', f'{MA_PHRASE} "pharmaceuticals"',
                 f'{MA_PHRASE} "biosciences"']:
        for name, cik, date, acc in _search("8-K", term, _ago(WINDOW["8-K"])):
            m8k.append({"name": name, "cik": cik, "date": date,
                        "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=8-K"})
        time.sleep(0.3)
    out["m8k"] = _dedupe(m8k)
    print(f"  {len(out['m8k'])} unique M&A 8-K filings", flush=True)

    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f)
    os.replace(tmp, CACHE)
    withamt = sum(1 for r in out["form_d"] if r.get("amount_usd"))
    print(f"SEC filings done: {len(out['form_d'])} Form D ({withamt} with $), "
          f"{len(out['s1'])} S-1, {len(out['m8k'])} 8-K -> {CACHE}", flush=True)


if __name__ == "__main__":
    main()
