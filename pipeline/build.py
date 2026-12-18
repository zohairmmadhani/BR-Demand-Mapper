"""
build.py — THE BRAIN (offline, multi-layer "Visual Bottleneck Radar").

Reads every cached trigger layer + geocode + enrichment and turns them into the
small static files the web page reads. In order it:

  a) loads the trigger layers (corrections, retractions, in-press, patents)
  b) groups triggers by institution (via the ROR geocode) and joins enrichment
  c) computes TRANSPARENT signals, each a PERCENTILE RANK across institutions
  d) blends them (weights from config) into one opportunity score + Hot/Warm/Cold
  e) recommends a Full-Serve "play" and auto-writes a plain-English pitch
  f) computes a starting ROI sample (the web calculator edits it live)
  g) writes web/data/{institutions.json, summary.json, leads.csv}

No number here is invented: it comes from a cached public record or an editable
assumption in config.py.
"""

from __future__ import annotations
import bisect
import csv
import datetime as _dt
import json
import os
import re
from collections import Counter, defaultdict

import config as C

LAYER_FILES = {
    "corrections.json": "figure_corrections",
    "retractions.json": "retractions",
    "preprints.json": "preprints",
    "inpress.json": "in_press",
    "patents.json": "patent_drawings",
}


def load(name, required=True):
    path = os.path.join(C.CACHE_DIR, name)
    if not os.path.exists(path):
        if required:
            raise SystemExit(f"Missing cache {path} — run fetch_sources.py first.")
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def percentile_ranks(values):
    n = len(values)
    if n == 0:
        return []
    srt = sorted(values)
    out = []
    for v in values:
        lo = bisect.bisect_left(srt, v)
        hi = bisect.bisect_right(srt, v)
        out.append(round(100.0 * ((lo + hi) / 2.0) / n, 1))
    return out


def segment_of(types):
    t = set(types or [])
    for key in ("company", "healthcare", "education", "facility", "nonprofit", "government"):
        if key in t:
            return C.ORG_TYPE_SEGMENT[key]
    return "Other"


_REGION_OF = {cc: region for region, ccs in C.REGIONS.items() for cc in ccs}


def region_of(country_code):
    return _REGION_OF.get((country_code or "").upper(), "Other")


_FIELD_TERMS = {field: [kw.lower() for kw in kws] for field, kws in C.FIELDS.items()}


def fields_of(triggers):
    """Abstract an org's triggers up to the research FIELDS they cluster in, by
    scanning each trigger's title + venue text. Returns [{field, count}] ranked,
    so the UI can show 'what they work on' instead of every paper headline."""
    tally = Counter()
    for t in triggers:
        text = ((t.get("title") or "") + " " + (t.get("venue") or "")).lower()
        if not text.strip():
            continue
        for field, kws in _FIELD_TERMS.items():
            if any(kw in text for kw in kws):
                tally[field] += 1
    return [{"field": f, "count": n} for f, n in tally.most_common()]


def modality_breakdown(trs, ct_mods):
    """Per-complex-modality demand evidence for ONE org — the Full-Serve upsell
    story for accounts that already use BioRender. For each high-complexity
    modality it answers two questions an AE needs:
      • Where did they already slip?  (figure corrections / retractions whose
        title touches that modality — a published visual error in exactly the
        space where stock icons fail)
      • Where are they investing?     (in-press papers, patent-drawing fixes and
        complex-modality clinical trials in that modality)
    Returns [{field, figure_corrections, corrections, retractions, in_press,
    patents, trials, signals}] ranked so the sharpest upsell sits first. The
    market-level demand number per modality is joined in the UI from
    summary.supply_demand.by_modality, so every figure stays traceable."""
    agg = {}

    def row(f):
        return agg.setdefault(f, {"field": f, "figure_corrections": 0,
                                  "corrections": 0, "retractions": 0, "preprints": 0,
                                  "in_press": 0, "patents": 0, "trials": 0})
    for t in trs:
        for f in (t.get("_modalities") or []):
            r = row(f)
            ty = t.get("type")
            if ty == "correction":
                r["corrections"] += 1
                # "figure correction" must mean the SAME thing as the top-level
                # signal and the drawer's flagged-records list: a BioRender-fixable
                # schematic/diagram fix (biorender_helpable), NOT any figure mention
                # (figure_measured also catches blots/photos BioRender can't help).
                # Using figure_measured here made a modality card claim a "figure
                # correction" the top signal never counted. (other = total - this.)
                if t.get("biorender_helpable"):
                    r["figure_corrections"] += 1
            elif ty == "retraction":
                r["retractions"] += 1
            elif ty == "preprint":
                r["preprints"] += 1
            elif ty == "in_press":
                r["in_press"] += 1
            elif ty == "patent_drawing":
                r["patents"] += 1
    for cm in (ct_mods or []):
        row(cm["field"])["trials"] += cm.get("count", 0)
    out = list(agg.values())
    for r in out:
        r["signals"] = (r["corrections"] + r["retractions"]
                        + r["preprints"] + r["in_press"] + r["patents"])
        r["_score"] = (r["figure_corrections"] * 4
                       + (r["corrections"] - r["figure_corrections"]) * 2
                       + r["retractions"] * 2 + r["patents"] + r["in_press"]
                       + r["preprints"] + r["trials"])
    out.sort(key=lambda r: -r["_score"])
    for r in out:
        r.pop("_score", None)
    return out


def days_since(date_str):
    if not date_str:
        return 9999
    s = date_str[:10]
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            d = _dt.datetime.strptime(s[:len(fmt.replace("%Y", "2000").replace("%m", "01").replace("%d", "01"))], fmt).date()
            return max(0, (C.TODAY - d).days)
        except ValueError:
            continue
    return 9999


def human_ago(days):
    if days >= 9999:
        return "unknown"
    if days < 45:
        return f"{days} days"
    months = round(days / 30.4)
    return f"{months} months" if months < 18 else f"{round(days / 365.25, 1)} years"


def decay_weight(days):
    """Recency decay: a trigger HALF_LIFE_DAYS old counts half as much as a new one."""
    if days >= 9999:
        return 0.0
    return 0.5 ** (days / C.HALF_LIFE_DAYS)


_MOMENTUM_TYPE = {"correction": "figure_corrections", "retraction": "retractions",
                  "preprint": "preprints",
                  "in_press": "in_press", "patent_drawing": "patent_drawings"}


def _accel(recent, prior, recent_months=None, prior_months=None):
    """Turn a recent-count/prior-count pair into an acceleration verdict, rate-
    adjusted for the (usually unequal) length of the two windows."""
    recent_months = recent_months or max(C.MOMENTUM_RECENT_MONTHS, 1)
    prior_months = prior_months or max(C.WINDOW_MONTHS - C.MOMENTUM_RECENT_MONTHS, 1)
    r_rate, p_rate = recent / recent_months, prior / prior_months
    is_new = (prior == 0 and recent >= C.MOMENTUM_MIN_RECENT)
    accel = recent >= C.MOMENTUM_MIN_RECENT and (prior == 0 or r_rate >= p_rate * C.MOMENTUM_ACCEL_RATIO)
    ratio = round(r_rate / p_rate, 2) if p_rate > 0 else None
    return {"recent": recent, "prior": prior, "ratio": ratio,
            "accelerating": accel, "new": is_new}


def compute_momentum(trs):
    """Is this org's pain ACCELERATING? Split the window into a recent slice
    (last MOMENTUM_RECENT_MONTHS) and the prior slice, turn each into a per-month
    rate, and compare. 'accelerating' = recent rate is >= ACCEL_RATIO x the prior
    rate (or the signal is brand-new in the recent slice), with a small-sample
    floor so one stray correction isn't called a trend. Plain terms: not just
    'they have corrections' but 'their correction rate is speeding up'.
    """
    recent_days = C.MOMENTUM_RECENT_MONTHS * 30.4
    recent_months = max(C.MOMENTUM_RECENT_MONTHS, 1)
    prior_months = max(C.WINDOW_MONTHS - C.MOMENTUM_RECENT_MONTHS, 1)
    recent = defaultdict(int)
    prior = defaultdict(int)
    for t in trs:
        key = _MOMENTUM_TYPE.get(t["type"])
        if key is None:
            continue
        bucket = recent if days_since(t.get("date")) <= recent_days else prior
        bucket[key] += 1
        bucket["_all"] += 1
    out = {}
    for key in ("figure_corrections", "retractions", "in_press", "patent_drawings", "_all"):
        out[key] = _accel(recent.get(key, 0), prior.get(key, 0), recent_months, prior_months)
    return out


def trial_moment(phase, sponsor_class, status):
    """Heuristic lean for WHICH customer moment a trial points to — a labelled hint,
    not a fact. Industry late-phase / completed -> regulatory & commercial (launch,
    medical-affairs KOL decks, submission figures); industry early-phase -> investor
    (data readouts drive the next raise); academic / other -> publication."""
    p = phase or ""
    late = ("Phase 3" in p) or ("Phase 4" in p) or (status or "").lower().startswith("completed")
    industry = (sponsor_class or "") == "INDUSTRY"
    if industry and late:
        return "Regulatory / commercial"
    if industry:
        return "Investor"
    return "Publication"


def months_until(date_str):
    """Whole months from today to a YYYY-MM-DD date (negative = already past)."""
    if not date_str:
        return None
    try:
        import datetime
        d = datetime.date.fromisoformat(date_str[:10])
        t = datetime.date.today()
        return (d.year - t.year) * 12 + (d.month - t.month)
    except Exception:  # noqa: BLE001
        return None


def ct_metrics(ct_list):
    """Summarise an org's complex-modality clinical pipeline (ClinicalTrials.gov).
    Future-dated (planned) starts are clamped to 'today' so they count as current
    demand, not over-weighted. Returns decayed strength, recent/prior momentum,
    modality mix, and whether any lead sponsor is INDUSTRY (a company)."""
    recent_days = C.MOMENTUM_RECENT_MONTHS * 30.4
    strength = 0.0
    recent = prior = 0
    modcount = defaultdict(int)
    industry = False
    latest = None
    for r in ct_list:
        age = max(0, days_since(r.get("date")))   # planned/future start -> treat as now
        strength += decay_weight(age)
        if age <= recent_days:
            recent += 1
        else:
            prior += 1
        for m in r.get("modalities", []):
            modcount[m] += 1
        if (r.get("sponsor_class") or "") == "INDUSTRY":
            industry = True
        d = (r.get("date") or "")[:10]
        if d and (latest is None or d > latest):
            latest = d
    mods = [{"field": f, "count": n} for f, n in sorted(modcount.items(), key=lambda kv: -kv[1])]
    return {"n": len(ct_list), "strength": round(strength, 3),
            "recent": recent, "prior": prior, "modalities": mods,
            "industry": industry, "latest_date": latest,
            "momentum": _accel(recent, prior)}


LAYER_LABEL = {
    "figure_corrections": "figure correction", "retractions": "retraction",
    "in_press": "just-accepted paper", "patent_drawings": "USPTO drawing objection",
}

# Pre-lowercased modality vocabulary (built once from config).
_MODALITY_TERMS = {field: [kw.lower() for kw in kws] for field, kws in C.MODALITY_TERMS.items()}
# Whole-word matching: a keyword must not sit inside a longer word ("bite" must
# not fire on "trilobite", "lnp" not on another token).
_MODALITY_RX = {field: re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % "|".join(
    re.escape(kw.strip()) for kw in kws)) for field, kws in _MODALITY_TERMS.items()}


def detect_modalities(*texts):
    """Return the set of high-complexity modality fields a trigger's text touches.

    Scans the trigger's own title/venue (lower-cased). A match means the paper or
    patent is ABOUT a modality where off-the-shelf icons fail — so Full-Serve
    bespoke figure work is most needed. Kept explainable: we return which fields
    matched so the score can cite the evidence."""
    blob = " ".join(t for t in texts if t).lower()
    if not blob:
        return set()
    hits = set()
    for field, rx in _MODALITY_RX.items():
        if rx.search(blob):
            hits.add(field)
    return hits


def budget_raw(i):
    """Blend NIH $ + publication scale + patent activity + clinical-trial count into
    one 0-1 ability-to-pay score so well-funded companies (no NIH $) still rank as
    high-value. Every cap/weight is an editable assumption in config.BUDGET_MODEL."""
    b = {k: v["value"] for k, v in C.BUDGET_MODEL.items()}
    nih_c = min(1.0, (i["nih_funding_usd"] or 0) / b["nih_cap_usd"]) if b["nih_cap_usd"] else 0.0
    pub_c = min(1.0, (i["pub_volume"] or 0) / b["pub_cap"]) if b["pub_cap"] else 0.0
    pat_c = min(1.0, i["layers"]["patents"] / b["patent_cap"]) if b["patent_cap"] else 0.0
    ct_c = min(1.0, (i.get("n_ct_trials") or 0) / b["ct_cap"]) if b.get("ct_cap") else 0.0
    sec_c = min(1.0, (i.get("sec_rd_usd") or 0) / b["sec_rd_cap_usd"]) if b.get("sec_rd_cap_usd") else 0.0
    cordis_c = min(1.0, (i.get("cordis_eur") or 0) / b["cordis_cap_eur"]) if b.get("cordis_cap_eur") else 0.0
    raw = (b["w_nih"] * nih_c + b["w_pub"] * pub_c + b["w_patent"] * pat_c
           + b["w_ct"] * ct_c + b["w_sec_rd"] * sec_c + b.get("w_cordis", 0) * cordis_c)
    return raw, {"nih_component": round(nih_c, 3), "pub_component": round(pub_c, 3),
                 "patent_component": round(pat_c, 3), "ct_component": round(ct_c, 3),
                 "sec_rd_component": round(sec_c, 3), "cordis_component": round(cordis_c, 3),
                 "raw": round(raw, 3)}


def recommend_play(i):
    L = i["layers"]
    if i.get("rising_demand"):
        top = (i["ct_modalities"][0]["field"].split(" (")[0]) if i.get("ct_modalities") else "a complex modality"
        who = "biotech/pharma" if i.get("ct_industry") else "this group"
        return ("Rising-demand land play",
                f"{i['ct_recent']} recent {top} trial{'s' if i['ct_recent'] != 1 else ''} but no publishing/patent "
                f"trigger yet — get in early with {who} before the figure crunch hits.")
    if i.get("n_modality_triggers", 0) >= 2 and i.get("budget_raw", 0) >= 0.3:
        top = (i["modalities"][0]["field"].split(" (")[0]) if i.get("modalities") else "a complex modality"
        return ("Complex-modality Full-Serve play",
                f"Multiple triggers in {top} — a structural demand>supply gap where stock icons fail "
                "and this well-resourced account can fund bespoke figure work.")
    if L["patents"] and (L["corrections"] or L["in_press"]):
        return ("Multi-channel ABM play",
                "Visual friction across both publishing and patents — the strongest done-for-you case.")
    if L["patents"]:
        return ("Patent-figure Full-Serve",
                "They just filed corrected/replacement drawings — a statutory window to deliver formal figures.")
    if i["served_ratio"] >= 0.03 and i["biorender_mentions"] >= 5:
        return ("Upsell existing BioRender users to Full-Serve",
                "They already use BioRender self-serve — pitch done-for-you figures for high-stakes work.")
    if i["figure_share"] >= 0.5 and i["funded"]:
        return ("Full-Serve figure overhaul",
                "A funded group with figure-specific corrections — the clearest 'BioRender would have caught this' story.")
    if L["in_press"] >= 3:
        return ("In-press rapid-visual play",
                "Several papers just accepted — a live 7-14 day window for a graphical abstract / cover art.")
    if L.get("preprints", 0) >= 3:
        return ("Preprint early-visual play",
                "Several fresh bioRxiv/medRxiv preprints — the earliest demand: reach them before journal "
                "submission, when a figure / graphical abstract is still being built.")
    if L["retractions"]:
        return ("Reputation-repair angle",
                "A recent retraction — position Full-Serve as pre-submission insurance (handle with care).")
    if i["n_corrections"] >= 3:
        return ("Quality-assurance angle",
                "Repeated visual corrections — Full-Serve as pre-submission insurance.")
    return ("Nurture / low touch", "A real but lighter signal — a templated touch, not a full ABM push.")


def write_pitch(i):
    where = ", ".join([p for p in [i.get("city"), i.get("country")] if p])
    L = i["layers"]
    if i.get("rising_demand"):
        tops = ", ".join(m["field"].split(" (")[0] for m in (i.get("ct_modalities") or [])[:2]) or "complex modalities"
        kind = "a biotech/pharma company" if i.get("ct_industry") else "a research sponsor"
        bits = [f"{i['name']}{f' ({where})' if where else ''} is {kind} with a live pipeline in {tops}: "
                f"{i['n_ct_trials']} complex-modality clinical trial{'s' if i['n_ct_trials'] != 1 else ''} "
                f"on ClinicalTrials.gov ({i['ct_recent']} started in the last {C.MOMENTUM_RECENT_MONTHS} months)."]
        bits.append("They have no figure-correction or patent-drawing trigger yet — this is a forward-looking, "
                    "land-early play: bespoke figures for the papers, posters and filings these programs will generate.")
        return " ".join(bits)
    parts = []
    if L["corrections"]:
        fig = f" ({i['n_figure']} confirmed about a figure)" if i["n_figure"] else ""
        parts.append(f"{L['corrections']} figure correction{'s' if L['corrections'] != 1 else ''}{fig}")
    if L.get("preprints"):
        parts.append(f"{L['preprints']} fresh preprint{'s' if L['preprints'] != 1 else ''} (bioRxiv/medRxiv — a figure is coming within weeks)")
    if L["retractions"]:
        parts.append(f"{L['retractions']} retraction{'s' if L['retractions'] != 1 else ''}")
    if L["in_press"]:
        parts.append(f"{L['in_press']} just-accepted paper{'s' if L['in_press'] != 1 else ''} (a live visual-delivery window)")
    if L["patents"]:
        parts.append(f"{L['patents']} USPTO application{'s' if L['patents'] != 1 else ''} that filed corrected/replacement drawings")
    layers_hit = sum(1 for k in ("corrections", "preprints", "retractions", "in_press", "patents")
                     if L.get(k))
    bits = [f"{i['name']}{f' ({where})' if where else ''} lights up on "
            f"{layers_hit} of the radar's visual-bottleneck signal{'s' if layers_hit != 1 else ''}: "
            + "; ".join(parts) + "."]
    bits.append(f"Their freshest trigger was ~{human_ago(i['recency_days'])} ago"
                + (f" ({i['latest_venue']})." if i.get("latest_venue") else "."))
    if i["pub_volume"]:
        ann = round(i["pub_volume"] * 12.0 / C.WINDOW_MONTHS)
        bits.append(f"They publish ~{ann:,} indexed papers/yr — a lot of figures to get right.")
    if i.get("modalities"):
        top = ", ".join(m["field"].split(" (")[0] for m in i["modalities"][:2])
        bits.append(f"{i['n_modality_triggers']} of their triggers touch high-complexity modalities "
                    f"({top}) — exactly where off-the-shelf icons fail and bespoke Full-Serve figures are needed.")
    if i["nih_funding_usd"]:
        bits.append(f"Recent NIH funding ≈ ${i['nih_funding_usd']:,}, so there is budget to spend.")
    elif i.get("budget_raw", 0) >= 0.4 and i["segment"].startswith("Company"):
        bits.append("No public NIH $ (they're a company), but their patent + publication scale "
                    "flags real R&D budget — a high-value commercial target.")
    if i["biorender_mentions"]:
        bits.append(f"They already acknowledge BioRender in ~{i['biorender_mentions']:,} papers (upsell candidate).")
    else:
        bits.append("No BioRender acknowledgements found — likely net-new.")
    bits.append(f"Recommended play: {i['play']} — {i['play_why']}")
    return " ".join(bits)


# Real unique-author seat counts per org (ror_id -> {current_seats, addressable_seats,
# ...}), scraped from Europe PMC by fetch_author_seats.py. Populated in build().
AUTHOR_SEATS = {}

# Department texture + schematic-adjusted penetration + peer-proof papers per org
# (ror_id -> {all_works, br_works, schematic_works, subfields[], top_br_papers[]}),
# scraped from OpenAlex by fetch_org_texture.py. Populated in build().
ORG_TEXTURE = {}
DEPT_SEATS = {}

# Most-recent BioRender-crediting paper per org (ror_id -> [{date, title, venue,
# cites, id}, ...]), scraped by fetch_recent_wins.py. Drives the "recent win ->
# reach out now" timing badge. Populated in build().
RECENT_WINS = {}
WIN_RECENT_DAYS = 120   # a BioRender paper this fresh = an actionable success milestone

# SEC EDGAR filings beyond financials, scraped by fetch_sec_filings.py and indexed
# by normalized company name in build(): private raises (Form D), IPO registrations
# (S-1), M&A events (8-K). These are the private-market + event layer the public
# XBRL frames miss.
PRIVATE_RAISE = {}      # norm_name -> {name, amount_usd, date, industry, url}
IPO_FILINGS = {}        # norm_name -> {name, date, url}
MA_FILINGS = {}         # norm_name -> {name, date, url}
RAISE_RECENT_DAYS = 200  # a private raise / IPO / M&A this fresh = actionable budget event

# Europe PMC full-text penetration counts (recall booster over OpenAlex OA-only
# full text), scraped by fetch_epmc_penetration.py. ror_id -> {epmc_all, epmc_br,
# epmc_schematic}. Folded into texture penetration by taking the best recall.
EPMC_PEN = {}

# Per-org x department representative paper titles (fetch_dept_papers.py) and the
# per-field pool of top-cited BioRender "banger" papers (field_wins). Used to pick,
# for a given org's department, the peer win closest to what that group researches.
DEPT_PAPERS = {}
FIELD_WINS = {}
DEPT_WINS = {}
DEPT_LABS = {}
PHARMA_HEADCOUNT = {}
BR_PAGES = {}
PHARMA_RD = {}

_WIN_STOP = set((
    "the a an of and or to in for with on by from into within via using use study "
    "studies analysis role effect effects based novel new approach toward towards "
    "during between over under human cells cell disease diseases patients clinical "
    "research review its their our are is be as at it that this these those can may "
    "high low via del los una las por con para").split())


def _title_tokens(t):
    return [w for w in re.sub(r"[^a-z0-9 ]", " ", (t or "").lower()).split()
            if len(w) >= 4 and w not in _WIN_STOP]


def match_field_win(ror, field):
    """Pick the banger BioRender paper in `field` whose title best overlaps what
    THIS org's department actually publishes (its recent paper titles). Falls back
    to the field's most-cited banger when we have no dept papers for the org.
    Returns (win_dict_or_None, shared_terms, matched_bool)."""
    pool = (FIELD_WINS.get(field) or [])[:6]
    if not pool:
        return None, [], False
    dp = ((DEPT_PAPERS.get(ror) or {}).get("depts") or {}).get(field) or []
    if not dp:
        return dict(pool[0]), [], False                 # top-cited fallback
    from collections import Counter
    org_tok = Counter()
    for p in dp:
        for w in _title_tokens(p.get("t")):
            org_tok[w] += 1
    best, best_key, best_terms = pool[0], (-1.0, -1), []
    for w in pool:
        bt = set(_title_tokens(w.get("title")))
        shared = [t for t in bt if t in org_tok]
        overlap = sum(org_tok[t] for t in shared) / (len(bt) or 1)
        key = (overlap, w.get("cites", 0))              # overlap first, citations as tiebreak
        if key > best_key:
            best, best_key, best_terms = w, key, shared
    matched = best_key[0] > 0                            # real title overlap, not just the tiebreak
    return dict(best), best_terms[:4], matched


def is_for_profit_health(i):
    """True only for a Hospital/medical org whose name clearly names a for-profit
    health system (see config.FOR_PROFIT_HEALTH_SYSTEMS). Academic medical centres
    and non-profit systems stay on academic pricing."""
    if not str(i.get("segment", "")).startswith("Hospital"):
        return False
    nm = (i.get("name") or "").lower()
    return any(tok in nm for tok in C.FOR_PROFIT_HEALTH_SYSTEMS)


def in_house_illustration(i):
    """If this org matches the curated IN_HOUSE_ILLUSTRATION list (orgs with a public,
    verifiable illustration program or media core), return its entry; else None.
    Partial by design — absence means 'unverified', not 'none'."""
    nm = (i.get("name") or "").lower()
    for key, meta in C.IN_HOUSE_ILLUSTRATION.items():
        for alias in (meta.get("aliases") or [key]):
            if alias in nm:
                return meta
    return None


def _shortusd(n):
    n = n or 0
    if n >= 1e9:
        return "%.1fB" % (n / 1e9)
    if n >= 1e6:
        return "%.0fM" % (n / 1e6)
    if n >= 1e3:
        return "%.0fK" % (n / 1e3)
    return "%d" % round(n)


def texture_fields(i):
    """Department texture, schematic-adjusted penetration, peer-proof papers and a
    'wins' list, assembled from ORG_TEXTURE (OpenAlex) + public records already on
    the org (SEC capital / R&D, NIH / EU grants). Everything is empty-safe."""
    tx = ORG_TEXTURE.get(i.get("ror_id")) or {}
    out = {}
    allw, brw, schw = tx.get("all_works", 0), tx.get("br_works", 0), tx.get("schematic_works", 0)
    # Europe PMC recall boost: EPMC reads more full text than OpenAlex (which only
    # sees the open-access portion), so take the MORE COMPLETE count for the
    # BioRender and schematic numerators. Denominator (all_works) stays OpenAlex's
    # biomed count; clamp percentages at 100 since the two corpora differ slightly.
    ep = EPMC_PEN.get(i.get("ror_id")) or {}
    epbr, epsch = ep.get("epmc_br", 0), ep.get("epmc_schematic", 0)
    brw_c, schw_c = max(brw, epbr), max(schw, epsch)
    if allw:
        out["penetration"] = {
            "all_works": allw, "br_works": brw_c, "schematic_works": schw_c,
            # papers whose full text OpenAlex can search: the honest denominator for
            # "mentions a schematic" / "credits BioRender" (both found by text search)
            "fulltext_works": tx.get("fulltext_works") or 0,
            "true_pct": min(100.0, round(100.0 * brw_c / schw_c, 1)) if schw_c else None,
            "crude_pct": min(100.0, round(100.0 * brw_c / allw, 1)),
            "epmc_boost": bool(epbr > brw or epsch > schw),   # EPMC found more than OpenAlex
            "oa_br": brw, "epmc_br": epbr,
        }
    # department texture — beachhead (deepest) vs expansion (biggest, barely touched)
    subs = [dict(s) for s in (tx.get("subfields") or []) if s.get("all", 0) >= 15]
    for s in subs:
        s["pct"] = round(100.0 * s.get("br", 0) / s["all"], 1)
    if subs:
        beach = sorted([s for s in subs if s.get("br", 0) >= 1], key=lambda s: -s["pct"])[:3]
        bn = {s["name"] for s in beach}
        expand = sorted([s for s in subs if s["name"] not in bn], key=lambda s: -s["all"])[:3]
        _ds = (DEPT_SEATS.get(i.get("ror_id")) or {}).get("depts") or {}

        def keep(s):
            d = {"name": s["name"], "all": s["all"], "br": s["br"], "pct": s["pct"]}
            sd = _ds.get(s["name"])
            if sd and "reach_x" in sd:
                # EXACT, non-overlapping headcount: each researcher is assigned to the one
                # department they published most in (fetch_dept_seats.py), so departments
                # never share a person.
                rx = sd.get("reach_x", 0)
                d["seats"] = {"reach": rx, "have": min(sd.get("have_x", 0), rx),
                              "flip": max(rx - sd.get("have_x", 0), 0), "exact": True,
                              "preprints": sd.get("preprints", 0),
                              "reviews": sd.get("reviews", 0), "capped": bool(sd.get("capped"))}
            elif sd and (sd.get("reach") or 0) > 0:
                # older raw headcount (a person can sit in several departments; the UI
                # scales these to the department's paper share)
                d["seats"] = {"reach": sd.get("reach", 0), "have": min(sd.get("have", 0), sd.get("reach", 0)),
                              "flip": sd.get("flip", 0), "preprints": sd.get("preprints", 0),
                              "reviews": sd.get("reviews", 0), "capped": bool(sd.get("capped"))}
            win, terms, matched = match_field_win(i.get("ror_id"), s["name"])
            if win:
                d["win"] = {k: win.get(k) for k in ("title", "venue", "org", "cites", "year",
                                                    "id", "lead", "funders", "type") if win.get(k)}
                d["win"]["matched"] = matched
                if terms:
                    d["win"]["terms"] = terms
            return d
        own = DEPT_WINS.get(i.get("ror_id")) or {}
        labs = DEPT_LABS.get(i.get("ror_id")) or {}
        def keep_on(s):
            d = keep(s)
            ow = [w for w in (own.get(s["name"]) or []) if w.get("venue")][:2]
            if ow:
                d["own_wins"] = ow
            lb = labs.get(s["name"])
            if lb and (lb.get("papers") or 0) > 0:
                d["labs"] = lb
            return d
        out["dept_texture"] = {"beachhead": [keep_on(s) for s in beach],
                               "expansion": [keep(s) for s in expand]}
        # Every sizeable department, for the chart: [name, papers, papers crediting BioRender]
        out["dept_all"] = [[s["name"], s.get("all", 0), s.get("br", 0)]
                           for s in sorted(subs, key=lambda s: -s.get("all", 0))[:12]]
    papers = [p for p in (tx.get("top_br_papers") or []) if p.get("venue")]
    if papers:
        out["peer_papers"] = papers[:4]
    # WINS — real dated public outcomes at this BioRender-using org. Association, not
    # proven causation; the UI labels it that way.
    wins = []
    if i.get("sec_raised_usd"):
        wins.append({"kind": "capital", "label": "Raised ~$%s in capital (SEC)" % _shortusd(i["sec_raised_usd"])})
    if i.get("recently_raised"):
        wins.append({"kind": "capital", "label": "Raised capital recently"})
    if i.get("sec_rd_usd"):
        wins.append({"kind": "rd", "label": "~$%s annual R&D (SEC)" % _shortusd(i["sec_rd_usd"])})
    if i.get("private_raise_usd"):
        d = i.get("private_raise_date")
        wins.append({"kind": "capital", "label": "Raised ~$%s (private round, SEC Form D%s)"
                     % (_shortusd(i["private_raise_usd"]), " · " + d if d else "")})
    elif i.get("private_raise_date"):
        wins.append({"kind": "capital", "label": "Filed a private round (SEC Form D · %s)" % i["private_raise_date"]})
    if i.get("ipo_filing_date"):
        wins.append({"kind": "ipo", "label": "Filed to go public (SEC S-1 · %s)" % i["ipo_filing_date"]})
    if i.get("ma_event_date"):
        wins.append({"kind": "ma", "label": "M&A event (SEC 8-K · %s)" % i["ma_event_date"]})
    if i.get("nih_funding_usd"):
        wins.append({"kind": "grant", "label": "~$%s in NIH grants" % _shortusd(i["nih_funding_usd"])})
    if i.get("cordis_usd"):
        wins.append({"kind": "grant", "label": "~$%s in EU (CORDIS) grants" % _shortusd(i["cordis_usd"])})
    if papers:
        p = papers[0]
        cite = (" · %d citations" % p["cites"]) if p.get("cites") else ""
        wins.append({"kind": "paper", "label": "BioRender figure in %s%s" % (p["venue"], cite)})
    if wins:
        out["wins"] = wins
    ih = in_house_illustration(i)
    if ih:
        out["in_house"] = ih
    rw = recent_win_field(i)
    if rw:
        out["recent_win"] = rw
    return out


def recent_win_field(i):
    """A dated, actionable 'reach out now' signal. Prefers a just-published
    BioRender paper (success milestone -> case study / referral / expand); falls
    back to a recent capital raise (fresh budget -> expand seats). Empty-safe."""
    papers = RECENT_WINS.get(i.get("ror_id")) or []
    today = _dt.date.today()
    best = None
    for p in papers:
        d = p.get("date")
        if not d:
            continue
        try:
            days = (today - _dt.date.fromisoformat(d)).days
        except ValueError:
            continue
        days = max(days, 0)                     # early-access dates can be "future"
        if days <= WIN_RECENT_DAYS and p.get("venue"):
            best = {"kind": "paper", "days_ago": days, "date": d,
                    "venue": p["venue"], "title": p.get("title", ""),
                    "cites": p.get("cites", 0), "id": p.get("id", "")}
            break                               # papers are newest-first
    if best:
        return best
    # A fresh private-market budget event (Form D raise / IPO filing / M&A) is a
    # strong "reach out now" trigger for a private company with no recent paper.
    events = []
    for key, kind, lbl in (("private_raise_date", "private_raise", "Raised a private round"),
                           ("ipo_filing_date", "ipo", "Filed to go public (S-1)"),
                           ("ma_event_date", "ma", "M&A event (8-K)")):
        d = i.get(key)
        if not d:
            continue
        try:
            days = max((today - _dt.date.fromisoformat(d)).days, 0)
        except ValueError:
            continue
        if days <= RAISE_RECENT_DAYS:
            events.append((days, kind, d, lbl))
    if events:
        events.sort()
        days, kind, d, lbl = events[0]
        rec = {"kind": kind, "days_ago": days, "date": d, "label": lbl}
        if kind == "private_raise" and i.get("private_raise_usd"):
            rec["raised_usd"] = i["private_raise_usd"]
        return rec
    if i.get("recently_raised") or i.get("sec_raised_usd"):
        return {"kind": "capital",
                "raised_usd": i.get("sec_raised_usd") or 0}
    return None

def build_subfield_index():
    """GLOBAL, category-level peer proof (not per-org): for each research field,
    how big a share of all BioRender usage it is, which organisations lead in it
    (logos), and the most-cited BioRender-crediting papers in it (wins). Lets the
    UI tell one org's oncology group that peer oncology groups everywhere already
    rely on BioRender. Built from ORG_TEXTURE (field adoption) + field_wins cache
    (example papers). Empty-safe."""
    from collections import defaultdict
    br_by = defaultdict(int)
    logos = defaultdict(list)
    for rec in ORG_TEXTURE.values():
        nm = rec.get("name") or ""
        for s in (rec.get("subfields") or []):
            if s.get("br", 0) > 0:
                br_by[s["name"]] += s["br"]
                logos[s["name"]].append((nm, s["br"]))
    total_br = sum(br_by.values()) or 1
    wins = load("field_wins.json", required=False) or {}
    ranked = sorted(br_by.items(), key=lambda kv: -kv[1])
    idx = {}
    for rank, (field, br) in enumerate(ranked, 1):
        top = sorted(logos[field], key=lambda x: -x[1])[:8]
        idx[field] = {
            "br_total": br,
            "share_pct": round(100.0 * br / total_br, 1),
            "rank": rank,
            "n_fields": len(ranked),
            "n_orgs": len(logos[field]),
            "logos": [{"org": n, "br": c} for n, c in top],
            "wins": (wins.get(field) or [])[:4],
        }
    return idx


# tokens that mean a trial "contact" is an organisation or a placeholder, not a person
_NOT_A_PERSON = {"inc", "llc", "ltd", "corp", "co", "company", "pharmaceuticals",
                 "pharmaceutical", "pharma", "biosciences", "therapeutics", "sciences",
                 "research", "development", "gmbh", "ag", "sa", "university", "hospital",
                 "center", "centre", "clinical", "trials", "trial", "study", "contact",
                 "team", "group", "sponsor", "information", "coordinator", "office",
                 "department", "institute", "foundation", "network", "site", "recruitment",
                 "dr", "prof", "mr", "mrs", "ms", "md", "phd", "msc", "bsc", "rn", "mph",
                 "do", "pharmd", "facp", "faha", "the", "of", "and", "for"}


def _person_tokens(name):
    """Alpha name tokens with honorifics/degrees/org words stripped. A real
    person keeps >=2 tokens (a given + family name); an org or placeholder
    ('ABBVIE INC.', 'Study Contact') collapses to <2 and is dropped."""
    toks = [t for t in re.sub(r"[^a-z ]", " ", (name or "").lower()).split()
            if t and t not in _NOT_A_PERSON]
    return toks


def trial_unique_heads(i):
    """Distinct named people printed on an org's trials — the 1-3 officials +
    1-2 contacts ClinicalTrials.gov lists, deduped across all its trials. Those
    are the only heads we actually know at a pipeline-only account, so they are
    its seats (no multiplier)."""
    seen = set()
    for t in (i.get("ct_trials_list") or []):
        for c in (t.get("contacts") or []):
            toks = _person_tokens(c.get("name"))
            if len(toks) >= 2:
                seen.add(" ".join(toks))
    return len(seen)


def roi_sample(i):
    """SEAT-MODEL opportunity at BioRender's REAL list price — no invented
    premium, no volume discount. Seat counts are real unique researchers:
      - current seats  = distinct authors AT THE ORG on its BioRender-crediting
        papers (last 12 mo) — people who have demonstrably used BioRender.
      - addressable    = distinct authors AT THE ORG on ALL its papers (last
        12 mo); Europe PMC is a life-science corpus, so already BR's fields.
      - pipeline-only pharma (no papers) = the named heads on their trials.
      - expansion ARR  = (addressable - current) x list seat price.
    Both author counts come from fetch_author_seats.py (AUTHOR_SEATS); a
    papers x ratio estimate is only a fallback for orgs not yet scraped.
    figures_per_year is still returned for the map-wide demand-vs-supply thesis."""
    e = {k: v["value"] for k, v in C.ECONOMICS.items()}
    ann_papers = round((i["pub_volume"] or 0) * 12.0 / C.WINDOW_MONTHS)

    # ---- SEAT COUNTS — real unique heads first, estimate only as fallback ----
    a = AUTHOR_SEATS.get(i.get("ror_id"))
    if a:                                      # real unique-author headcount
        addressable_seats = a.get("addressable_seats", 0)
        current_seats = min(a.get("current_seats", 0), addressable_seats)
        seats_source = "authors"
    elif (i.get("pub_volume") or 0) == 0 and (i.get("n_ct_trials") or 0) > 0:
        addressable_seats = trial_unique_heads(i)   # named heads on their trials
        current_seats = 0                           # no papers => none on BioRender
        seats_source = "trials"
    else:                                      # estimate (org not yet scraped)
        spp = e["seats_per_paper"]
        addressable_seats = round((i["pub_volume"] or 0) * spp
                                  + i.get("n_ct_trials", 0) * e["seats_per_trial"])
        current_seats = min(round((i["biorender_mentions"] or 0) * spp), addressable_seats)
        seats_source = "estimate"
    # ---- PHARMA: published authors are only the research tip of the workforce.
    # Where the company's SEC annual report gives total employees, size on
    # employees x an editable figure-maker share; published researchers = floor.
    published_seats, hc = addressable_seats, PHARMA_HEADCOUNT.get(i.get("ror_id"))
    if hc and i["segment"].startswith("Company"):
        est = int(round(hc["employees"] * e["pharma_figure_maker_share"]))
        if est > addressable_seats and e["pharma_headcount_sizing_on"]:
            addressable_seats, seats_source = est, "headcount"
    headroom_seats = max(addressable_seats - current_seats, 0)

    # ---- SEAT PRICE = BioRender's published list price (no premium, no discount)
    # Industry rate for for-profit entities: companies, plus any clearly for-profit
    # health system (not academic medical centres). Everyone else = academic rate.
    industry_priced = i["segment"].startswith("Company") or is_for_profit_health(i)
    seat_mo = e["industry_seat_usd_mo"] if industry_priced else e["academic_seat_usd_mo"]
    # China: list price scaled by an editable realisation factor (seat counts unchanged)
    price_factor = e["china_price_factor"] if (i.get("country") == "China") else 1.0
    list_yr = seat_mo * 12
    # ACADEMIC orgs do not pay Individual list once they buy as a group. Use the
    # published Lab price for 5-19 open seats and the OBSERVED institutional price
    # for 20+ (public purchase records). Industry stays at list: no commercial
    # contract price is public, so no discount is assumed there.
    price_basis = "list"
    if not industry_priced:
        if headroom_seats >= e["academic_institution_min_seats"]:
            list_yr, price_basis = e["academic_institution_seat_usd_yr"], "institution"
        elif headroom_seats >= e["academic_lab_min_seats"]:
            list_yr, price_basis = e["academic_lab_seat_usd_yr"], "lab"
    seat_yr = list_yr * price_factor
    seat_tam_usd = round(addressable_seats * seat_yr)
    current_arr_usd = round(current_seats * seat_yr)
    expansion_arr_usd = round(headroom_seats * seat_yr)   # headline: seats we can win x list price
    deal_value = expansion_arr_usd
    deal_basis = "net-new" if current_seats <= 0 else "expand"

    # figures/yr — retained only for the map-wide demand-vs-supply gap thesis.
    ann_patent_fig = round(i["layers"]["patents"] * 12.0 / C.WINDOW_MONTHS) * e["figures_per_paper"]
    ann_inpress_fig = round(i["layers"]["in_press"] * 12.0 / C.WINDOW_MONTHS) * e["figures_per_paper"]
    figures_yr = ann_papers * e["figures_per_paper"] + ann_patent_fig + ann_inpress_fig

    return {"annual_papers": ann_papers, "figures_per_year": figures_yr,
            # seat model
            "addressable_seats": addressable_seats, "current_seats": current_seats,
            "headroom_seats": headroom_seats, "seats_source": seats_source,
            "published_seats": published_seats,
            "headcount": ({"employees": hc["employees"], "share": e["pharma_figure_maker_share"],
                           "form": hc.get("form"), "filed": hc.get("filed"), "url": hc.get("url"),
                           "quote": hc.get("quote"), "applied": seats_source == "headcount",
                           "est_seats": int(round(hc["employees"] * e["pharma_figure_maker_share"]))}
                          if hc and i["segment"].startswith("Company") else None),
            "price_factor": price_factor, "price_basis": price_basis,
            "list_arr_usd": round(headroom_seats * seat_mo * 12 * price_factor),
            "br_stated": BR_PAGES.get(i.get("ror_id")),
            "rd_headcount": PHARMA_RD.get(i.get("ror_id")),
            "seat_price_mo_usd": seat_mo, "seat_price_yr_usd": round(seat_yr),
            "seat_tam_usd": seat_tam_usd, "current_arr_usd": current_arr_usd,
            "expansion_arr_usd": expansion_arr_usd,
            "deal_basis": deal_basis,
            "deal_value_usd": deal_value, "assumptions": e}


# Share-of-output above which an org counts as an ESTABLISHED (not just light)
# BioRender user. 0.03 = BioRender acknowledged in ~3%+ of their recent papers.
# Matches the net-new/served threshold used in recommend_play. Editable.
BR_ESTABLISHED_RATIO = 0.03


def br_usage(pub, br, served_ratio):
    """Classify a lead by EXISTING BioRender footprint, measured from how often
    their recent papers acknowledge BioRender (Europe PMC). Turns every lead into
    an explicit sales motion — net-new vs upsell — instead of a guess. No black box:
    pub_volume and biorender_mentions are both real hit-counts; the cut is editable."""
    if not pub and not br:
        return {"tag": "unknown", "intensity": None,
                "label": "BioRender usage not yet measured for this org"}
    if br <= 0:
        return {"tag": "net-new", "intensity": None,
                "label": "No BioRender acknowledgements found in their recent papers — likely NET-NEW"}
    pct = round(served_ratio * 100, 1)
    if served_ratio >= BR_ESTABLISHED_RATIO:
        return {"tag": "upsell", "intensity": "established",
                "label": f"Established BioRender user — acknowledged in ~{br:,} papers ({pct}% of output). "
                         f"UPSELL: Full-Serve on their hardest, highest-stakes figures."}
    return {"tag": "upsell", "intensity": "light",
            "label": f"Light BioRender use — ~{br:,} papers ({pct}% of output). "
                     f"UPSELL: convert ad-hoc use into done-for-you Full-Serve work."}


_ROLE_LABEL = {"last": "Senior author (PI)", "first": "Lead author", "mid": "Co-author"}
_ROLERANK = {"last": 0, "first": 1, "mid": 2}


def record_contacts(ref, cbd, limit=2):
    """The best public contact(s) printed on ONE record (by DOI), ranked toward
    the figure-budget owner: corresponding author + senior/last author first.
    Lets each flagged record in the drawer carry its own 'who to contact', so the
    contact list lives where the demand signal is, not in a detached roll-up.
    Names/emails are public publication metadata (Europe PMC) — nothing invented."""
    if not ref or not cbd:
        return []
    out, seen = [], set()
    ranked = sorted(
        (cbd.get(ref.lower()) or []),
        key=lambda c: (0 if (c.get("corr") and c.get("email")) else 1,
                       0 if c.get("email") else 1,
                       0 if c.get("corr") else 1,
                       _ROLERANK.get(c.get("pos", "mid"), 2)))
    for c in ranked:
        name = (c.get("name") or "").strip()
        email = (c.get("email") or "") or None
        if not (name or email):
            continue
        k = (email or name).lower()
        if k in seen:
            continue
        seen.add(k)
        out.append({"name": name, "email": email,
                    "role_label": ("Corresponding author" if c.get("corr")
                                   else _ROLE_LABEL.get(c.get("pos", "mid"), "Co-author"))})
        if len(out) >= limit:
            break
    return out


def aggregate_contacts(trs, cbd):
    """Build a ranked, deduped contact list for one org from the corresponding
    authors / senior (PI) / lead authors printed in its own flagged papers
    (cache/contacts_by_doi.json, harvested from Europe PMC). Ranked toward the
    people who own the figure budget: corresponding author and senior/last
    author first. Every name + email is public publication metadata — nothing
    invented. Returns up to 12 people."""
    if not cbd:
        return []
    _rolerank = {"last": 0, "first": 1, "mid": 2}
    people = {}
    for t in trs:
        if t.get("ref_kind") != "doi" or not t.get("ref"):
            continue
        for c in (cbd.get(t["ref"].lower()) or []):
            name = (c.get("name") or "").strip()
            email = (c.get("email") or "") or None
            key = (email or name).lower().strip()
            if not key:
                continue
            p = people.get(key)
            if not p:
                p = {"name": name, "email": email, "corr": False,
                     "role": "mid", "n": 0, "last": "", "venue": None,
                     "src_type": None, "src_ref": None, "src_title": None}
                people[key] = p
            p["n"] += 1
            if email and not p["email"]:
                p["email"] = email
            if c.get("corr"):
                p["corr"] = True
            if _rolerank.get(c.get("pos", "mid"), 2) < _rolerank.get(p["role"], 2):
                p["role"] = c.get("pos", "mid")
            d = (t.get("date") or "")[:10]
            if d > p["last"]:
                # remember WHICH record (and its DOI) most recently named them,
                # so the drawer can say "flagged in: <preprint/correction> — <link>"
                p["last"], p["venue"] = d, t.get("venue")
                p["src_type"] = t.get("type")
                p["src_ref"] = t["ref"] if t.get("ref_kind") == "doi" else None
                p["src_title"] = t.get("title")
    ppl = list(people.values())
    ppl.sort(key=lambda p: p["last"], reverse=True)         # recency tie-breaker
    ppl.sort(key=lambda p: (                                # primary ranking
        0 if (p["corr"] and p["email"]) else 1,
        0 if p["email"] else 1,
        0 if p["corr"] else 1,
        _rolerank.get(p["role"], 2),
    ))
    for p in ppl:
        p["role_label"] = ("Corresponding author" if p["corr"] else
                           {"last": "Senior author (PI)", "first": "Lead author",
                            "mid": "Co-author"}[p["role"]])
    return ppl[:12]


# words that never, on their own, identify a company — guards against matching a
# map node on a single generic token.
_CO_STOP = {"the", "group", "holdings", "life", "sciences", "bio", "biosciences",
            "technology", "technologies", "research", "institute", "medicines",
            "health", "medical", "science", "international", "global", "and", "of"}


def _norm_company(s):
    """Normalise a company name / affiliation to a comparable brand string."""
    s = re.sub(r"\(.*?\)", " ", s or "")          # drop "(Country)" and parentheticals
    s = s.lower()
    s = re.sub(r"[.,]", " ", s)
    s = re.sub(r"\b(inc|llc|l l c|ltd|gmbh|corp|corporation|co|company|plc|ag|sa|"
               r"nv|kk|k k|pte|pty|srl|spa|bv|oyj|ab)\b", " ", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _brand_key(name):
    """A distinctive brand key for a company org, or None if too generic to match
    safely (single generic token, or under 4 chars)."""
    n = _norm_company(name)
    toks = [t for t in n.split() if t not in _CO_STOP]
    if not toks:
        return None
    # need either 2+ distinctive tokens, or one solid token of >=5 chars
    if len(toks) >= 2:
        return " ".join(toks[:3])
    return toks[0] if len(toks[0]) >= 5 else None


def aggregate_coaff(institutions, coaff, err_meta):
    """Attribute academic ERROR papers to the COMPANIES that co-authored them.
    Error records are normally credited only to the corresponding author's org
    (an academic PI), so a company that co-authored a corrected paper is otherwise
    invisible. Match is by distinctive brand name appearing in the author's own
    printed affiliation string — no name-guessing, no cross-institution identity.
    Each paper is attached to at most one map node per brand (prefer a country
    match) so a multinational isn't credited N times for one paper."""
    companies = [i for i in institutions if str(i.get("segment", "")).startswith("Company")]
    brands = {}
    for o in companies:
        k = _brand_key(o.get("name", ""))
        if k:
            brands.setdefault(k, []).append(o)
    if not brands:
        return 0
    attached = 0
    for doi, row in coaff.items():
        if row.get("corr_is_company") or not row.get("companies"):
            continue
        meta = err_meta.get(doi, {})
        for aff in row["companies"]:
            na = _norm_company(aff)
            aff_l = (aff or "").lower()
            for k, orgs in brands.items():
                if re.search(r"\b" + re.escape(k) + r"\b", na):
                    # pick one node: prefer the brand node whose country shows in the aff string
                    pick = None
                    for o in orgs:
                        ctry = (re.search(r"\(([^)]+)\)\s*$", o.get("name", "")) or [None, ""])[1].lower()
                        if ctry and ctry in aff_l:
                            pick = o
                            break
                    pick = pick or orgs[0]
                    lst = pick.setdefault("coauthored_errors", [])
                    if any(e["doi"] == doi for e in lst):
                        break
                    lst.append({
                        "doi": row_doi_orig(doi, err_meta),
                        "title": re.sub(r"^(Author |Publisher )?Correction:\s*", "", row.get("title") or "").strip()[:150],
                        "affiliation": aff[:120],
                        "figure": bool(meta.get("fig")),
                        "kind": meta.get("kind", "correction"),
                    })
                    attached += 1
                    break   # one brand per affiliation string
    n_orgs = 0
    for o in companies:
        ce = o.get("coauthored_errors")
        if ce:
            ce.sort(key=lambda e: (not e["figure"], e["title"]))
            o["coauthored_errors"] = ce[:6]
            o["n_coauthored_errors"] = len(ce)
            n_orgs += 1
    print(f"  provenance: {attached} company co-authorships of error papers across {n_orgs} companies")
    return n_orgs


def row_doi_orig(doi_lower, err_meta):
    m = err_meta.get(doi_lower) or {}
    return m.get("ref") or doi_lower


def main():
    geo = load("geocode.json")
    # Curated big-pharma parents: corporate sponsor names defeat the affiliation
    # matcher, so pin them to the right HQ record and roll country offices up.
    _parents = (load("pharma_parents.json", required=False) or {}).get("parents") or []
    _par_rx, _par_by_ror, _par_rors = [], {}, set()
    for p in _parents:
        if p.get("lat") is None:
            continue
        pinst = {"ror_id": p["ror_id"], "name": p["name"], "types": ["company"], "lat": p["lat"],
                 "lng": p["lng"], "country": p.get("country"), "country_code": p.get("country_code"),
                 "city": p.get("city"), "score": 1.0}
        _par_rx.append((re.compile(p["match"], re.I), pinst))
        _par_rors.add(p["ror_id"])
        for r in p["rors"]:
            _par_by_ror[r] = pinst
    # Trial sponsors are only trusted when fetch_sources matched them with its
    # strict name check ("match": "name"). Older cache entries came from a looser
    # matcher that put trials on the wrong account (Beijing Biotech's trials on
    # Song Biotechnologies), so those are left unattributed until re-fetched.
    _sponsor_ok = {k for k, v in geo.items() if v and v.get("ror_id") and v.get("match") == "name"}
    for k, v in list(geo.items()):
        if v and v.get("ror_id") in _par_by_ror:
            geo[k] = _par_by_ror[v["ror_id"]]
    enrich = load("enrich.json", required=False) or {}
    contacts_by_doi = load("contacts_by_doi.json", required=False) or {}
    if contacts_by_doi:
        _wc = sum(1 for v in contacts_by_doi.values() if v)
        print(f"  contact enrichment: {len(contacts_by_doi)} DOIs, {_wc} with a named contact")
    coaff_by_doi = load("coaff_by_doi.json", required=False) or {}
    if coaff_by_doi:
        _cc = sum(1 for v in coaff_by_doi.values() if v.get("companies"))
        print(f"  co-affiliation enrichment: {len(coaff_by_doi)} error DOIs, {_cc} with a company co-author")

    # gather all trigger layers — but only those enabled in config. in_press and
    # patent_drawings are KILLED (LAYERS_ENABLED False), so their cache files are
    # skipped entirely: no in-press / patent triggers enter the pipeline, and every
    # downstream count (modality breakdown, budget, deal-size figures) falls to 0.
    triggers = []
    for fname, layer_key in LAYER_FILES.items():
        if C.LAYERS_ENABLED.get(layer_key) is False:
            continue
        data = load(fname, required=False)
        if data:
            triggers.extend(data)
    if not triggers:
        raise SystemExit("No trigger data found — run fetch_sources.py first.")

    grouped = defaultdict(list)
    unattributed = 0
    for t in triggers:
        inst = geo.get(t.get("org_key")) if t.get("org_key") else None
        if not (inst and inst.get("ror_id") and inst.get("lat") is not None):
            unattributed += 1
            continue
        grouped[inst["ror_id"]].append((inst, t))

    # ---- demand side: ClinicalTrials.gov complex-modality pipeline -----------
    ct_trials = load("ct_trials.json", required=False) or []
    ct_by_ror = defaultdict(list)
    ct_meta = {}
    ct_unattributed = 0
    for r in ct_trials:
        key = r.get("org_key")
        inst = (next((pi for rx, pi in _par_rx if rx.search(key)), None)
                or (geo.get(key) if key in _sponsor_ok else None)) if key else None
        if not (inst and inst.get("ror_id") and inst.get("lat") is not None):
            ct_unattributed += 1
            continue
        ct_by_ror[inst["ror_id"]].append(r)
        ct_meta[inst["ror_id"]] = inst
    for _rx, pinst in _par_rx:                      # every curated parent is on the map, trials or not
        ct_by_ror.setdefault(pinst["ror_id"], [])
        ct_meta[pinst["ror_id"]] = pinst
    print(f"  clinical pipeline: {len(ct_trials)} trials -> {len(ct_by_ror)} orgs "
          f"({ct_unattributed} sponsors unmatched)")

    # ---- SEC EDGAR: public-company R&D spend + capital raised (by exact name) --
    sec_by_name = load("sec_by_name.json", required=False) or {}
    cordis_by_name = load("cordis_by_name.json", required=False) or {}

    # NEW private-market + event layer (Form D / S-1 / 8-K) and Europe PMC recall.
    sec_filings = load("sec_filings.json", required=False) or {}
    # Net-new company HQ geocodes (from each firm's SEC business address), keyed by
    # un-padded CIK — lets Form D raisers become their own dots on the map.
    netnew_geo = load("netnew_geo.json", required=False) or {}
    global PRIVATE_RAISE, IPO_FILINGS, MA_FILINGS, EPMC_PEN
    PRIVATE_RAISE, IPO_FILINGS, MA_FILINGS = {}, {}, {}
    for r in sec_filings.get("form_d", []):
        nn = C.normalize_company_name(r.get("name") or "")
        if not nn:
            continue
        prev = PRIVATE_RAISE.get(nn)
        if prev is None or (r.get("amount_usd") or 0) > (prev.get("amount_usd") or 0):
            PRIVATE_RAISE[nn] = r
    for r in sec_filings.get("s1", []):
        nn = C.normalize_company_name(r.get("name") or "")
        if nn and (nn not in IPO_FILINGS or (r.get("date") or "") > (IPO_FILINGS[nn].get("date") or "")):
            IPO_FILINGS[nn] = r
    for r in sec_filings.get("m8k", []):
        nn = C.normalize_company_name(r.get("name") or "")
        if nn and (nn not in MA_FILINGS or (r.get("date") or "") > (MA_FILINGS[nn].get("date") or "")):
            MA_FILINGS[nn] = r
    if sec_filings:
        print(f"  SEC filings: {len(PRIVATE_RAISE)} Form D issuers, "
              f"{len(IPO_FILINGS)} S-1, {len(MA_FILINGS)} 8-K (by name)")
    EPMC_PEN = load("epmc_penetration.json", required=False) or {}
    if EPMC_PEN:
        _nb = sum(1 for v in EPMC_PEN.values() if v.get("epmc_br"))
        print(f"  EPMC penetration: {len(EPMC_PEN)} orgs ({_nb} with >=1 BioRender full-text hit)")

    institutions = []
    for ror_id, items in grouped.items():
        meta = items[0][0]
        trs = [t for _, t in items]
        trs.sort(key=lambda t: (t.get("date") or ""), reverse=True)
        counts = {"corrections": 0, "figure": 0, "retractions": 0,
                  "preprints": 0, "in_press": 0, "patents": 0}
        for t in trs:
            if t["type"] == "correction":
                counts["corrections"] += 1
                if t.get("figure_measured"):
                    counts["figure"] += 1
            elif t["type"] == "retraction":
                counts["retractions"] += 1
            elif t["type"] == "preprint":
                counts["preprints"] += 1
            elif t["type"] == "in_press":
                counts["in_press"] += 1
            elif t["type"] == "patent_drawing":
                counts["patents"] += 1
        recency = min(days_since(t.get("date")) for t in trs)
        latest = trs[0]
        # recency-decayed per-layer signal strength (fresh triggers dominate)
        decayed = {"figure_corrections": 0.0, "retractions": 0.0, "preprints": 0.0,
                   "in_press": 0.0, "patent_drawings": 0.0,
                   "figure_retractions": 0.0, "modality_preprints": 0.0}
        modality_strength = 0.0          # recency-decayed weight of modality-touching triggers
        modality_counts = defaultdict(int)  # field -> how many triggers touched it
        n_visual_err_mod = 0             # OVERLAP: scored visual errors that ALSO hit a modality
        for t in trs:
            dw = decay_weight(days_since(t.get("date")))
            # Is this a SCORED visual error? corrections must be BioRender-addressable
            # (schematic/diagram/pathway — a figure we could have made), retractions must
            # be image-DUPLICATION. Anything else is context, not demand.
            scored_visual_error = False
            if t["type"] == "correction":
                if t.get("biorender_helpable"):
                    decayed["figure_corrections"] += dw
                    scored_visual_error = True
            elif t["type"] == "retraction":
                decayed["retractions"] += dw
                if t.get("figure_caused"):          # image-duplication reason only
                    decayed["figure_retractions"] += dw
                    scored_visual_error = True
            elif t["type"] == "preprint":
                decayed["preprints"] += dw
            elif t["type"] == "in_press":
                decayed["in_press"] += dw
            elif t["type"] == "patent_drawing":
                decayed["patent_drawings"] += dw
            # modality detection on this trigger's own title/venue text
            mhits = detect_modalities(t.get("title"), t.get("venue"))
            if mhits:
                t["_modalities"] = sorted(mhits)   # carried into the stored trigger for the drawer
                for f in mhits:
                    modality_counts[f] += 1
                if scored_visual_error:
                    n_visual_err_mod += 1          # OVERLAP: a scored visual error IN a complex modality
                # modality_fit = PUBLISHED / patented complex-modality work (lagging).
                # Preprints are the LEADING-edge view and feed their own signal, so a
                # modality-touching preprint goes to modality_preprints, NOT modality_fit
                # — the two never count the same paper twice.
                if t["type"] == "preprint":
                    decayed["modality_preprints"] += dw * C.MODALITY_HIT_WEIGHT
                else:
                    modality_strength += dw * C.MODALITY_HIT_WEIGHT
        modalities = [{"field": f, "count": n}
                      for f, n in sorted(modality_counts.items(), key=lambda kv: -kv[1])]
        # Representative contact: the public corresponding-author of the most
        # recent correction that printed an email. This is contact metadata the
        # authors published in the paper, not private data we dug up.
        org_contact = None
        corr_with_email = [t for t in trs
                           if t["type"] == "correction" and t.get("contact_email")]
        corr_with_email.sort(key=lambda t: (t.get("date") or ""), reverse=True)
        if corr_with_email:
            c0 = corr_with_email[0]
            org_contact = {
                "name": c0.get("contact_name"),
                "email": c0.get("contact_email"),
                "source_title": c0.get("title"),
                "source_ref": c0.get("ref"),
                "source_date": (c0.get("date") or "")[:10],
                "n_contacts": len({t.get("contact_email") for t in corr_with_email}),
            }
        momentum = compute_momentum(trs)
        ctm = ct_metrics(ct_by_ror.get(ror_id, []))
        momentum["clinical_pipeline"] = ctm["momentum"]
        enr = enrich.get(ror_id, {}) or {}
        pub = int(enr.get("pub_volume") or 0)
        br = int(enr.get("biorender_mentions") or 0)
        nih = int(enr.get("nih_funding_usd") or 0)
        n_corr = counts["corrections"]
        institutions.append({
            "ror_id": ror_id, "name": meta["name"], "city": meta.get("city"),
            "country": meta.get("country"), "country_code": meta.get("country_code"),
            "lat": meta.get("lat"), "lng": meta.get("lng"),
            "segment": segment_of(meta.get("types")),
            "layers": counts, "decayed": {k: round(v, 3) for k, v in decayed.items()},
            "total_triggers": len(trs),
            "n_corrections": n_corr, "n_figure": counts["figure"],
            "figure_share": round(counts["figure"] / n_corr, 3) if n_corr else 0.0,
            "recency_days": recency, "recency_human": human_ago(recency),
            "latest_trigger_type": latest.get("type"), "latest_venue": latest.get("venue"),
            "region": region_of(meta.get("country_code")), "fields": fields_of(trs),
            "pub_volume": pub, "biorender_mentions": br, "nih_funding_usd": nih,
            "funded": nih > 0, "served_ratio": round(br / max(pub, 1), 4),
            "br_usage": br_usage(pub, br, br / max(pub, 1)),
            "modality_strength": round(modality_strength, 3),
            "modalities": modalities,
            "modality_demand": modality_breakdown(trs, ctm["modalities"]),
            "n_modality_triggers": sum(1 for t in trs if t.get("_modalities")),
            "n_figure_retractions": sum(1 for t in trs if t["type"] == "retraction" and t.get("figure_caused")),
            # profile-only context (NOT scored, NOT mapped): public research $ tied to each image-dup retraction
            "retraction_cost_usd": sum(1 for t in trs if t["type"] == "retraction" and t.get("figure_caused"))
                                   * C.ECONOMICS["retraction_funded_cost_usd"]["value"],
            "n_modality_preprints": sum(1 for t in trs if t["type"] == "preprint" and t.get("_modalities")),
            "n_biorender_corrections": sum(1 for t in trs if t["type"] == "correction" and t.get("biorender_helpable")),
            "n_visual_errors_in_modality": n_visual_err_mod,   # OVERLAP (shown only when > 0)
            "ct_trials_list": [
                {"nct": r["nct"], "phase": r.get("phase"), "status": r.get("status"),
                 "condition": r.get("condition"), "date": (r.get("date") or "")[:10],
                 "readout": (r.get("readout") or "")[:10] or None,
                 "months_to_readout": months_until(r.get("readout")),
                 "moment": trial_moment(r.get("phase"), r.get("sponsor_class"), r.get("status")),
                 "modalities": r.get("modalities") or [],
                 "contacts": r.get("contacts") or [],
                 "link": f"https://clinicaltrials.gov/study/{r['nct']}"}
                for r in sorted(ct_by_ror.get(ror_id, []), key=lambda x: (x.get("date") or ""), reverse=True)[:8]
            ],
            "contact": org_contact,
            "contacts": aggregate_contacts(trs, contacts_by_doi),
            "momentum": momentum,
            "accelerating": momentum["_all"]["accelerating"],
            "n_ct_trials": ctm["n"], "ct_strength": ctm["strength"],
            "ct_recent": ctm["recent"], "ct_modalities": ctm["modalities"],
            "ct_industry": ctm["industry"], "ct_latest": ctm["latest_date"],
            "rising_demand": False,   # true only for CT-only orgs added below
            # Store the records that ACTUALLY flagged the account first — ones that
            # matched a complex modality, or that a figure caused / BioRender can fix —
            # then fill with the most recent of the rest. trs is already date-desc, and
            # Python's sort is stable, so this keeps recency order within each group and
            # guarantees the scored signals are in the capped list the drawer shows.
            "triggers": [
                {"type": t["type"], "title": t.get("title"), "venue": t.get("venue"),
                 "date": (t.get("date") or "")[:10], "ref": t.get("ref"),
                 "ref_kind": t.get("ref_kind"), "figure_measured": t.get("figure_measured"),
                 "biorender_helpable": t.get("biorender_helpable", False),
                 "figure_caused": t.get("figure_caused", False), "reasons": t.get("reasons") or [],
                 "modalities": t.get("_modalities") or [],
                 "contact_name": t.get("contact_name"), "contact_email": t.get("contact_email"),
                 "record_contacts": record_contacts(
                     t["ref"] if t.get("ref_kind") == "doi" else None, contacts_by_doi),
                 "extra": t.get("extra") or {}}
                for t in sorted(trs, key=lambda t: 0 if (t.get("_modalities") or t.get("figure_caused") or t.get("biorender_helpable")) else 1)[:18]
            ],
        })

    # ---- rising-demand entrants: sponsors with a live complex-modality pipeline
    #      but NO visual-bottleneck trigger yet. This is how growing companies
    #      (and labs) surface as forward-looking leads before they feel the pain.
    existing_rors = set(grouped.keys())
    rising_added = 0
    for ror_id, ct_list in ct_by_ror.items():
        if ror_id in existing_rors:
            continue
        ctm = ct_metrics(ct_list)
        if ctm["recent"] < C.CT_MIN_RECENT_TRIALS_TO_ADD and ror_id not in _par_rors:
            continue
        meta = ct_meta[ror_id]
        enr = enrich.get(ror_id, {}) or {}
        pub, br = int(enr.get("pub_volume") or 0), int(enr.get("biorender_mentions") or 0)
        nih = int(enr.get("nih_funding_usd") or 0)
        recency = max(0, min((days_since(r.get("date")) for r in ct_list), default=9999))
        momentum = {k: _accel(0, 0) for k in
                    ("figure_corrections", "retractions", "in_press", "patent_drawings", "_all")}
        momentum["clinical_pipeline"] = ctm["momentum"]
        institutions.append({
            "ror_id": ror_id, "name": meta["name"], "city": meta.get("city"),
            "country": meta.get("country"), "country_code": meta.get("country_code"),
            "lat": meta.get("lat"), "lng": meta.get("lng"),
            "segment": segment_of(meta.get("types")),
            "layers": {"corrections": 0, "figure": 0, "retractions": 0, "preprints": 0, "in_press": 0, "patents": 0},
            "decayed": {"figure_corrections": 0.0, "retractions": 0.0, "preprints": 0.0, "in_press": 0.0, "patent_drawings": 0.0,
                        "figure_retractions": 0.0, "modality_preprints": 0.0},
            "total_triggers": 0, "n_corrections": 0, "n_figure": 0, "figure_share": 0.0,
            "n_figure_retractions": 0, "n_modality_preprints": 0, "n_biorender_corrections": 0,
            "n_visual_errors_in_modality": 0, "retraction_cost_usd": 0,
            "ct_trials_list": [
                {"nct": r["nct"], "phase": r.get("phase"), "status": r.get("status"),
                 "condition": r.get("condition"), "date": (r.get("date") or "")[:10],
                 "readout": (r.get("readout") or "")[:10] or None,
                 "months_to_readout": months_until(r.get("readout")),
                 "moment": trial_moment(r.get("phase"), r.get("sponsor_class"), r.get("status")),
                 "modalities": r.get("modalities") or [],
                 "contacts": r.get("contacts") or [],
                 "link": f"https://clinicaltrials.gov/study/{r['nct']}"}
                for r in sorted(ct_list, key=lambda x: (x.get("date") or ""), reverse=True)[:8]
            ],
            "recency_days": recency, "recency_human": human_ago(recency),
            "latest_trigger_type": "ct_trial", "latest_venue": None,
            "region": region_of(meta.get("country_code")), "fields": [],
            "pub_volume": pub, "biorender_mentions": br, "nih_funding_usd": nih,
            "funded": nih > 0, "served_ratio": round(br / max(pub, 1), 4),
            "br_usage": br_usage(pub, br, br / max(pub, 1)),
            "modality_strength": ctm["strength"], "modalities": ctm["modalities"],
            "modality_demand": modality_breakdown([], ctm["modalities"]),
            "n_modality_triggers": ctm["n"], "contact": None, "contacts": [],
            "momentum": momentum, "accelerating": ctm["momentum"]["accelerating"],
            "n_ct_trials": ctm["n"], "ct_strength": ctm["strength"],
            "ct_recent": ctm["recent"], "ct_modalities": ctm["modalities"],
            "ct_industry": ctm["industry"], "ct_latest": ctm["latest_date"],
            "rising_demand": True, "triggers": [],
        })
        rising_added += 1
    print(f"  rising-demand (CT-only) orgs added: {rising_added}")

    if not institutions:
        raise SystemExit("No institutions produced — check caches.")

    # attach SEC EDGAR R&D $ + capital raised to company orgs (exact name match)
    sec_matched = 0
    sec_filing_matched = 0
    for i in institutions:
        i["sec_rd_usd"] = None
        i["sec_raised_usd"] = None
        i["sec_ticker"] = None
        i["recently_raised"] = False
        i["private_raise_usd"] = None
        i["private_raise_date"] = None
        i["private_raise_industry"] = None
        i["ipo_filing_date"] = None
        i["ma_event_date"] = None
        if not i["segment"].startswith("Company"):
            continue
        nn = C.normalize_company_name(i["name"])
        rec = sec_by_name.get(nn)
        if rec:
            i["sec_rd_usd"] = rec.get("rd_usd")
            i["sec_raised_usd"] = rec.get("raised_usd")
            i["sec_ticker"] = rec.get("ticker")
            i["sec_rd_period"] = rec.get("rd_period")
            i["sec_raised_period"] = rec.get("raised_period")
            i["recently_raised"] = bool((rec.get("raised_usd") or 0) >= C.SEC_RAISE_FLAG_USD)
            sec_matched += 1
        # private-market + event filings (Form D / S-1 / 8-K), by normalized name
        pr = PRIVATE_RAISE.get(nn)
        if pr:
            i["private_raise_usd"] = pr.get("amount_usd")
            i["private_raise_date"] = pr.get("date")
            i["private_raise_industry"] = pr.get("industry")
            sec_filing_matched += 1
        ipo = IPO_FILINGS.get(nn)
        if ipo:
            i["ipo_filing_date"] = ipo.get("date")
        ma = MA_FILINGS.get(nn)
        if ma:
            i["ma_event_date"] = ma.get("date")
    print(f"  SEC EDGAR: matched {sec_matched} company orgs to a public filer")
    print(f"  SEC filings: matched {sec_filing_matched} orgs to a Form D private raise")

    # attach CORDIS EU funding (Horizon Europe/ERC) — the non-US counterpart to NIH.
    # Exact normalised-name match, and we require the country to agree when both are
    # known, so a generic name can't pull an unrelated EU org's money onto a US lead.
    cordis_matched = 0
    for i in institutions:
        i["cordis_eur"] = None
        i["cordis_usd"] = None
        i["cordis_projects"] = 0
        rec = cordis_by_name.get(C.normalize_company_name(i["name"]))
        if not rec or (rec.get("eur") or 0) <= 0:
            continue
        cc = (i.get("country_code") or "").upper()
        rc = (rec.get("country") or "").upper()
        if cc and rc and cc != rc:
            continue  # name collides but different country — skip
        i["cordis_eur"] = rec["eur"]
        i["cordis_usd"] = round(rec["eur"] * C.CORDIS_EUR_USD)
        i["cordis_projects"] = rec.get("n_projects", 0)
        cordis_matched += 1
    print(f"  CORDIS: matched {cordis_matched} orgs to EU (Horizon/ERC) funding")

    # budget raw + basis (blends NIH $ with company-visible scale proxies)
    for i in institutions:
        i["budget_raw"], i["budget_basis"] = budget_raw(i)

    # PROVENANCE: credit companies that co-authored academic error papers.
    if coaff_by_doi:
        err_meta = {}
        for _fn, _kind in (("corrections.json", "correction"), ("retractions.json", "retraction")):
            for _r in (load(_fn, required=False) or []):
                if _r.get("ref_kind") == "doi" and _r.get("ref"):
                    err_meta[_r["ref"].lower()] = {"ref": _r["ref"], "kind": _kind,
                                                   "fig": bool(_r.get("figure_measured"))}
        aggregate_coaff(institutions, coaff_by_doi, err_meta)

    # ---- transparent signals -> percentile ranks -------------------------
    raw = {
        # layer signals use the RECENCY-DECAYED strength, not a flat count
        "figure_corrections": [i["decayed"]["figure_corrections"] for i in institutions],
        # retractions now score only FIGURE-CAUSED ones (Retraction Watch image
        # reasons) — a far higher-precision "their visuals failed" signal than
        # counting every retraction.
        "retractions": [i["decayed"]["figure_retractions"] for i in institutions],
        # preprints now score only COMPLEX-MODALITY ones — the earliest demand in
        # exactly the drawn-from-scratch science Full-Serve sells, not routine work.
        "preprints": [i["decayed"]["modality_preprints"] for i in institutions],
        "trigger_recency": [decay_weight(i["recency_days"]) for i in institutions],
        # NEW: triggers that touch high-complexity modalities (structural gap)
        "modality_fit": [i["modality_strength"] for i in institutions],
        # NEW: budget / ability to pay — NIH $ + company R&D-size proxy
        "budget": [i["budget_raw"] for i in institutions],
        # NEW: ClinicalTrials.gov complex-modality pipeline (demand momentum)
        "clinical_demand": [i["ct_strength"] for i in institutions],
        "funding": [i["nih_funding_usd"] for i in institutions],
        "publication_volume": [i["pub_volume"] for i in institutions],
        "not_served": [1.0 - i["served_ratio"] for i in institutions],
    }
    # Deal size ($/yr) is shown on every account (drawer, map-dot size, and the score
    # popup as a "not scored" line) but is NOT a demand factor — the score ranks DEMAND
    # only. Compute the ROI here for display; it is intentionally never added to `raw`,
    # so it cannot enter the percentile blend, the score, or its breakdown.
    global AUTHOR_SEATS, ORG_TEXTURE, RECENT_WINS, FIELD_WINS, DEPT_PAPERS, DEPT_SEATS, DEPT_WINS, DEPT_LABS, PHARMA_HEADCOUNT, BR_PAGES, PHARMA_RD
    DEPT_SEATS = load("dept_seats.json", required=False) or {}
    if DEPT_SEATS:
        _nds = sum(1 for v in DEPT_SEATS.values() if v.get("done"))
        print(f"  dept seats: {_nds} orgs with real per-department headcounts + dept preprints/reviews")
    FIELD_WINS = load("field_wins.json", required=False) or {}
    DEPT_PAPERS = load("dept_papers.json", required=False) or {}
    DEPT_WINS = load("dept_wins.json", required=False) or {}
    DEPT_LABS = load("dept_labs.json", required=False) or {}
    PHARMA_HEADCOUNT = load("pharma_headcount.json", required=False) or {}
    BR_PAGES = load("br_company_pages.json", required=False) or {}
    try:
        import pharma_rd as _prd
        _pp = (load("pharma_parents.json", required=False) or {}).get("parents") or []
        PHARMA_RD = {q["ror_id"]: _prd.RD[q["name"]] for q in _pp if q["name"] in _prd.RD}
    except Exception:                                   # noqa: BLE001
        PHARMA_RD = {}
    if FIELD_WINS and DEPT_PAPERS:
        _ndp = sum(1 for v in DEPT_PAPERS.values() if (v.get("depts")))
        print(f"  field wins: {len(FIELD_WINS)} fields; dept papers: {_ndp} orgs for semantic case-study matching")
    AUTHOR_SEATS = load("author_seats.json", required=False) or {}
    if AUTHOR_SEATS:
        _ns = sum(1 for v in AUTHOR_SEATS.values() if v.get("done"))
        print(f"  author-seat headcounts: {_ns} orgs with real unique-author counts")
    RECENT_WINS = load("recent_wins.json", required=False) or {}
    if RECENT_WINS:
        print(f"  recent wins: {len(RECENT_WINS)} orgs with most-recent BioRender-paper dates")
    ORG_TEXTURE = load("org_texture.json", required=False) or {}
    if ORG_TEXTURE:
        _nt = sum(1 for v in ORG_TEXTURE.values() if v.get("done"))
        print(f"  org texture: {_nt} orgs with department + schematic-penetration + peer-proof data")
    for i in institutions:
        # Pinned pharma parents have no Europe PMC enrichment row; take their paper
        # counts from the OpenAlex texture scrape (12-month counts) instead.
        _tx = ORG_TEXTURE.get(i.get("ror_id")) or {}
        if i.get("ror_id") in _par_rors:
            i["all_fields"] = True          # pinned pharma: authors counted across every field
        if i.get("ror_id") in _par_rors and not (i.get("pub_volume") or 0) and _tx.get("all_works"):
            i["pub_volume"] = int(round(_tx["all_works"] * C.WINDOW_MONTHS / 12.0))
            i["biorender_mentions"] = int(_tx.get("br_works") or 0)
        i["roi"] = roi_sample(i)
        i["opportunity_size_usd"] = i["roi"]["deal_value_usd"]
        i["texture"] = texture_fields(i)

    pr = {k: percentile_ranks(v) for k, v in raw.items()}
    for idx, i in enumerate(institutions):
        i["signals"] = {k: round(pr[k][idx], 1) for k in C.WEIGHTS}
        i["opportunity"] = round(sum(C.WEIGHTS[k] * i["signals"][k] for k in C.WEIGHTS), 1)

    fit = percentile_ranks([i["opportunity"] for i in institutions])
    for idx, i in enumerate(institutions):
        i["fit"] = fit[idx]
        i["tier"] = next(t["name"] for t in C.TIERS if i["fit"] >= t["min"])
        i["play"], i["play_why"] = recommend_play(i)
        i["pitch"] = write_pitch(i)

    institutions.sort(key=lambda i: i["fit"], reverse=True)
    for rank, i in enumerate(institutions, 1):
        i["rank"] = rank

    # ---- pharma growth layers: sites, full trial pipeline, patent inventors ---
    try:
        _growth = json.load(open(os.path.join(C.CACHE_DIR, "pharma_growth.json")))
    except Exception:  # noqa: BLE001
        _growth = {}
    _ng = 0
    for i in institutions:
        g = _growth.get(i["ror_id"])
        if not g:
            continue
        keep = {k: g[k] for k in ("sites", "pipeline", "inventors")
                if isinstance(g.get(k), dict) and not g[k].get("error")}
        if keep:
            i["growth"] = keep
            _ng += 1
    print(f"  pharma growth layers attached to {_ng} companies")

    # ---- named people per department (full lists go to web/data/people/) ---
    import people as _people
    PEOPLE_FINDINGS = _people.attach(institutions)
    if PEOPLE_FINDINGS:
        print("  people: %(accounts)d accounts, %(named)d named, %(emails)d with a public email" % PEOPLE_FINDINGS)

    # ---- outputs ----------------------------------------------------------
    os.makedirs(C.DATA_DIR, exist_ok=True)
    with open(os.path.join(C.DATA_DIR, "institutions.json"), "w", encoding="utf-8") as f:
        json.dump(institutions, f, ensure_ascii=False)

    # ---- demand vs supply gap (the structural thesis, as a real number) ---
    # DEMAND: the annual publication-grade figure load across every org on this map.
    # SUPPLY: what the trained medical-illustrator workforce can physically produce.
    # The delta is the figures/yr that specialists simply cannot absorb — the gap
    # that forces self-serve tools and done-for-you scale. "Growing" because demand
    # accelerates (momentum) while the graduate pipeline is flat.
    demand_figs = sum(i["roi"]["figures_per_year"] for i in institutions)
    sup = {k: v["value"] for k, v in C.SUPPLY.items()}
    supply_figs = sup["active_medical_illustrators"] * sup["figures_per_illustrator_per_year"]
    n_accel = sum(1 for i in institutions if i.get("accelerating"))
    # per-MODALITY demand gap: these are the bespoke-figure fields where stock icons
    # fail, all drawing on the SAME flat specialist pool — so the biggest-demand
    # modalities are the widest gaps. Quantitative, not a score.
    fpp = C.ECONOMICS["figures_per_paper"]["value"]

    def _mod0(field):
        return {"field": field, "orgs": 0, "triggers": 0, "trials": 0,
                "figure_corrections": 0, "corrections": 0, "retractions": 0,
                "patents": 0, "preprints": 0, "orgs_with_error": 0, "orgs_investing": 0}
    by_mod = {}
    for i in institutions:
        for m in (i.get("modalities") or []):
            d = by_mod.setdefault(m["field"], _mod0(m["field"]))
            d["orgs"] += 1
            d["triggers"] += m.get("count", 0)
        for cm in (i.get("ct_modalities") or []):
            d = by_mod.setdefault(cm["field"], _mod0(cm["field"]))
            d["trials"] += cm.get("count", 0)
        # map-wide ERROR + INVESTMENT load per modality (powers the "get ahead of
        # it" field-risk pitch: errors concentrate in a field, so an org investing
        # there is exposed even if it hasn't slipped yet).
        for md in (i.get("modality_demand") or []):
            d = by_mod.setdefault(md["field"], _mod0(md["field"]))
            fc = md.get("figure_corrections", 0); co = md.get("corrections", 0)
            rt = md.get("retractions", 0); pt = md.get("patents", 0); pp = md.get("preprints", 0)
            d["figure_corrections"] += fc
            d["corrections"] += co
            d["retractions"] += rt
            d["patents"] += pt
            d["preprints"] += pp
            if co or rt:
                d["orgs_with_error"] += 1
            if md.get("trials", 0) or pt:
                d["orgs_investing"] += 1
    for d in by_mod.values():
        d["demand_figures_per_year"] = round(d["triggers"] * fpp)
    by_modality = sorted(by_mod.values(), key=lambda d: d["demand_figures_per_year"], reverse=True)
    supply_demand = {
        "demand_figures_per_year": round(demand_figs),
        "supply_figures_per_year": round(supply_figs),
        "illustrator_capacity_per_year": round(supply_figs),
        "delta_figures_per_year": round(demand_figs - supply_figs),
        "demand_supply_ratio": round(demand_figs / supply_figs, 1) if supply_figs else None,
        "illustrator_years_of_work_on_map": round(demand_figs / (sup["figures_per_illustrator_per_year"] or 1)),
        "active_illustrators": sup["active_medical_illustrators"],
        "graduates_per_year": sup["medical_illustrators_graduating_per_year"],
        "accelerating_orgs": n_accel,
        "accelerating_share": round(n_accel / len(institutions), 3) if institutions else 0.0,
        "by_modality": by_modality,
        "note": ("Demand is the annual figure load of the orgs on THIS map only (a subset — orgs with a "
                 "visible trigger); the true national gap is larger. Supply assumes every active illustrator "
                 "works full-time on figures, which overstates real capacity. Both numbers are editable in "
                 "config.SUPPLY / config.ECONOMICS."),
    }

    tier_counts = {t["name"]: sum(1 for i in institutions if i["tier"] == t["name"]) for t in C.TIERS}
    layer_totals = {k: sum(i["layers"][k] for i in institutions)
                    for k in ("corrections", "figure", "retractions", "in_press", "patents")}
    countries = sorted({i["country"] for i in institutions if i.get("country")})

    # ---- per-segment behaviour profile (drawer "this class vs. everyone" strip) ----
    # Every metric is a plain aggregate over the orgs in that segment, plus the same
    # over ALL orgs ("_all") so the frontend can show each as a lift vs. the base.
    def _seg_profile(pool):
        n = len(pool)
        if not n:
            return {"n": 0}
        def _rate(pred):   return round(100.0 * sum(1 for i in pool if pred(i)) / n, 1)
        def _mean(f):      return round(sum(f(i) for i in pool) / n, 2)
        deals = sorted(i["opportunity_size_usd"] for i in pool)
        return {
            "n": n,
            "hot_rate": _rate(lambda i: i["tier"] == "Hot"),
            "median_deal_usd": deals[n // 2],
            "mean_nih_usd": round(sum((i.get("nih_funding_usd") or 0) for i in pool) / n),
            "pct_funded": _rate(lambda i: i.get("funded")),
            "pct_accelerating": _rate(lambda i: i.get("accelerating")),
            "pct_modality": _rate(lambda i: (i.get("n_modality_triggers") or 0) > 0),
            "mean_preprints": _mean(lambda i: (i["layers"].get("preprints") or 0)),
        }
    segment_stats = {"_all": _seg_profile(institutions)}
    for seg in C.SEGMENTS:
        segment_stats[seg] = _seg_profile([i for i in institutions if i["segment"] == seg])

    # ---- PRIVATE BIOTECH RADAR: net-new discovery from SEC Form D -----------
    # Private companies that just raised (Form D) but are NOT already on the map
    # (no papers, no trials) — exactly the Colossal-type accounts the paper-based
    # pipeline is blind to. We drop obvious investment vehicles (funds/LPs), keep
    # operating companies, dedupe by name keeping the largest raise, rank by $.
    on_map = {C.normalize_company_name(i["name"]) for i in institutions}
    _VEHICLE = (" lp", " l.p", " capital", " credit", " fund", " partners",
                " ventures", " holdings", " management", " trust", " advisors",
                " acquisition corp", " spv", " master fund", " co-invest")
    def _is_vehicle(name):
        n = " " + (name or "").lower()
        return any(t in n for t in _VEHICLE)
    _radar = {}
    for r in sec_filings.get("form_d", []):
        nm = r.get("name") or ""
        nn = C.normalize_company_name(nm)
        if not nn or nn in on_map or _is_vehicle(nm):
            continue
        prev = _radar.get(nn)
        if prev is None or (r.get("amount_usd") or 0) > (prev.get("amount_usd") or 0):
            _radar[nn] = {"name": nm, "amount_usd": r.get("amount_usd"),
                          "date": r.get("date"), "industry": r.get("industry"),
                          "url": r.get("url"), "cik": r.get("cik")}
    private_radar = sorted(_radar.values(),
                           key=lambda r: (r.get("amount_usd") or 0), reverse=True)

    # Geocoded net-new dots: radar firms whose SEC HQ address we resolved. These
    # join the map as their own markers — sized by raise (they have no papers, so
    # no author-seat count), coloured by how recent the raise is. Deliberately kept
    # OUT of the seat-expansion ARR total (seats TBD until they publish/hire).
    _today = _dt.date.today()
    # Net-new firms have no author headcount, so estimate figure-making seats from
    # capital raised (a ROUGH, editable proxy — see config). All net-new companies
    # are industry-priced ($95/mo). Kept in a SEPARATE total, never merged into the
    # author-headcount seat-expansion ARR.
    cap_per_seat = C.ECONOMICS["netnew_capital_per_seat_usd"]["value"]
    industry_seat_yr = round(C.ECONOMICS["industry_seat_usd_mo"]["value"] * 12)
    net_new_dots = []
    net_new_est_arr = 0
    for r in private_radar:
        g = netnew_geo.get(str(r.get("cik") or "").lstrip("0"))
        if not (g and g.get("lat") is not None):
            continue
        d = r.get("date") or ""
        days = None
        try:
            days = (_today - _dt.date.fromisoformat(d[:10])).days
        except Exception:
            pass
        amt = r.get("amount_usd") or 0
        est_seats = round(amt / cap_per_seat) if amt else 0
        est_arr = est_seats * industry_seat_yr
        net_new_est_arr += est_arr
        net_new_dots.append({
            "name": r["name"], "lat": g["lat"], "lng": g["lng"],
            "city": (g.get("city") or "").title() or None, "state": g.get("state"),
            "located": g.get("located"), "amount_usd": amt or None,
            "date": d or None, "days_ago": days, "url": r.get("url"),
            "industry": r.get("industry"),
            "est_seats": est_seats, "est_arr_usd": est_arr,
            "seat_price_yr_usd": industry_seat_yr,
        })
    print(f"  net-new map dots: {len(net_new_dots)} Form D biotechs geocoded from SEC HQ "
          f"(of {len(private_radar)} net-new); est. {_shortusd(net_new_est_arr)} net-new ARR "
          f"(~$600K/seat proxy, separate from headcount total)")
    # fresh IPO / M&A issuers not on the map (context counts only)
    ipo_net_new = sum(1 for nn in IPO_FILINGS if nn not in on_map)
    ma_net_new = sum(1 for nn in MA_FILINGS if nn not in on_map)
    print(f"  private radar: {len(private_radar)} net-new Form D biotechs "
          f"(+{ipo_net_new} S-1, +{ma_net_new} 8-K not on map)")

    summary = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "window": {"start": C.WINDOW_START, "end": C.WINDOW_END, "months": C.WINDOW_MONTHS},
        "totals": {
            "institutions": len(institutions), "trigger_events": len(triggers),
            "attributed": len(triggers) - unattributed, "unattributed": unattributed,
            "countries": len(countries), "layer_totals": layer_totals,
            "opportunity_size_usd": sum(i["opportunity_size_usd"] for i in institutions),
        },
        "tiers": [{"name": t["name"], "min_fit": t["min"], "blurb": t["blurb"],
                   "count": tier_counts[t["name"]],
                   "opportunity_size_usd": sum(i["opportunity_size_usd"] for i in institutions
                                               if i["tier"] == t["name"])} for t in C.TIERS],
        "segment_stats": segment_stats,
        "private_radar": private_radar[:150],
        "private_radar_total": len(private_radar),
        "net_new_dots": net_new_dots,
        "net_new_est_arr_usd": net_new_est_arr,
        "net_new_capital_per_seat_usd": cap_per_seat,
        "private_radar_ipo_net_new": ipo_net_new,
        "private_radar_ma_net_new": ma_net_new,
        "subfield_index": build_subfield_index(),
        "people_findings": PEOPLE_FINDINGS,
        "weights": C.WEIGHTS, "segments": C.SEGMENTS, "economics": C.ECONOMICS,
        "supply": C.SUPPLY, "supply_demand": supply_demand,
        "grant_intel": load("grant_intel.json", required=False) or {},
        "proof_points": C.PROOF_POINTS, "regions": list(C.REGIONS.keys()),
        "sources": C.SOURCES,
        "signal_labels": {
            # the FOUR scored demand signals
            "figure_corrections": "BioRender-addressable figure corrections (schematic/diagram/pathway)",
            "preprints": "Complex-modality preprints (bioRxiv/medRxiv) — earliest demand",
            "clinical_demand": "Complex-modality clinical pipeline (CT.gov) — forward demand",
            "retractions": "Image-duplication retractions (Retraction Watch) — highest precision",
            # qualifiers (shown on the account, NOT in the score)
            "deal_size": "Seat-expansion ARR (seats we can expand to × BioRender list seat price)",
            "modality_fit": "Complex-modality fit — a QUALIFIER/filter, not scored",
            "budget": "Budget / ability to pay (NIH $ + EU Horizon/ERC $ + company scale)",
            "funding": "NIH funding $ (ability to pay)",
            "publication_volume": "Publication volume (deal size)",
            "not_served": "Little/no existing BioRender use (net-new upside)",
            "trigger_recency": "How fresh their freshest trigger is",
        },
        "layer_labels": {
            "figure_corrections": "Figure corrections", "retractions": "Retractions",
            "preprints": "Preprints",
        },
        "methodology": (
            "The demand score blends FOUR signals only — BioRender-addressable figure corrections, "
            "complex-modality preprints, complex-modality clinical trials, and image-duplication "
            "retractions. Each is converted to a percentile rank across all institutions, blended "
            "with the weights above into a 0-100 score, and tiered Hot/Warm/Cold. Signals are "
            f"RECENCY-DECAYED (a trigger {C.HALF_LIFE_DAYS} days old counts half as much as a fresh "
            "one), so the whole universe is surfaced but the freshest pain ranks highest. Everything "
            "else — complex-modality fit, ability-to-pay, headroom, publication volume, deal size — is "
            "a QUALIFIER shown on the account, not part of the score. Every figure traces to a public "
            "record (Europe PMC corrections, Retraction Watch reasons, bioRxiv/medRxiv preprints, "
            "ClinicalTrials.gov), a geolocation (ROR), funding (NIH RePORTER / EU CORDIS), or an "
            "editable assumption (economics). A figure correction counts only when it is both about a "
            "figure AND that figure is the kind BioRender makes (schematic/diagram/pathway/graphical "
            "abstract); a blot or micrograph problem is excluded. Triggers without a usable affiliation "
            "are counted but not attributed."
        ),
        "honest_limits": [
            "A correction/retraction is NOT fraud — language stays at 'recently corrected a figure'. "
            "Image-duplication retractions especially are framed as a data point, never a sales opener.",
            f"{unattributed} of {len(triggers)} triggers lacked a usable affiliation and are unattributed.",
            "The scored figure-correction signal is the BioRender-ADDRESSABLE subset (schematic / mechanism / "
            "pathway / graphical abstract / illustration). Figure corrections about western blots, micrographs "
            "or photos are excluded from the score because BioRender draws explanatory art, it can't fix an "
            "imaging/blot problem. BioRender-relevance is inferred from the notice's indexed text, not certified.",
            "Retractions score ONLY the reason 'Duplication of/in Image' (a reused figure panel). Broader image "
            "reasons (manipulation, falsification) are shown as context but not scored.",
            "Complex-modality fit is a QUALIFIER/filter, not a scored signal. Measured overlap: only a small share "
            "of figure errors fall in a complex modality, so the 'visual error IN a complex modality' flag is shown "
            "only on the few accounts where it is non-zero — a premium Full-Serve fit, not a common case.",
            "Scope is complex drug/biologic science (ADCs, CAR-T, bispecifics, CRISPR, PROTACs/radiopharma) "
            "— the modalities where stock icons fail and bespoke figures are needed. Medical devices, "
            "diagnostics and surgical fields are NOT a tracked modality here, so a device-heavy org is scored "
            "only on its publishing/trial footprint in these modalities, not on device work.",
            "Contacts are the corresponding, senior (last = PI) and lead (first) authors printed in an "
            "account's own correction / retraction / in-press records (Europe PMC). Role is inferred from "
            "authorship position (a standard convention), not a verified job title; emails are the public "
            "addresses the authors themselves printed — no private data. Preprint-only accounts show fewer "
            "machine-readable names, so the drawer points to the source papers to pull the rest from.",
            "Preprints (bioRxiv/medRxiv) are attributed by matching the corresponding-author institution "
            "the API prints to an org already on the map (exact/normalised name), so preprints from orgs "
            "not otherwise mapped, under acronyms, or in non-English names are missed — an undercount, not "
            "a mis-attribution. A preprint is an early demand signal (a figure is coming), not a visual error.",
            f"'Accelerating' compares the last {C.MOMENTUM_RECENT_MONTHS} months' per-month trigger "
            f"rate with the prior period's; it flags a speed-up (>= {C.MOMENTUM_ACCEL_RATIO}x) or a "
            "brand-new signal, and is a display flag — it does not change the score.",
            "Clinical-pipeline demand credits trials to their LEAD SPONSOR only (not collaborators); a "
            "future/planned start date is treated as current demand, not weighted above a trial already running.",
            f"'Rising-demand' orgs have a live complex-modality pipeline ({C.CT_MIN_RECENT_TRIALS_TO_ADD}+ recent "
            "trials) but no publishing/patent trigger yet — a forward-looking lead, not a measured visual bottleneck.",
            "SEC R&D $ / capital-raised cover US-listed public companies only, matched by exact name; private "
            "and foreign companies show none, and name collisions (e.g. a lab geocoded to a same-named company) "
            "are possible — treat the ticker as the check.",
            "NIH funding covers US institutions only. Non-US orgs get an EU-funding signal instead, from "
            "CORDIS (Horizon Europe/ERC EC contribution, dataset dated 2026-11), matched by exact normalised "
            "name — so EU orgs under native-language legal names can be missed (an undercount, never an overcount).",
            "CORDIS euros are converted to USD at a fixed, editable rate (config.CORDIS_EUR_USD), not live FX; "
            "and CORDIS covers EU-programme funding only, not national funders (e.g. DFG, UKRI, CIHR) — those remain future layers.",
            "BioRender-usage tags (net-new vs upsell) are measured from BioRender acknowledgements in an org's "
            "recent papers; an org not yet enriched shows 'usage not measured' rather than a guess.",
            "Company 'co-authored error paper' provenance matches a distinctive company brand name printed in an "
            "author's OWN affiliation string on an academic error paper — it is co-authorship on the same record, "
            "NOT alumni tracking or any cross-institution person identity (which we do not attempt, to avoid "
            "name-collision fabrication). Attribution is brand-level: a multinational's corrected paper is shown "
            "against that brand even if the specific country office differs, so the printed affiliation is always "
            "displayed for the rep to verify. Generic single-word names are skipped to avoid false matches. It "
            "only credits companies ALREADY on the map (those with a trigger of their own), so an error paper "
            "co-authored by an unmapped company — e.g. a small biotech, or a pharma with no own-trigger — is "
            "missed; an undercount, never an over-credit.",
            "The demand>supply figure gap counts only orgs on this map (those with a visible trigger), and assumes "
            "every active medical illustrator works full-time on figures — so it UNDERstates demand and OVERstates supply; the real gap is larger.",
            "Publication volume & BioRender usage are enriched for the top ~1,000 institutions by trigger activity.",
        ],
    }
    with open(os.path.join(C.DATA_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    with open(os.path.join(C.DATA_DIR, "leads.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "institution", "city", "country", "region", "segment", "fields", "fit", "tier",
                    "opportunity_size_usd", "total_triggers", "corrections", "biorender_corrections",
                    "retractions", "image_dup_retractions", "preprints", "modality_preprints",
                    "visual_errors_in_modality", "recency_days", "pub_volume",
                    "biorender_mentions", "br_usage", "top_upsell_modality", "nih_funding_usd", "n_ct_trials", "accelerating",
                    "sec_ticker", "sec_rd_usd", "sec_raised_usd", "recently_raised",
                    "private_raise_usd", "private_raise_date", "ipo_filing_date", "ma_event_date",
                    "cordis_eu_funding_usd", "cordis_projects", "play",
                    "contact_name", "contact_email", "contact_source_doi", "ror_id"])
        for i in institutions:
            L = i["layers"]
            ct = i.get("contact") or {}
            w.writerow([i["rank"], i["name"], i.get("city", ""), i.get("country", ""),
                        i.get("region", ""), i["segment"],
                        "; ".join(f["field"] for f in (i.get("fields") or [])),
                        i["fit"], i["tier"], i["opportunity_size_usd"],
                        i["total_triggers"], L["corrections"], i.get("n_biorender_corrections", 0), L["retractions"],
                        i.get("n_figure_retractions", 0), L.get("preprints", 0), i.get("n_modality_preprints", 0),
                        i.get("n_visual_errors_in_modality", 0), i["recency_days"], i["pub_volume"],
                        i["biorender_mentions"], (i.get("br_usage") or {}).get("tag", ""),
                        (lambda md: f'{md[0]["field"].split(" (")[0]} (fig_corr:{md[0]["figure_corrections"]}, trials:{md[0]["trials"]})' if md else "")(i.get("modality_demand") or []),
                        i["nih_funding_usd"], i.get("n_ct_trials", 0),
                        "yes" if i.get("accelerating") else "no",
                        i.get("sec_ticker") or "", i.get("sec_rd_usd") or "",
                        i.get("sec_raised_usd") or "", "yes" if i.get("recently_raised") else "no",
                        i.get("private_raise_usd") or "", i.get("private_raise_date") or "",
                        i.get("ipo_filing_date") or "", i.get("ma_event_date") or "",
                        i.get("cordis_usd") or "", i.get("cordis_projects") or 0,
                        i["play"], ct.get("name", ""), ct.get("email", ""), ct.get("source_ref", ""),
                        i["ror_id"]])

    print(f"Built {len(institutions)} institutions ({tier_counts}) across {len(countries)} countries.")
    print(f"  layer totals: {layer_totals}")
    print(f"  wrote institutions.json, summary.json, leads.csv")
    print(f"  top lead: {institutions[0]['name']} (fit {institutions[0]['fit']}, {institutions[0]['tier']})")


if __name__ == "__main__":
    main()
