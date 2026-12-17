"""BioRender's own stated usage at named pharma companies.

BioRender publishes a page per company (biorender.com/companies/<slug>, listed in
its public sitemap) with "Number of Users", "Number of Illustrations", posters,
presentations and countries. It is the only first-party number for how many
people at a company already use BioRender. "Users" is not defined on the page
and most likely counts registered accounts, free ones included, not paid seats.

Writes cache/br_company_pages.json keyed by our ror_id.
"""
import os
import re
import sys
import json
import html
import datetime as _dt
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402

OUT = os.path.join(C.CACHE_DIR, "br_company_pages.json")
UA = "biorender-demand-mapper/1.0 (mailto:demand-mapper@example.com)"
BASE = "https://www.biorender.com/companies/"
# page slug -> the account(s) on our map it covers (names from fetch_pharma_parents.py)
SLUGS = {
    "pfizer": ["Pfizer"],
    "roche": ["Roche", "Genentech"],            # the page says "Roche and Genentech"
    "novartis": ["Novartis"],
    "gsk": ["GSK"],
    "eli-lilly": ["Eli Lilly"],
    "johnson-and-johnson": ["Johnson & Johnson (Janssen)"],
    "novo-nordisk": ["Novo Nordisk"],
    "takeda": ["Takeda"],
    "regeneron": ["Regeneron"],
    "bristol-myers-squibb": ["Bristol-Myers Squibb"],
    "vertex": ["Vertex Pharmaceuticals"],
    "gilead-sciences": ["Gilead Sciences (Kite)"],
    "zoetis": ["Zoetis"],
}
FIELDS = [("users", "Number of Users"), ("illustrations", "Number of Illustrations"),
          ("posters", "Number of Posters"), ("presentations", "Number of Presentations"),
          ("countries", "Number of Countries")]


def _text(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        s = r.read().decode("utf-8", "replace")
    s = re.sub(r"<script.*?</script>|<style.*?</style>", "", s, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s)))


def main():
    with open(os.path.join(C.CACHE_DIR, "pharma_parents.json"), encoding="utf-8") as f:
        ror_of = {p["name"]: p["ror_id"] for p in json.load(f)["parents"]}
    out, today = {}, _dt.date.today().isoformat()
    for slug, names in SLUGS.items():
        url = BASE + slug
        try:
            t = _text(url)
        except Exception as e:                          # noqa: BLE001
            print("%s - ERROR %s" % (slug, e))
            continue
        rec = {"url": url, "fetched": today, "covers": names}
        for key, label in FIELDS:
            m = re.search(re.escape(label) + r"\s+([\d,]+)", t)
            if m:
                rec[key] = int(m.group(1).replace(",", ""))
        m = re.search(r"Supporting researchers[^.]{0,90}?(?= Number of Users)", t)
        if m:
            rec["tagline"] = m.group(0).strip()
        if "users" not in rec:
            print("%s - no user count on page" % slug)
            continue
        for n in names:
            if n in ror_of:
                out[ror_of[n]] = rec
        print("%-22s users %6d  illustrations %6d" % (slug, rec["users"], rec.get("illustrations", 0)))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("DONE - %d accounts" % len(out))


if __name__ == "__main__":
    main()
