"""Three "ways to grow inside a pharma account" layers, one record per rolled-up
pharma parent (cache/pharma_parents.json):

  sites      each office / subsidiary of the company: papers in the last 12 months
             and how many of those credit BioRender            (OpenAlex)
  pipeline   every active interventional trial the company leads, grouped by
             disease area and phase, with result dates          (ClinicalTrials.gov)
  inventors  named people on the company's US patent applications filed in the
             last 3 years, and where they are based            (USPTO Open Data Portal)

Cache: cache/pharma_growth.json  {ror_id: {"sites":…, "pipeline":…, "inventors":…}}
Run:   python3 fetch_pharma_growth.py [name …]     (names limit the run)
"""
import os
import re
import sys
import json
import datetime
import urllib.error
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                 # noqa: E402
import fetch_sources as F          # noqa: E402
import rollup                      # noqa: E402

OA = "https://api.openalex.org"
CACHE = "pharma_growth.json"
TODAY = datetime.date.today()
Y1 = (TODAY - datetime.timedelta(days=365)).isoformat()
Y3 = (TODAY - datetime.timedelta(days=3 * 365)).isoformat()
ACTIVE = "RECRUITING|ACTIVE_NOT_RECRUITING|NOT_YET_RECRUITING|ENROLLING_BY_INVITATION"

# Disease area from the trial's listed conditions. First match wins; order matters.
AREAS = [
    ("Oncology", r"cancer|carcinoma|tumou?r|lymphoma|leuk|myeloma|neoplas|melanoma|sarcoma|glioma|glioblastoma|malignan|metasta|myelodysplas|myelofibrosis"),
    ("Vaccines & infectious disease", r"vaccin|respiratory tract|infect|influenza|covid|sars|hiv|hepatitis|rsv|respiratory syncytial|pneumococc|mening|malaria|tubercul|lyme|virus|bacter|fung|sepsis|clostrid|zoster|dengue|mpox"),
    ("Immunology & inflammation", r"arthritis|lupus|psoria|crohn|colitis|dermatitis|inflammat|autoimmun|spondyl|alopecia|vitiligo|hidradenitis|sjogren|sjögren|scleroderma|sclerosis, systemic|eczema|urticaria|myasthenia|transplant|graft"),
    ("Metabolic & obesity", r"diabet|obes|overweight|weight|metabolic|nash|mash|steatohepatitis|lipid|cholesterol|dyslipid|fatty liver"),
    ("Cardiovascular & kidney", r"heart|cardi|hypertens|atrial|coronary|thrombo|stroke|vascular|kidney|renal|nephro|amyloid cardiomyopathy"),
    ("Neuroscience", r"alzheimer|parkinson|multiple sclerosis|epilep|seizure|migraine|depress|schizophren|bipolar|anxiety|neuro|dementia|huntington|\bals\b|amyotrophic|spinal muscular|pain|sleep|narcolep|autism|adhd"),
    ("Blood disorders", r"hemophilia|haemophilia|sickle|thalass|anemia|anaemia|bleeding|von willebrand|thrombocytopenia|neutropenia|hemoglobinuria"),
    ("Respiratory", r"asthma|copd|pulmonary|lung disease|cystic fibrosis|bronch|cough|fibrosis, pulmonary"),
    ("Rare & genetic disease", r"dystroph|rare|genetic|inherited|lysosomal|fabry|gaucher|pompe|achondroplasia|duchenne|syndrome"),
    ("Eye", r"macular|retin|ocular|ophthalm|glaucoma|dry eye|uveitis"),
    ("Healthy volunteers", r"healthy"),
]
AREAS = [(n, re.compile(p, re.I)) for n, p in AREAS]


def area_of(conds, title=""):
    txt = " ; ".join(conds or []) or title or ""
    for n, rx in AREAS:
        if rx.search(txt):
            return n
    return "Other"


def _short(r):
    return (r or "").rstrip("/").split("/")[-1]


# ------------------------------------------------------------------ 1. sites
def sites(p):
    ror = p["ror_id"]
    mem = [m for m in p["rors"]]
    base = f"authorships.institutions.ror:{rollup.q(ror)},from_publication_date:{Y1},type:article|review|preprint"
    def grp(extra=""):
        r = F._get(f"{OA}/works", {"filter": base + extra, "group_by": "authorships.institutions.ror",
                                   "per-page": 200}, "openalex")
        return {g["key"]: g["count"] for g in (r.get("group_by") or [])}
    allc = grp()
    brc = grp(",fulltext.search:biorender")
    meta = {}
    for k in range(0, len(mem), 40):
        chunk = mem[k:k + 40]
        r = F._get(f"{OA}/institutions", {"filter": "ror:" + "|".join(chunk), "per-page": 50,
                                          "select": "ror,display_name,geo"}, "openalex")
        for x in r.get("results") or []:
            g = x.get("geo") or {}
            meta[x.get("ror")] = (x.get("display_name"), g.get("city"), g.get("country"))
    out = []
    for m in mem:
        n = allc.get(m, 0)
        if not n:
            continue
        nm, city, country = meta.get(m, (None, None, None))
        out.append({"ror": _short(m), "name": nm or _short(m), "city": city, "country": country,
                    "works": n, "br": brc.get(m, 0)})
    out.sort(key=lambda s: -s["works"])
    for x in out[:25]:
        if x["works"] >= 20:
            try:
                x["profile"] = site_profile(x["ror"])
            except Exception:  # noqa: BLE001
                pass
    return {"n": len(out), "with_br": sum(1 for s in out if s["br"]), "list": out[:25]}


# What a location publishes: fields, subfields, and the teams named on its papers.
# "Laboratory science" is our own grouping of OpenAlex fields, the ones whose
# papers usually carry drawn scientific figures; everything else (medicine,
# health economics, statistics…) is counted as clinical and other.
LAB_FIELDS = {"Biochemistry, Genetics and Molecular Biology", "Immunology and Microbiology", "Neuroscience",
              "Pharmacology, Toxicology and Pharmaceutics", "Agricultural and Biological Sciences",
              "Chemistry", "Chemical Engineering", "Materials Science"}
TEAM_RX = re.compile(r"department|division|unit\b|research|development|r&d|medical|affairs|oncolog|scienc|biolog|safety|"
                     r"statistic|epidemiolog|outcomes|vaccin|clinical|pharmacolog|discovery|regulatory|evidence|"
                     r"immunolog|neurosci|genetic|genomic|chemistry|laborator|institute|cent(er|re)\b|access|economics", re.I)
ADDR_RX = re.compile(r"\d|\b(ltd|inc|llc|gmbh|plc|s\.a|co\.|corp|limited|road|street|avenue|park|campus)\b", re.I)


def site_profile(short_ror):
    """Fields, subfields and named teams for one location's papers in the last 12 months."""
    full = "https://ror.org/" + short_ror
    base = f"authorships.institutions.ror:{full},from_publication_date:{Y1},type:article|review|preprint"

    def grp(key):
        r = F._get(f"{OA}/works", {"filter": base, "group_by": key, "per-page": 200}, "openalex")
        return [(g.get("key_display_name"), g["count"]) for g in (r.get("group_by") or [])
                if g.get("key_display_name") and g["count"]]
    fields, subs = grp("primary_topic.field.id"), grp("primary_topic.subfield.id")
    tot = sum(c for _, c in fields)
    lab = sum(c for n, c in fields if n in LAB_FIELDS)
    teams, sampled, named = Counter(), 0, 0
    r = F._get(f"{OA}/works", {"filter": base, "per-page": 200, "select": "id,authorships"}, "openalex")
    for w in r.get("results") or []:
        sampled += 1
        here = set()
        for a in w.get("authorships") or []:
            if not any((i.get("ror") or "").endswith(short_ror) for i in a.get("institutions") or []):
                continue
            for raw in a.get("raw_affiliation_strings") or []:
                for seg in re.split(r"[,;]", raw):
                    seg = re.sub(r"\s+", " ", seg).strip(" .")
                    if 6 <= len(seg) <= 70 and TEAM_RX.search(seg) and not ADDR_RX.search(seg):
                        here.add(seg)
        if here:
            named += 1
        for t in here:
            teams[t.lower()] += 1
            teams_name.setdefault(t.lower(), t)
    top = [[teams_name[k], c] for k, c in teams.most_common(6) if c >= 2]
    return {"topics_n": tot, "lab": lab, "fields": [[n, c] for n, c in fields[:5]],
            "subfields": [[n, c] for n, c in subs[:6]], "teams": top,
            "teams_sampled": sampled, "teams_named": named}


teams_name = {}


# ---------------------------------------------------- 1b. functions (the chain)
# Where in the company a paper comes from, read from the team named in each
# author's affiliation line. First match wins, so the order matters: the more
# specific downstream functions are tested before the broad word "research".
FUNCTIONS = [
    ("Health economics, outcomes & market access", r"health economics|outcomes research|\bheor\b|real[- ]world|\brwe\b|epidemiolog|market access|value (and|&) access|value evidence|evidence generation|pricing|reimbursement|patient[- ]centered outcomes"),
    ("Medical affairs", r"medical affairs|global medical|medical department|medical (and|&) scientific affairs|scientific affairs|medical science liaison|medical information|medical strategy|\bmedical\b(?! (chemistry|device))"),
    ("Regulatory & drug safety", r"regulatory|pharmacovigilance|drug safety|patient safety|safety (surveillance|science|risk)|benefit[- ]risk|quality assurance"),
    ("Manufacturing, formulation & CMC", r"\bcmc\b|manufactur|process (development|chemistry|engineering|science|research)|formulation|analytical (development|science|research|chemistry)|pharmaceutical (science|development|technolog|r&d)|drug product|drug substance|technical operations|supply|bioprocess|device|material science|materials science|quality control"),
    ("Clinical development & biostatistics", r"\bclinical (development|research|science|operations|pharmacology|trial)|biostatistic|statistic|biometric|data science|data management|late[- ]stage|global development|product development|development sciences|\bclinical"),
    ("Translational & preclinical", r"translational|preclinical|nonclinical|non-clinical|toxicolog|dmpk|pharmacokinetic|drug metabolism|safety assessment|biomarker|bioanalytic|pharmacometric|quantitative pharmacology|modeling (and|&) simulation|model-informed|investigative|pathology|precision medicine|early development|experimental medicine"),
    ("Research & development (stage not stated)", r"^(\w+ )?(worldwide |global )?(research (and|&) (early )?development|r ?& ?d)( center| centre)?$"),
    ("Discovery research", r"discovery|research|biolog|chemistry|immunolog|neurosci|genetic|genomic|proteomic|protein|antibod|cell|molecular|structural|computational|bioinformatic|pharmacolog|virolog|microbiolog|laborator|\br&d\b|scienc|technolog"),
    ("Therapy-area or business unit (function not stated)", r"vaccin|oncolog|hematolog|rare disease|internal medicine|inflammation|specialty care|biopharma|therapeutic|infectious|cardiovascular|metabol|respiratory|neurolog|ophthalm|dermatolog|animal health|crop|consumer"),
]
FUNCTIONS = [(n, re.compile(p, re.I)) for n, p in FUNCTIONS]
FN_ORDER = ["Discovery research", "Translational & preclinical", "Clinical development & biostatistics",
            "Regulatory & drug safety", "Manufacturing, formulation & CMC", "Medical affairs",
            "Health economics, outcomes & market access", "Research & development (stage not stated)",
            "Therapy-area or business unit (function not stated)", "Team not stated"]


def function_of(seg):
    for n, rx in FUNCTIONS:
        if rx.search(seg):
            return n
    return None


def functions(short_rors):
    """Papers, people and BioRender credits by company function, last 12 months.
    short_rors = the company's locations (ROR ids without the URL)."""
    full = "|".join("https://ror.org/" + r for r in short_rors)
    base = f"authorships.institutions.ror:{full},from_publication_date:{Y1},type:article|review|preprint"

    def pages(flt, select):
        for page in range(1, 51):          # page paging reaches 10,000 papers, more than any company has
            r = F._get(f"{OA}/works", {"filter": flt, "per-page": 200, "page": page, "select": select}, "openalex")
            res = r.get("results") or []
            for w in res:
                yield w
            if len(res) < 200:
                break
    br_ids = {w["id"] for w in pages(base + ",fulltext.search:biorender", "id")}
    fn = defaultdict(lambda: {"papers": 0, "br": 0, "people": set(), "br_people": set(), "teams": Counter(), "team_br": Counter()})
    names, total = {}, 0
    mine = set(short_rors)
    for w in pages(base, "id,authorships"):
        total += 1
        is_br = w["id"] in br_ids
        here = defaultdict(set)            # function -> teams named on this paper
        who, anyone = defaultdict(set), set()
        for a in w.get("authorships") or []:
            if not any(_short(i.get("ror")) in mine for i in a.get("institutions") or []):
                continue
            aid = (a.get("author") or {}).get("id")
            # only the affiliation lines that belong to this company, not the author's other employers
            ids = {i.get("id") for i in a.get("institutions") or [] if _short(i.get("ror")) in mine}
            for aff in a.get("affiliations") or []:
                if not (ids & set(aff.get("institution_ids") or [])):
                    continue
                for seg in re.split(r"[,;]", aff.get("raw_affiliation_string") or ""):
                    seg = re.sub(r"\s+", " ", seg).strip(" .")
                    if not (6 <= len(seg) <= 70) or ADDR_RX.search(seg) or re.match(r"(and|&) ", seg, re.I):
                        continue
                    f = function_of(seg)
                    if f:
                        here[f].add(seg.lower())
                        names.setdefault(seg.lower(), seg)
                        who[f].add(aid)
            anyone.add(aid)
        if not here:
            here["Team not stated"]
            who["Team not stated"] = set(anyone)
        for f, teams in here.items():
            d = fn[f]
            d["papers"] += 1
            d["people"] |= who[f]
            if is_br:
                d["br"] += 1
                d["br_people"] |= who[f]
            for t in teams:
                d["teams"][t] += 1
                if is_br:
                    d["team_br"][t] += 1
    out = []
    for f in FN_ORDER:
        if f not in fn:
            continue
        d = fn[f]
        out.append({"fn": f, "papers": d["papers"], "br": d["br"], "people": len(d["people"] - {None}),
                    "br_people": len(d["br_people"] - {None}),
                    "teams": [[names[t], c, d["team_br"].get(t, 0)] for t, c in d["teams"].most_common(8) if c >= 2]})
    return {"papers": total, "br": len(br_ids), "list": out}


# --------------------------------------------------------------- 2. pipeline
def _lead_terms(p):
    """Search words for ClinicalTrials.gov, taken from the parent's own match rule."""
    out = []
    for alt in p["match"].split("|"):
        t = re.sub(r"\\b|\^|\$", "", alt).replace("[- ]", " ").replace("\\", "").strip(" ,")
        if t and len(t) > 2:
            out.append(t)
    return out or [p["name"]]


# ClinicalTrials.gov matches whole words, so partial names need spelling out.
CT_NAMES = {
    "Moderna": ["ModernaTX"],
    "Vertex Pharmaceuticals": ["Vertex Pharmaceuticals"],
    "Jazz Pharmaceuticals": ["Jazz Pharmaceuticals"],
    "Bluebird Bio": ["bluebird bio"],
}


def pipeline(p):
    rx = re.compile(p["match"], re.I)
    seen = {}
    for term in CT_NAMES.get(p["name"]) or _lead_terms(p):
        token = None
        for _ in range(12):
            params = {"query.lead": term, "filter.overallStatus": ACTIVE,
                      "fields": "NCTId|BriefTitle|LeadSponsorName|Phase|OverallStatus|Condition|PrimaryCompletionDate|StudyType",
                      "pageSize": 100}
            if token:
                params["pageToken"] = token
            page = F._get(F.CTGOV, params, "clinicaltrials", tries=3, hard=40, sock=25)
            for s in page.get("studies") or []:
                ps = s.get("protocolSection") or {}
                sp = ((ps.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("name") or ""
                if not rx.search(sp):
                    continue
                dm = ps.get("designModule") or {}
                if (dm.get("studyType") or "INTERVENTIONAL") != "INTERVENTIONAL":
                    continue
                idm = ps.get("identificationModule") or {}
                sm = ps.get("statusModule") or {}
                conds = (ps.get("conditionsModule") or {}).get("conditions") or []
                ph = dm.get("phases") or []
                d = (sm.get("primaryCompletionDateStruct") or {}).get("date") or ""
                if len(d) == 7:
                    d += "-01"
                seen[idm.get("nctId")] = {
                    "nct": idm.get("nctId"), "title": idm.get("briefTitle"),
                    "phase": "/".join(x.replace("PHASE", "").replace("EARLY_", "Early ").strip("_") for x in ph if x != "NA") or None,
                    "cond": conds[0] if conds else None, "area": area_of(conds, idm.get("briefTitle") or ""),
                    "due": d or None}
            token = page.get("nextPageToken")
            if not token:
                break
    trials = list(seen.values())
    soon_hi = (TODAY + datetime.timedelta(days=365)).isoformat()
    today = TODAY.isoformat()
    by = defaultdict(lambda: {"n": 0, "late": 0, "due": 0})
    for t in trials:
        a = by[t["area"]]
        a["n"] += 1
        if t["phase"] and re.search(r"[23]", t["phase"]):
            a["late"] += 1
        if t["due"] and today <= t["due"] <= soon_hi:
            a["due"] += 1
    areas = sorted(([k, v["n"], v["late"], v["due"]] for k, v in by.items()), key=lambda x: -x[1])
    due = sorted((t for t in trials if t["due"] and today <= t["due"] <= soon_hi),
                 key=lambda t: (t["due"], t["phase"] or ""))
    late_first = sorted(due, key=lambda t: (0 if (t["phase"] and "3" in t["phase"]) else 1, t["due"]))
    # "next" is the short list shown on the page; "all_due" is every result due in
    # the next 12 months, soonest first, for the chat's export.
    return {"n": len(trials), "due12": len(due), "areas": areas, "next": late_first[:10], "all_due": due}


# -------------------------------------------------------------- 3. inventors
# USPTO matches the applicant name as a whole phrase, so a few need their legal name.
PATENT_NAMES = {
    "Vertex Pharmaceuticals": ["Vertex Pharmaceuticals Incorporated"],
    "Jazz Pharmaceuticals": ["Jazz Pharmaceuticals Ireland Limited", "Jazz Pharmaceuticals, Inc."],
    "Bluebird Bio": ["bluebird bio, Inc."],
    "Moderna": ["ModernaTX, Inc."],
}


def inventors(p):
    rx = re.compile(p["match"], re.I)
    people = {}
    apps = 0
    cities = Counter()
    for term in PATENT_NAMES.get(p["name"]) or _lead_terms(p):
        for pg in range(6):
            body = {"q": f'applicationMetaData.firstApplicantName:"{term}"',
                    "rangeFilters": [{"field": "applicationMetaData.filingDate",
                                      "valueFrom": Y3, "valueTo": TODAY.isoformat()}],
                    "sort": [{"field": "applicationMetaData.filingDate", "order": "desc"}],
                    "fields": ["applicationNumberText", "applicationMetaData.firstApplicantName",
                               "applicationMetaData.inventorBag", "applicationMetaData.inventionTitle",
                               "applicationMetaData.filingDate"],
                    "pagination": {"offset": pg * 100, "limit": 100}}
            try:
                resp = F._post(F.USPTO, body, "uspto")
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    return {"error": "no_key"}
                if e.code == 404:
                    break
                raise
            except RuntimeError as e:          # ODP answers 404 when a search has no hits
                if "404" in str(e):
                    break
                raise
            recs = resp.get("patentFileWrapperDataBag") or []
            for w in recs:
                md = w.get("applicationMetaData") or {}
                if not rx.search(md.get("firstApplicantName") or ""):
                    continue
                apps += 1
                for inv in md.get("inventorBag") or []:
                    nm = (inv.get("inventorNameText") or "").strip()
                    if not nm:
                        continue
                    res = next((a for a in (inv.get("correspondenceAddressBag") or [])
                                if a.get("postalAddressCategory") == "residence"),
                               (inv.get("correspondenceAddressBag") or [{}])[0])
                    loc = ", ".join(x for x in ((res.get("cityName") or "").title(),
                                                res.get("geographicRegionCode") or res.get("countryCode")) if x)
                    r = people.setdefault(nm.lower(), {"n": nm.title() if nm.isupper() else nm, "k": 0,
                                                       "loc": loc, "t": md.get("inventionTitle"),
                                                       "d": md.get("filingDate"),
                                                       "q": " ".join(x for x in (((inv.get("firstName") or "").split() or [""])[0], inv.get("lastName") or "") if x)})
                    r["k"] += 1
                    if (md.get("filingDate") or "") > (r["d"] or ""):
                        r["d"], r["t"] = md.get("filingDate"), md.get("inventionTitle")
            if len(recs) < 100:
                break
    for r in people.values():
        if r["loc"]:
            cities[r["loc"]] += 1
    top = sorted(people.values(), key=lambda r: (-r["k"], r["n"]))[:8]
    # A fixed random sample of everyone else: do they also publish papers at this
    # company? (OpenAlex author search on first + last name — rough.)
    import random
    rest = sorted((r for r in people.values() if r not in top), key=lambda r: r["n"])
    random.Random(7).shuffle(rest)
    sample = rest[:30]
    for r in top + sample:
        try:
            a = F._get(f"{OA}/authors", {"filter": f"display_name.search:{(r.get('q') or r['n']).replace(',', ' ')},"
                                                   f"last_known_institutions.ror:{rollup.q(p['ror_id'])}",
                                         "per-page": 1, "select": "id,works_count"}, "openalex")
            res = a.get("results") or []
            r["pub"] = (res[0].get("works_count") or 0) if res else 0
        except Exception:  # noqa: BLE001
            r["pub"] = None
    for r in people.values():
        r.pop("q", None)
    checked = [r for r in sample if r.get("pub") is not None]
    quiet = [r for r in checked if r["pub"] == 0]
    return {"apps": apps, "n": len(people), "cities": cities.most_common(6), "top": top,
            "samp_n": len(checked), "samp_quiet": len(quiet), "quiet": quiet[:8]}


def main():
    parents = json.load(open(os.path.join(C.CACHE_DIR, "pharma_parents.json")))["parents"]
    want = [a.lower() for a in sys.argv[1:]]
    if want:
        parents = [p for p in parents if any(w in p["name"].lower() for w in want)]
    cache = F._load(CACHE) or {}
    for k, p in enumerate(parents, 1):
        rec = cache.get(p["ror_id"]) or {}
        for key, fn in (("sites", sites), ("pipeline", pipeline), ("inventors", inventors)):
            if key in rec and not rec[key].get("error") and not want:
                continue
            try:
                rec[key] = fn(p)
            except Exception as e:  # noqa: BLE001
                rec[key] = {"error": str(e)[:160]}
        rec["name"] = p["name"]
        cache[p["ror_id"]] = rec
        F._save(CACHE, cache)
        s, pl, iv = rec["sites"], rec["pipeline"], rec["inventors"]
        print(f"[{k}/{len(parents)}] {p['name']}: sites {s.get('n', s.get('error'))} "
              f"({s.get('with_br', '-')} with BR) · trials {pl.get('n', pl.get('error'))} "
              f"({pl.get('due12', '-')} due) · patents {iv.get('apps', iv.get('error'))} "
              f"/ {iv.get('n', '-')} inventors", flush=True)


if __name__ == "__main__":
    main()
