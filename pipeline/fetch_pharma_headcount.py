"""Total employee counts for the pinned pharma parents, from their own annual
reports filed with the SEC (10-K for US companies, 20-F / 40-F for foreign ones).

Why: published-paper authors only capture a pharma company's discovery
scientists. Medical affairs, regulatory, clinical and commercial staff make
figures that never reach a journal. Total headcount is the public denominator
for an editable "share of staff who make scientific figures" assumption
(config.PHARMA_SEATS).

The count is read from the filing's own text ("approximately 81,000 employees").
Every record keeps the sentence it came from and the filing URL, so the number
can be checked. A company with no SEC annual report, or whose sentence cannot be
found, is left out — never guessed.
Cache: cache/pharma_headcount.json keyed by parent ror_id.
"""
import html, json, os, re, sys, time, urllib.request
import config as C

UA = C.SEC_USER_AGENT
OUT = os.path.join(C.CACHE_DIR, "pharma_headcount.json")
# parent name -> SEC ticker (the editable part; companies with no SEC annual report are absent)
TICKERS = {
    "Pfizer": "PFE", "Johnson & Johnson (Janssen)": "JNJ", "Merck & Co. (MSD)": "MRK", "AbbVie": "ABBV",
    "Novartis": "NVS", "Bristol-Myers Squibb": "BMY", "Sanofi": "SNY", "AstraZeneca": "AZN", "GSK": "GSK",
    "Eli Lilly": "LLY", "Novo Nordisk": "NVO", "Amgen": "AMGN", "Gilead Sciences (Kite)": "GILD",
    "Takeda": "TAK", "Moderna": "MRNA", "Regeneron": "REGN", "Vertex Pharmaceuticals": "VRTX", "Zoetis": "ZTS",
    "BioNTech": "BNTX", "Biogen": "BIIB", "Teva": "TEVA", "Novavax": "NVAX", "Jazz Pharmaceuticals": "JAZZ",
    "BeiGene": "ONC", "Incyte": "INCY", "Alnylam": "ALNY", "Genmab": "GMAB", "Bluebird Bio": "BLUE",
    "CRISPR Therapeutics": "CRSP",
}
# Sentences read by hand from the same filing where the pattern search picked a
# sub-total (a division, an R&D unit) or missed the phrasing. Count + exact quote.
MANUAL = {
    "Bristol-Myers Squibb": (32500, "As of December 31, 2025, we had approximately 32,500 employees in 43 countries"),
    "Novartis": (75267, "Headquartered in Basel, Switzerland, we employed 75 267 full-time equivalent employees as of December 31, 2025"),
    "GSK": (68307, "Total employee pay is based on 68,307 employees, the average number of people employed during 2025"),
    "Novo Nordisk": (69505, "reducing the number of employees to 69,505 by year-end"),
}
# Filings where neither route gives a trustworthy total — left out rather than guessed.
SKIP = {"AstraZeneca", "Alnylam", "CRISPR Therapeutics"}
NUM = r"(\d{1,3}(?:[,.\s]\d{3})+|\d{3,6})"
PATS = [
    r"(?:approximately|about|around|nearly|over|more than|totall?ed|of|had|employed|employs?)\s+%s\s+(?:full[- ]time(?: equivalent)?\s+|regular\s+|total\s+|global\s+)?(?:employees|colleagues|people|associates|team members|staff)" % NUM,
    r"(?:employees|headcount|workforce|colleagues)[^.]{0,80}?(?:was|were|of|totall?ed|approximately|:)\s+%s" % NUM,
    r"%s\s+(?:full[- ]time(?: equivalent)?\s+)?employees" % NUM,
]


def _get(url, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if n == tries - 1:
                print("    ! %s: %s" % (url[-60:], e))
                return b""
            time.sleep(2 * (n + 1))


def _text(raw):
    t = re.sub(rb"(?is)<(script|style|ix:header).*?</\1>", b" ", raw)
    t = re.sub(rb"(?s)<[^>]+>", b" ", t).decode("utf-8", "replace")
    return re.sub(r"\s+", " ", html.unescape(t))


def _headcount(text):
    """Most plausible total-employee sentence: prefer the largest count stated near
    the words employee/colleague (segment or country sub-counts are smaller)."""
    best = None
    for pat in PATS:
        for m in re.finditer(pat, text, re.I):
            n = int(re.sub(r"[,.\s]", "", m.group(1)))
            if not (150 <= n <= 400000) or 1990 <= n <= 2035:
                continue
            ctx = text[max(0, m.start() - 110):m.end() + 60]
            if re.search(r"\$|shares|options|participants|patients?|subjects|sq(uare)? f|affect|living with|births|"
                         r"diagnos|develop [A-Z]|awards? to|each year|prevalen|incidence", ctx, re.I):
                continue
            if not re.search(r"employ|staff members|workforce|colleagues|headcount", ctx, re.I):
                continue
            if best is None or n > best[0]:
                best = (n, ctx.strip())
    return best


def main():
    parents = json.load(open(os.path.join(C.CACHE_DIR, "pharma_parents.json")))["parents"]
    tick = json.loads(_get("https://www.sec.gov/files/company_tickers.json") or b"{}")
    cik_by = {v["ticker"]: v["cik_str"] for v in tick.values()}
    cache = json.load(open(OUT)) if os.path.exists(OUT) else {}
    for p in parents:
        t = TICKERS.get(p["name"])
        if not t or p["ror_id"] in cache:
            continue
        cik = cik_by.get(t)
        if not cik:
            print("  %-30s no CIK for %s" % (p["name"], t)); continue
        sub = json.loads(_get("https://data.sec.gov/submissions/CIK%010d.json" % cik) or b"{}")
        rec = (sub.get("filings") or {}).get("recent") or {}
        hit = next((k for k, f in enumerate(rec.get("form") or []) if f in ("10-K", "20-F", "40-F")), None)
        if hit is None:
            print("  %-30s no annual report" % p["name"]); continue
        acc = rec["accessionNumber"][hit].replace("-", "")
        url = "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (cik, acc, rec["primaryDocument"][hit])
        if p["name"] in SKIP:
            print("  %-30s skipped (no reliable total-employee sentence)" % p["name"]); continue
        hc = MANUAL.get(p["name"]) or _headcount(_text(_get(url)))
        if not hc:
            print("  %-30s %s: no employee sentence found" % (p["name"], rec["form"][hit])); continue
        cache[p["ror_id"]] = {"name": p["name"], "employees": hc[0], "quote": hc[1][:260], "form": rec["form"][hit],
                              "filed": rec["filingDate"][hit], "url": url}
        print("  %-30s %7d  (%s %s)  …%s" % (p["name"], hc[0], rec["form"][hit], rec["filingDate"][hit], hc[1][60:170]))
        json.dump(cache, open(OUT, "w"), indent=1)
        time.sleep(0.4)
    print("wrote", OUT, len(cache), "companies")


if __name__ == "__main__":
    main()
