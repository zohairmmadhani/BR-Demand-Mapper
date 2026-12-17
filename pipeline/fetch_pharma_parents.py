"""Pin the big pharma / biotech parents to their correct headquarters record.

Why: the ROR affiliation matcher was built for university-style strings and
fails on corporate sponsor names (Pfizer -> no match, Bristol-Myers Squibb ->
a science museum, Eli Lilly -> its Canada office). This builds a small curated
table — cache/pharma_parents.json — that build.py and the OpenAlex scrapers
use to (1) attribute trial sponsors to the right company and (2) roll each
company's country offices and subsidiaries up into one account.

Each parent is resolved against OpenAlex (/institutions, type:company) and its
children come from OpenAlex's own `lineage` tree — no hand-typed IDs. The list
of companies and the sponsor-name patterns below are the editable part.
"""
import json, os, time, urllib.parse, urllib.request
import config as C

UA = "biorender-demand-mapper/1.0 (mailto:demand-mapper@example.com)"
OUT = os.path.join(C.CACHE_DIR, "pharma_parents.json")

# (display name, OpenAlex search term, sponsor-name regex, extra search terms to fold in, lineage to split out)
COMPANIES = [
    ("Pfizer", "Pfizer", r"\bpfizer\b", [], []),
    ("Johnson & Johnson (Janssen)", "Johnson & Johnson", r"johnson & johnson|\bjanssen\b", [], []),
    ("Roche", "Roche", r"\broche\b", [], ["Genentech"]),
    ("Genentech", "Genentech", r"\bgenentech\b", [], []),
    ("Merck & Co. (MSD)", "Merck & Co", r"merck sharp|merck & co|\bmsd\b", [], []),
    ("Merck KGaA", "Merck KGaA", r"merck kgaa|merck healthcare|emd serono", [], []),
    ("AbbVie", "AbbVie", r"\babbvie\b", [], []),
    ("Novartis", "Novartis", r"\bnovartis\b", [], []),
    ("Bristol-Myers Squibb", "Bristol-Myers Squibb", r"bristol[- ]myers|juno therapeutics|\bcelgene\b", [], []),
    ("Sanofi", "Sanofi", r"\bsanofi\b|\bgenzyme\b", [], []),
    ("AstraZeneca", "AstraZeneca", r"\bastrazeneca\b|\bmedimmune\b", [], []),
    ("GSK", "GlaxoSmithKline", r"glaxosmithkline|\bgsk\b", [], []),
    ("Eli Lilly", "Eli Lilly", r"\beli lilly\b", [], []),
    ("Novo Nordisk", "Novo Nordisk", r"\bnovo nordisk\b", [], []),
    ("Amgen", "Amgen", r"\bamgen\b", [], []),
    ("Gilead Sciences (Kite)", "Gilead Sciences", r"\bgilead\b|\bkite pharma\b|kite, a gilead", ["Kite Pharma"], []),
    ("Takeda", "Takeda", r"\btakeda\b", ["Takeda Oncology"], []),
    ("Boehringer Ingelheim", "Boehringer Ingelheim", r"\bboehringer\b", [], []),
    ("Bayer", "Bayer", r"^bayer\b", [], []),
    ("Moderna", "Moderna", r"\bmoderna", [], []),
    ("Regeneron", "Regeneron", r"\bregeneron\b", [], []),
    ("Vertex Pharmaceuticals", "Vertex Pharmaceuticals", r"\bvertex pharma", [], []),
    ("Daiichi Sankyo", "Daiichi Sankyo", r"\bdaiichi", [], []),
    ("Astellas", "Astellas", r"\bastellas\b", [], []),
    ("BioNTech", "BioNTech", r"\bbiontech\b", [], []),
    ("CSL", "CSL Behring", r"^csl\b", [], []),
    ("Otsuka", "Otsuka", r"\botsuka\b", [], []),
    ("Biogen", "Biogen", r"\bbiogen\b", [], []),
    ("Teva", "Teva", r"\bteva\b", [], []),
    ("Eisai", "Eisai", r"\beisai\b", [], []),
    ("UCB", "UCB Pharma", r"^ucb\b", [], []),
    ("Chugai", "Chugai", r"\bchugai\b", [], []),
    ("Servier", "Servier", r"\bservier\b", [], []),
    ("Novavax", "Novavax", r"\bnovavax\b", [], []),
    ("Jazz Pharmaceuticals", "Jazz Pharmaceuticals", r"\bjazz pharma", [], []),
    ("BeiGene", "BeiGene", r"\bbeigene\b|\bbeone\b", [], []),
    ("Incyte", "Incyte", r"\bincyte\b", [], []),
    ("Alnylam", "Alnylam", r"\balnylam\b", [], []),
    ("Ipsen", "Ipsen", r"^ipsen\b", [], []),
    ("Lundbeck", "Lundbeck", r"\blundbeck\b", [], []),
    ("Genmab", "Genmab", r"\bgenmab\b", [], []),
    ("Bluebird Bio", "Bluebird Bio", r"\bbluebird bio", [], []),
    ("CRISPR Therapeutics", "CRISPR Therapeutics", r"\bcrispr therapeutics\b", [], []),
    ("Seagen", "Seagen", r"\bseagen\b|seattle genetics", [], []),
    ("Zoetis", "Zoetis", r"\bzoetis\b", [], []),   # animal health; BioRender publishes a company page for it
]
SEL = "id,ror,display_name,country_code,works_count,lineage,geo"


def _get(path, **q):
    u = "https://api.openalex.org/" + path + "?" + urllib.parse.urlencode(q)
    for n in range(4):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.load(r)
        except Exception:  # noqa: BLE001
            time.sleep(2 * (n + 1))
    return {}


def _root(term):
    """The headquarters record: among company results naming the term, the one
    highest in the lineage tree (ties -> most works)."""
    res = (_get("institutions", search=term, filter="type:company",
                **{"per-page": 6, "select": SEL}).get("results") or [])
    tok = term.split()[0].lower()
    res = [x for x in res if tok in x["display_name"].lower() and x.get("ror")]
    if not res:
        return None
    return sorted(res, key=lambda x: (len(x["lineage"]), -x["works_count"]))[0]


def _children(oid):
    out, page = [], 1
    while True:
        r = _get("institutions", filter="lineage:%s" % oid,
                 **{"per-page": 200, "page": page, "select": "id,ror,display_name,lineage"})
        res = r.get("results") or []
        out += res
        if len(res) < 200:
            return out
        page += 1


def main():
    parents = []
    for name, term, rx, extra, split in COMPANIES:
        root = _root(term)
        if not root:
            print("  ! no record for", name)
            continue
        oid = root["id"].split("/")[-1]
        kids = _children(oid)
        drop = set()
        for s in split:                                  # e.g. Genentech is its own account, not Roche's
            sr = _root(s)
            if sr:
                drop.add(sr["id"])
        kids = [k for k in kids if not (drop & set(k["lineage"]))]
        rors = [root["ror"]] + [k["ror"] for k in kids if k.get("ror") and k["ror"] != root["ror"]]
        for e in extra:                                  # acquired units that sit outside the lineage tree
            er = _root(e)
            if er and er["ror"] not in rors:
                rors.append(er["ror"])
                rors += [k["ror"] for k in _children(er["id"].split("/")[-1]) if k.get("ror") and k["ror"] not in rors]
        g = root.get("geo") or {}
        parents.append({"name": name, "ror_id": root["ror"], "openalex_name": root["display_name"],
                        "lat": g.get("latitude"), "lng": g.get("longitude"), "city": g.get("city"),
                        "country": g.get("country"), "country_code": g.get("country_code"),
                        "match": rx, "rors": rors[:90]})
        print("  %-30s %-34s %-14s %3d records" % (name, root["display_name"][:34], g.get("city"), len(rors)))
        time.sleep(0.15)
    json.dump({"parents": parents}, open(OUT, "w"), indent=1)
    print("wrote", OUT, len(parents), "companies")


if __name__ == "__main__":
    main()
