"""
config.py — THE SINGLE CONTROL PANEL for the BioRender Demand Mapper pipeline
("Visual Bottleneck Radar").

Everything the tool "believes" lives here so you change a number in ONE place
and re-run. Nothing downstream invents numbers: it either comes from a real,
dated public dataset (see SOURCES) or from an editable assumption written down
here in the open (ECONOMICS / WEIGHTS / thresholds). That is the "no black box"
rule, inherited from the Toronto "Open Practice" tool this is modelled on.

Run order:  fetch_sources.py  ->  build.py  ->  build_web.py

THE RADAR LAYERS (each a public "visual bottleneck" trigger):
  1. figure_corrections  Europe PMC    a published figure/visual correction
  2. retractions         Crossref      a retraction (Retraction Watch via Crossref)
  3. in_press            Crossref      a just-accepted paper (7-14 day visual window)
  4. patent_drawings     USPTO ODP     corrected/replacement drawings at the USPTO
                                       (a 37 CFR 1.84-style drawing objection)
plus enrichment: NIH funding $ (ability to pay), publication volume (deal size),
existing BioRender usage (net-new vs. upsell).
"""

from __future__ import annotations
import datetime as _dt
import os
import re as _re

# --------------------------------------------------------------------------
# Company-name normalisation — shared by the SEC-EDGAR matcher (fetch) and the
# org matcher (build), so a company string lines up with its SEC filer name.
# Strips a trailing "(Country)" disambiguation, punctuation, and common legal
# suffixes, then collapses whitespace. Precision-first: we only attach SEC data
# on an EXACT normalised match, so a loose match never invents a budget number.
# --------------------------------------------------------------------------
# Only true legal-entity suffixes — NOT industry words like "pharmaceuticals" or
# "therapeutics", which distinguish otherwise-identical company names.
_LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited",
    "llc", "lp", "plc", "gmbh", "ag", "sa", "nv", "ab", "oyj", "as", "spa", "bv", "the",
}


def normalize_company_name(name):
    if not name:
        return ""
    s = name.lower()
    s = _re.sub(r"\([^)]*\)", " ", s)          # drop "(united states)" etc.
    s = _re.sub(r"[^a-z0-9 ]", " ", s)          # drop punctuation
    toks = [t for t in s.split() if t and t not in _LEGAL_SUFFIXES]
    return " ".join(toks)


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(PIPELINE_DIR)
CACHE_DIR = os.path.join(PIPELINE_DIR, "cache")
WEB_DIR = os.path.join(REPO_DIR, "web")
DATA_DIR = os.path.join(WEB_DIR, "data")

# --------------------------------------------------------------------------
# Time window — how far back a trigger counts as "recent / warm"
# --------------------------------------------------------------------------
# Pull a broad history so the full universe of candidate organisations surfaces,
# but rank with a RECENCY DECAY (below) so the freshest pain floats to the top —
# those buyers have the highest intent and willingness to pay.
WINDOW_MONTHS = 36
TODAY = _dt.date.today()
WINDOW_START = (TODAY - _dt.timedelta(days=int(WINDOW_MONTHS * 30.4))).isoformat()
WINDOW_END = TODAY.isoformat()

# Recency half-life: a trigger this many days old counts half as much as a brand
# new one in the layer signals (exponential decay). ~9 months = strong recency
# bias while still crediting older history.
HALF_LIFE_DAYS = 270

# Which layers to fetch/score. Turn one off here to skip it entirely.
LAYERS_ENABLED = {
    "figure_corrections": True,
    "retractions": True,
    "in_press": True,
    "patent_drawings": True,
    "preprints": True,         # bioRxiv/medRxiv just-posted papers (earliest demand)
    "clinical_demand": True,   # ClinicalTrials.gov modality pipeline (demand side)
}

# --------------------------------------------------------------------------
# PREPRINTS (bioRxiv / medRxiv) — the earliest public demand signal. A just-
# posted preprint is a paper that will need publication figures / a graphical
# abstract within weeks, before any journal, correction or patent exists. The
# bioRxiv API prints a corresponding-author institution on every record, which
# we attribute (by exact / normalised name) to orgs already on the map.
# --------------------------------------------------------------------------
PREPRINT_API = "https://api.biorxiv.org/details"
PREPRINT_SERVERS = ["biorxiv", "medrxiv"]
PREPRINT_WINDOW_DAYS = 120       # how far back a preprint still counts as "fresh demand"
PREPRINT_MAX_PAGES = 900         # per server safety cap (30 records/page)
PREPRINT_END = TODAY.isoformat()
PREPRINT_START = (TODAY - _dt.timedelta(days=PREPRINT_WINDOW_DAYS)).isoformat()

# --------------------------------------------------------------------------
# SOURCES — every real dataset, labelled + dated. These show in the UI's
# "where did this number come from?" panel.
# --------------------------------------------------------------------------
SOURCES = [
    {"key": "europepmc_corrections",
     "label": "Published corrections & errata (figure/visual triggers)",
     "org": "Europe PMC (EMBL-EBI)", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://europepmc.org/RestfulWebService",
     "note": "REST search for correction/erratum notices, with the figure-term "
             "subset flagged. The primary TRIGGER layer."},
    {"key": "crossref_retractions",
     "label": "Figure-caused retractions (Retraction Watch reasons)",
     "org": "Retraction Watch Database (open via Crossref Labs)", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://api.labs.crossref.org/data/retractionwatch",
     "note": "Retractions joined by DOI to the Retraction Watch reason taxonomy; "
             "the score counts only those with an IMAGE/figure reason (image "
             "duplication, manipulation, error/falsification of images, …) — a "
             "high-precision 'their visuals failed' signal, not every retraction."},
    {"key": "biorxiv_preprints",
     "label": "Preprints (bioRxiv / medRxiv) — earliest visual-demand signal",
     "org": "bioRxiv / medRxiv (Cold Spring Harbor Laboratory)",
     "vintage": f"last {PREPRINT_WINDOW_DAYS} days",
     "url": "https://api.biorxiv.org/",
     "note": "Just-posted preprints, attributed to the corresponding-author "
             "institution the API prints on every record. The score counts only "
             "COMPLEX-MODALITY preprints (title matches the modality vocabulary) — "
             "the earliest demand in exactly the drawn-from-scratch science "
             "Full-Serve sells, before any journal or correction."},
    {"key": "crossref_inpress",
     "label": "Just-accepted / in-press papers (visual-delivery window)",
     "org": "Crossref", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://api.crossref.org",
     "note": "Works filtered by from-accepted-date — labs with a 7-14 day window "
             "to deliver a high-impact figure or graphical abstract."},
    {"key": "uspto_drawings",
     "label": "USPTO drawing objections (37 CFR 1.84)",
     "org": "USPTO Open Data Portal", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://data.uspto.gov/",
     "note": "Biotech applications (TC 1600) whose file wrapper shows corrected / "
             "replacement drawings — a statutory window to deliver formal figures. "
             "Requires a free USPTO ODP API key."},
    {"key": "nih_reporter",
     "label": "Grant funding ($, ability to pay)",
     "org": "NIH RePORTER", "vintage": "recent fiscal years",
     "url": "https://api.reporter.nih.gov/",
     "note": "Summed recent NIH award dollars for the institution — the "
             "'can they afford Full-Serve?' signal."},
    {"key": "europepmc_pubvolume",
     "label": "Publication volume per institution (deal size)",
     "org": "Europe PMC (EMBL-EBI)", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://europepmc.org/RestfulWebService",
     "note": "hitCount of AFF:\"<institution>\" in the window — how many figures "
             "they produce."},
    {"key": "europepmc_biorender",
     "label": "Existing BioRender usage (net-new vs. upsell)",
     "org": "Europe PMC (EMBL-EBI)", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://europepmc.org/RestfulWebService",
     "note": "hitCount of 'BioRender' AND AFF:\"<institution>\"."},
    {"key": "modality_complexity",
     "label": "High-complexity modality fit (demand > supply gap)",
     "org": "BioRender / BCG complex-medicines analysis", "vintage": "2026",
     "url": "https://www.biorender.com/",
     "note": "A trigger whose title mentions a high-complexity modality (bispecifics, "
             "ADCs, CRISPR/base editors, CAR-T, PROTACs/radiopharmaceuticals) is boosted — "
             "off-the-shelf icons fail there, so Full-Serve bespoke figure work is most needed."},
    {"key": "budget_model",
     "label": "Budget / ability to pay (incl. companies)",
     "org": "Derived: NIH RePORTER $ + publication & patent scale", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://api.reporter.nih.gov/",
     "note": "Blends NIH grant $ (where visible) with publication volume and patent "
             "activity so well-funded biotech/pharma companies (no NIH $) still score as "
             "high-value targets. Every cap and weight is editable in config.BUDGET_MODEL."},
    {"key": "clinical_demand",
     "label": "Complex-modality clinical pipeline (demand momentum)",
     "org": "ClinicalTrials.gov (v2 API)", "vintage": f"{WINDOW_START} to {WINDOW_END} (by trial start date)",
     "url": "https://clinicaltrials.gov/",
     "note": "Trials in the high-complexity modalities (bispecifics, ADCs, CRISPR/base editing, "
             "CAR-T/TCR-T, radioligand/PROTAC) credited to their lead sponsor. An org launching "
             "these trials NOW is a rising-demand account — recent starts are recency-weighted, and "
             "a sponsor with enough recent trials but no publishing/patent trigger still enters the "
             "map as a forward-looking lead (how growing companies surface). Also feeds budget."},
    {"key": "sec_edgar",
     "label": "Public-company R&D spend & capital raised (budget + urgency)",
     "org": "SEC EDGAR (XBRL frames API)", "vintage": "latest reported fiscal years",
     "url": "https://www.sec.gov/edgar",
     "note": "For public biotech/pharma companies on the map, their SEC-reported annual R&D "
             "spend (DIRECT budget evidence — real 10-K dollars, not a proxy) and recent equity "
             "raised (a company that just raised is about to spend, and has budget now). Matched "
             "to a company by EXACT normalised name, so a match is high-confidence. Feeds the "
             "budget score and a 'recently raised' flag."},
    {"key": "cordis_eu_funding",
     "label": "EU research funding — Horizon Europe / ERC (non-US ability to pay)",
     "org": "European Commission / CORDIS", "vintage": "Horizon Europe 2021-2027 (dataset dated 2026-11)",
     "url": "https://cordis.europa.eu/about/services",
     "note": "NIH only covers US grantees, so European orgs would otherwise score zero on funding. "
             "CORDIS publishes an OPEN, dated bulk dataset of EC contributions per participating "
             "organisation (Horizon Europe, ERC, Marie Curie, EIC). Summed per org and matched by "
             "EXACT normalised name — DIRECT funding evidence, the non-US counterpart to NIH. EUR is "
             "converted to USD at an editable fixed rate (config.CORDIS_EUR_USD), not live FX."},
    {"key": "corresponding_author",
     "label": "Corresponding-author contact (public paper metadata)",
     "org": "Europe PMC author records", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://europepmc.org/RestfulWebService",
     "note": "Name + email of the corresponding author, read straight from the "
             "correction's own Europe PMC record. These are the contact details the "
             "authors themselves printed in the paper so readers can reach them — public "
             "publication metadata, not private data. Shown so a rep can reach the actual "
             "person behind the trigger, with the source DOI alongside it."},
    {"key": "ror",
     "label": "Institution identity & geolocation",
     "org": "Research Organization Registry (ROR)", "vintage": "ROR v2 API (live)",
     "url": "https://ror.org",
     "note": "Turns a messy affiliation / applicant string into a canonical "
             "institution with a country, city and lat/long for the map."},
]

# --------------------------------------------------------------------------
# Figure / visual vocabulary — how we decide a correction "was about a picture"
# --------------------------------------------------------------------------
FIGURE_TERMS = [
    "figure", "schematic", "diagram", "graphical abstract", "illustration",
    "mechanism diagram", "pathway", "scheme", "panel", "image", "cover art",
]

# --------------------------------------------------------------------------
# HIGH-COMPLEXITY MODALITY VOCABULARY — the structural "demand > supply" gap.
# --------------------------------------------------------------------------
# From the BioRender "Demand vs. Supply Gap in Complex Medicines" analysis
# (BCG: new modalities = 57% of the $347B pipeline, but only ~80-95 accredited
# medical illustrators graduate/yr). When a trigger (a correction, retraction,
# in-press paper or patent) is ABOUT one of these modalities, off-the-shelf
# icons fail and bespoke figure work (Full-Serve) is most needed — so it should
# LIFT the score. We detect the modality by scanning the trigger's own title/
# venue text for these phrases (case-insensitive). Every match is stored as
# evidence so the score stays explainable ("3 triggers touch CAR-T / bispecific").
MODALITY_TERMS = {
    "Multispecific antibodies": [
        "bispecific", "trispecific", "multispecific", "bi-specific", "tri-specific",
        "dvd-ig", "crossmab", "bite", "t-cell engager", "t cell engager",
        "dual-affinity", "dual affinity", "tandem scfv", "duobody",
    ],
    "Antibody-drug conjugates (ADCs)": [
        "antibody-drug conjugate", "antibody drug conjugate", "adc ", " adcs",
        "cleavable linker", "payload-linker", "linker-payload", "drug conjugate",
        "bystander effect", "cytotoxic payload",
    ],
    "In-vivo gene editing / CRISPR / base editors": [
        "crispr", "base editor", "base editing", "prime editor", "prime editing",
        "cas9", "cas12", "cas13", "guide rna", "grna", "gene editing",
        "lipid nanoparticle", "lnp", "aav vector", "viral vector delivery",
    ],
    "Cell therapies (CAR-T / TCR-T / in-vivo CAR)": [
        "car-t", "car t", "cart cell", "car-t cell", "tcr-t", "tcr t",
        "chimeric antigen receptor", "in vivo car", "cell therapy",
        "allogeneic", "autologous", "tumor microenvironment", "tumour microenvironment",
    ],
    "Radiopharmaceuticals & protein degraders (PROTACs)": [
        "protac", "protein degrader", "targeted protein degradation", "molecular glue",
        "e3 ligase", "radiopharmaceutical", "radioligand", "radioconjugate",
        "theranostic", "radionuclide", "isotope", "chelator",
    ],
}
# How much a trigger that touches a complex modality is boosted vs. a plain one
# when aggregating the recency-decayed modality signal. Editable.
MODALITY_HIT_WEIGHT = 1.0

# --------------------------------------------------------------------------
# MODALITY DEMAND MOMENTUM — ClinicalTrials.gov pipeline growth per org.
# --------------------------------------------------------------------------
# For each modality we pull its trials (by lead sponsor + start date) and credit
# the sponsor. Recent starts count more (same recency decay), so an org LAUNCHING
# these trials now scores higher than one that ran them years ago — "rising demand".
# One search term list per modality field (merged, de-duplicated by trial id).
CT_MODALITY_QUERIES = {
    "Multispecific antibodies": ["bispecific antibody", "trispecific antibody", "T-cell engager"],
    "Antibody-drug conjugates (ADCs)": ["antibody-drug conjugate"],
    "In-vivo gene editing / CRISPR / base editors": ["CRISPR", "base editing", "prime editing"],
    "Cell therapies (CAR-T / TCR-T / in-vivo CAR)": ["chimeric antigen receptor", "TCR-T"],
    "Radiopharmaceuticals & protein degraders (PROTACs)": ["radioligand therapy", "PROTAC",
                                                           "targeted protein degradation"],
}
# --------------------------------------------------------------------------
# GRANT INTELLIGENCE (cross-customer value-add) — the specific, named NIH grant
# programs peers in the SAME complex modality are winning. The research funding
# space is fragmented, so showing a prospect "here is the exact kind of award
# labs like yours are landing in CAR-T, and who landed it" is differentiated
# intelligence a rep can trade on. We query NIH RePORTER once PER MODALITY (not
# per org) for the biggest recent title-matched awards — a handful of calls.
GRANT_INTEL_ENABLED = True
GRANT_INTEL_PER_MODALITY = 8      # top awards kept per modality (deduped by org)
GRANT_INTEL_QUERY_LIMIT = 40      # awards pulled per modality before dedup/trim

# "Recent" slice for the growth comparison (last N months vs. the rest of the window).
MOMENTUM_RECENT_MONTHS = 12
# An org is flagged "accelerating" on a signal when its recent monthly rate is at
# least this multiple of its prior-period rate (and it clears the floor below).
# 1.5 = "50% faster than before". A signal that is brand-new in the recent window
# (nothing prior) also counts as accelerating.
MOMENTUM_ACCEL_RATIO = 1.5
# Ignore tiny samples: need at least this many triggers in the recent window
# before "accelerating" means anything (two corrections is noise, not a trend).
MOMENTUM_MIN_RECENT = 2
# A sponsor whose trials geocode to a real institution but that has NO visual-
# bottleneck trigger can still ENTER the map as a "rising demand" lead if it has at
# least this many recent modality trials — this is how growing BUSINESSES surface.
CT_MIN_RECENT_TRIALS_TO_ADD = 2

# --------------------------------------------------------------------------
# USPTO — biotech art units (TC 1600) and the drawing-objection event codes we
# detected in the real file-wrapper data.
# --------------------------------------------------------------------------
# TC 1600 = Biotechnology & Organic Chemistry. These art units cover drugs,
# molecular biology, immunology/antibodies, and microbiology/fermentation —
# the biotech/pharma applicants most likely to need publication-grade figures.
USPTO_ART_UNITS = [
    "1611", "1612", "1613", "1614", "1615", "1616", "1617", "1618", "1619",
    "1631", "1632", "1633", "1634", "1635", "1636", "1637", "1638",
    "1641", "1642", "1643", "1644", "1645", "1646", "1647", "1648", "1649",
    "1651", "1652", "1653", "1654", "1655", "1656", "1657", "1658",
]
# Event codes/phrases that mean the applicant had to fix their DRAWINGS.
USPTO_DRAWING_EVENT_CODES = {"CORRDRW", "RPLDRWG", "DRAWING", "DRWG", "N271"}
USPTO_DRAWING_PHRASES = ["drawing", "corrected application papers", "informal"]
# Broader prosecution-friction (office actions) — a weaker, supporting signal.
USPTO_OA_CODES = {"CTNF", "MCTNF", "CTFR", "MCTFR"}

# --------------------------------------------------------------------------
# Institution "segment" — plain-language buckets from ROR org types.
# --------------------------------------------------------------------------
ORG_TYPE_SEGMENT = {
    "education": "University", "healthcare": "Hospital / medical",
    "facility": "Research institute", "nonprofit": "Research institute",
    "government": "Government lab", "company": "Company (biotech / pharma)",
}
SEGMENTS = ["University", "Hospital / medical", "Research institute",
            "Government lab", "Company (biotech / pharma)", "Other"]

# --------------------------------------------------------------------------
# SCORING WEIGHTS — how much each transparent signal counts toward the final
# "visual bottleneck" opportunity score. Must sum to 1.0.
# --------------------------------------------------------------------------
WEIGHTS = {
    # The score ranks DEMAND only — how much a lab needs bespoke figures right now.
    # Deal size ($/yr) is deliberately NOT here: it is a dollar-size fact shown on each
    # account (drawer + map-dot size + the score popup, labelled "not scored"), not a
    # demand factor. These demand weights were rescaled to sum to 1.0 when deal_size
    # (formerly 0.18) was removed, keeping their relative balance.
    "figure_corrections": 0.22,   # figure/visual corrections — THE cleanest "who could use
                                  #   BioRender" signal, so it's the dominant demand trigger
    "modality_fit":       0.16,   # triggers touch high-complexity modalities (structural gap);
                                  #   strongest measured lift on the Hot-rate
    "preprints":          0.12,   # bioRxiv/medRxiv just-posted papers — EARLIEST demand signal
    "trigger_recency":    0.11,   # how fresh their freshest trigger is (recency bias)
    "clinical_demand":    0.11,   # ClinicalTrials.gov complex-modality pipeline (demand momentum)
    "budget":             0.10,   # ability to pay — NIH $ or company R&D-size proxy
    "funding":            0.07,   # NIH $ specifically (academic ability to pay)
    "not_served":         0.06,   # little/no existing BioRender use (net-new headroom)
    "retractions":        0.025,  # retractions — minor supporting signal (rare, handle with care)
    "publication_volume": 0.025,  # raw output
    # deal_size, patent_drawings & in_press are NOT demand weights. Patents/in-press showed
    # ~zero/negative lift on real need; deal size is a $ fact, not demand. All three feed the
    # deal-size figure (roi_sample: figures/yr x capture x fee) shown on the account instead.
}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9, "WEIGHTS must sum to 1.0"

# Tier cut-offs on the 0-100 opportunity percentile.
TIERS = [
    {"name": "Hot",  "min": 75, "blurb": "Act now — multiple fresh visual triggers, fundable."},
    {"name": "Warm", "min": 45, "blurb": "Solid lead — a real, recent reason to reach out."},
    {"name": "Cold", "min": 0,  "blurb": "Low priority for Full-Serve right now."},
]

MIN_TRIGGERS_FOR_ENRICH = 1
# Enrich enough orgs to cover every actionable (Hot + Warm) lead, not just the
# busiest few — so publication volume, BioRender usage and NIH $ (and therefore
# budget, net-new and deal size) are real for the whole shortlist, not zeros.
MAX_INSTITUTIONS_TO_ENRICH = 1000

# --------------------------------------------------------------------------
# ECONOMICS — editable assumptions behind the ROI calculator. Each carries a
# plain-English "basis" so the user knows it is an assumption, not a fact.
# --------------------------------------------------------------------------
ECONOMICS = {
    "figures_per_paper": {"value": 6,
        "basis": "Rough average of main + supplementary display items in a life-sciences paper. Editable."},
    "fullserve_fee_per_figure_usd": {"value": 900,
        "basis": "BioRender's Full-Serve per-figure price is NOT public (sales-gated; the Custom tier runs "
                 "~6-10% of ARR). So this is anchored to professional done-for-you COMPS: detailed colour "
                 "figures $300-800, complex/3D/multi-panel $800-1,500+ (Vox Illustration); institutional rate "
                 "~$109/hr x 11-25 hrs = $1,200-2,725 (Ohio State HSL). $900 is the scarcity-adjusted midpoint "
                 "— qualified medical illustrators are a constrained supply (~50-95 graduate/yr vs a $347B "
                 "modality pipeline), so pricing power sits high. Editable; replace with the real rate card."},
    "fullserve_complex_premium_mult": {"value": 1.6,
        "basis": "Figures tied to high-complexity modalities (bispecifics, ADCs, CRISPR, CAR-T, PROTACs) can't "
                 "reuse stock assets and need bespoke architecture, so they command the TOP of the comp range. "
                 "Applied to the modality-linked share of an org's figure work. Editable."},
    "inhouse_redraw_hours_per_figure": {"value": 9,
        "basis": "Hours a scientist spends making & revising one publication-grade figure in general tools. Editable."},
    "loaded_hourly_cost_usd": {"value": 55,
        "basis": "Loaded hourly cost of a postdoc/scientist's time (salary + overhead). Editable."},
    "correction_soft_cost_usd": {"value": 7500,
        "basis": "ESTIMATE of the hidden cost of a published figure correction/retraction: staff time + reputational drag. Editable."},
    # Real BioRender subscription pricing (from the published tiers) — used to
    # estimate the seat-expansion opportunity alongside the Full-Serve line.
    "academic_seat_usd_mo": {"value": 35,
        "basis": "BioRender Academic Individual list price ($35/mo)."},
    "industry_seat_usd_mo": {"value": 95,
        "basis": "BioRender Industry Individual list price ($95/mo)."},
    "team_seat_usd_mo": {"value": 95,
        "basis": "BioRender Industry Team per-seat (~$475/mo for 5 seats). Used for company/industry accounts."},
    "estimated_seats": {"value": 5,
        "basis": "Assumed BioRender seats per account for the subscription-expansion estimate. Editable per lead."},
    "fullserve_capture_rate": {"value": 0.02,
        "basis": "The realistic SHARE of an org's annual figures that would actually go to Full-Serve — "
                 "nobody buys bespoke figures for 100% of their output. This turns the headline from a TAM "
                 "ceiling (every figure x fee) into a credible annual deal. 0.02 = the top ~2% highest-stakes "
                 "figures (grant/flagship/complex-modality work). Editable — the single biggest lever on deal size."},
}

# --------------------------------------------------------------------------
# SUPPLY SIDE — the scarce specialist workforce behind "done-for-you" figures.
# The whole BioRender thesis is a structural DEMAND > SUPPLY gap: life-science
# figure demand grows every year while the trained medical-illustrator pipeline
# is tiny and roughly flat. We make that gap a real, editable number instead of
# a slogan. Each value carries a cited, dated basis — no black box.
# --------------------------------------------------------------------------
SUPPLY = {
    "medical_illustrators_graduating_per_year": {"value": 75,
        "basis": "North America's CAAHEP-accredited master's programs in medical illustration (currently ~4: "
                 "Johns Hopkins, Augusta U., U. Illinois Chicago, Rochester IT) graduate only small cohorts — "
                 "~50-95 new certified medical illustrators a year combined (Association of Medical Illustrators "
                 "program data). 75 = midpoint. This is the inflow that has to serve a $300B+ life-science R&D "
                 "base. Editable."},
    "active_medical_illustrators": {"value": 2000,
        "basis": "Working medical/biological illustrators in North America. The Association of Medical "
                 "Illustrators (AMI) has ~900 members; total active professionals (members + non-members, "
                 "incl. in-house and freelance) is commonly put around ~2,000. Used as the specialist "
                 "capacity base. Editable — lower it for a stricter 'board-certified only' view."},
    "figures_per_illustrator_per_year": {"value": 120,
        "basis": "Publication-grade figures one full-time medical illustrator can finish in a year. A detailed "
                 "figure is days, not hours, of work (Vox Illustration / institutional rate cards imply 11-25 "
                 "billable hrs each), so a ~1,800-hr year lands near ~100-150 finished figures. 120 = midpoint. "
                 "Editable."},
}

# --------------------------------------------------------------------------
# SALES REGIONS — group each org into a GTM territory for the CRM-style queue.
# Keyed by ISO alpha-2 country code (from ROR). Anything unmatched -> "Other".
# Editable; this is only a display/filter grouping, it does not affect scoring.
# --------------------------------------------------------------------------
REGIONS = {
    "United States": ["US"],
    "Canada": ["CA"],
    "Europe": ["GB", "IE", "DE", "FR", "CH", "NL", "SE", "DK", "NO", "FI", "IS", "ES", "PT",
               "IT", "BE", "LU", "AT", "PL", "CZ", "SK", "HU", "GR", "RO", "BG", "HR", "SI",
               "EE", "LV", "LT", "RS", "UA", "CY", "MT"],
    "Asia-Pacific": ["CN", "JP", "KR", "IN", "AU", "NZ", "SG", "HK", "TW", "TH", "MY", "ID",
                     "PH", "VN", "PK", "BD", "LK"],
    "Middle East & Africa": ["IL", "SA", "AE", "QA", "KW", "TR", "EG", "ZA", "NG", "KE", "MA",
                             "JO", "LB", "IR", "ET", "GH", "TN", "DZ"],
    "Latin America": ["BR", "MX", "AR", "CL", "CO", "PE", "UY", "EC", "CR", "VE"],
}

# --------------------------------------------------------------------------
# FIELDS OF INTEREST — abstract an org's triggers up from individual paper
# headlines to the research AREAS they cluster in, so a rep sees "what they work
# on" at a glance instead of reading every title. Keyword -> field, scanned in
# each trigger's title/venue (case-insensitive). An org can be in several fields.
# Editable; display/segmentation only (the complex-modality LIFT still comes from
# MODALITY_TERMS above — these are the broader therapeutic/biology areas).
# --------------------------------------------------------------------------
FIELDS = {
    "Oncology": ["cancer", "tumor", "tumour", "oncolog", "carcinoma", "leukemia", "leukaemia",
                 "lymphoma", "melanoma", "glioma", "metasta", "sarcoma", "myeloma"],
    "Immunology & inflammation": ["immun", "inflammat", "autoimmun", "t cell", "t-cell", "b cell",
                                  "b-cell", "cytokine", "macrophage", "antibody", "antigen", "vaccine"],
    "Neuroscience": ["neuro", "brain", "alzheimer", "parkinson", "cognit", "synap", "axon",
                     "glia", "neurodegener", "cortex", "dopamine"],
    "Infectious disease": ["virus", "viral", "sars-cov", "covid", "influenza", "hiv", "bacteri",
                           "pathogen", "infect", "antimicrob", "antibiotic", "malaria", "tuberculosis"],
    "Genetics & genomics": ["genom", "transcriptom", "sequenc", "gene expression", "epigenet",
                            "chromatin", "mutation", "single-cell", "single cell", "rna-seq", "gwas"],
    "Cell & gene therapy": ["gene therapy", "cell therapy", "car-t", "car t", "crispr", "base edit",
                            "stem cell", "regenerat", "aav", "lentivir", "gene editing"],
    "Cardiometabolic": ["cardio", "heart", "vascular", "atheroscler", "diabet", "metabol",
                        "obesity", "insulin", "lipid", "hypertens"],
    "Structural & molecular biology": ["crystal", "cryo-em", "cryoem", "structural biology",
                                       "protein structure", "molecular dynamics", "binding site",
                                       "conformation", "proteom"],
    "Drug discovery & delivery": ["drug discovery", "small molecule", "inhibitor", "pharmacokinet",
                                  "nanoparticle", "formulation", "delivery system", "medicinal chem",
                                  "lead compound", "high-throughput screen"],
    "Microbiome & microbiology": ["microbiome", "microbiota", "gut bacteria", "microbial",
                                  "fungal", "yeast", "biofilm"],
}

# --------------------------------------------------------------------------
# PROOF POINTS — REAL, public BioRender outcomes/claims a rep can cite, each
# with its source URL. Grouped by the audience it fits (academic vs industry).
# Nothing here is invented: every figure is quoted from BioRender's own pages
# (fetched 2026-12). Logos alone are NOT treated as endorsements. Editable.
# --------------------------------------------------------------------------
PROOF_POINTS = {
    "academic": [
        {"stat": "3x", "claim": "NIH funding outcomes for PIs using BioRender (Tulane University, over 3 years)",
         "source": "https://www.biorender.com/case-study/tulane-university"},
        {"stat": "6x", "claim": "faster figure creation — hours to minutes (Tulane University)",
         "source": "https://www.biorender.com/case-study/tulane-university"},
        {"stat": "1 in 4", "claim": "figures cited in Nature in 2025 were built with BioRender",
         "source": "https://www.biorender.com/solutions/academia"},
        {"stat": "500,000+", "claim": "publication citations across leading journals",
         "source": "https://www.biorender.com/solutions/academia"},
    ],
    "industry": [
        {"stat": "Top 30", "claim": "all top-30 pharma companies use BioRender to communicate science",
         "source": "https://www.biorender.com/solutions/industry"},
        {"stat": "minutes", "claim": "publication-ready visuals in minutes, not days",
         "source": "https://www.biorender.com/lp/industry"},
        {"stat": "1-click", "claim": "export for IND, NDA, BLA and more in one click",
         "source": "https://www.biorender.com/solutions/industry"},
        {"stat": "30 days", "claim": "most teams go live in 30 days (pilot, IT review, setup handled)",
         "source": "https://www.biorender.com/solutions/industry"},
        {"quote": "BioRender is essential for turning complex science into clear, compelling stories for leadership and the board.",
         "by": "Christoph Rösli, Director of Research, CSL Behring",
         "source": "https://www.biorender.com/solutions/industry"},
    ],
    "shared": [
        {"stat": "4M+", "claim": "scientists use BioRender worldwide",
         "source": "https://www.biorender.com/solutions/industry"},
    ],
}

# --------------------------------------------------------------------------
# BUDGET / ABILITY-TO-PAY MODEL — surfaces high-value targets, companies too.
# --------------------------------------------------------------------------
# NIH RePORTER only covers US academic/hospital grantees, so it misses well-
# funded biotech/pharma companies. The budget signal blends what we CAN see for
# everyone into one 0-1 "can they afford done-for-you figures?" score, then
# percentile-ranks it. Each component is normalised on a plain, editable cap so
# the math is inspectable — no black box. Companies with lots of patents and
# papers score high even with zero NIH dollars.
BUDGET_MODEL = {
    "nih_cap_usd": {"value": 50_000_000,
        "basis": "NIH $ at/above this maps to a full budget score. Editable."},
    "pub_cap": {"value": 3000,
        "basis": "Papers (window) at/above this maps to full size score — a proxy for org scale/output."},
    "patent_cap": {"value": 10,
        "basis": "Biotech patent applications (our scan) at/above this maps to full R&D-spend score."},
    "ct_cap": {"value": 15,
        "basis": "Complex-modality clinical trials (our CT.gov pull) at/above this maps to full "
                 "budget score — running this many trials is strong evidence of a large R&D budget, "
                 "and it's the proxy that covers well-funded companies with no NIH $."},
    "sec_rd_cap_usd": {"value": 500_000_000,
        "basis": "SEC-reported annual R&D spend at/above this maps to full budget score. This is "
                 "DIRECT evidence (not a proxy) for public companies — real dollars from their 10-K."},
    "cordis_cap_eur": {"value": 50_000_000,
        "basis": "EU research funding (Horizon Europe / ERC EC contribution, from CORDIS) at/above this "
                 "maps to full budget score — the NON-US counterpart to the NIH cap, so European orgs "
                 "(which NIH never covers) get real ability-to-pay credit. DIRECT evidence. Editable."},
    # how the components blend into the raw budget score (sum = 1.0)
    "w_nih": {"value": 0.34, "basis": "Weight on NIH grant dollars (direct ability-to-pay for US grantees)."},
    "w_pub": {"value": 0.12, "basis": "Weight on publication volume (org scale proxy, covers companies)."},
    "w_patent": {"value": 0.13, "basis": "Weight on patent activity (R&D-spend proxy, covers companies)."},
    "w_ct": {"value": 0.13, "basis": "Weight on clinical-trial count (R&D-budget proxy for companies/pharma)."},
    "w_sec_rd": {"value": 0.16, "basis": "Weight on SEC-reported R&D $ (direct budget evidence for public companies)."},
    "w_cordis": {"value": 0.12, "basis": "Weight on EU (Horizon/ERC) funding (direct ability-to-pay for non-US orgs)."},
}

# --------------------------------------------------------------------------
# Fetch limits + per-host politeness (bound the build; raise for more data)
# --------------------------------------------------------------------------
FETCH = {
    "corrections_target": 1600,
    "retractions_target": 1000,
    "inpress_target": 1200,
    "attribution_lookup_cap": 120,   # max DOI->affiliation lookups per layer
                                     # (EPMC core lookups are ~5-8s each; retractions
                                     #  are a low-weight layer, so we bound this)
    # USPTO: sorted by most-recent filing, we page deep through each biotech art
    # unit and detect drawing objections client-side. 44 pages x 25 = ~1,100
    # recent apps/unit x 34 units ~= 37k apps scanned. Throttled + resumable, so
    # it batches over ~30-45 min and only runs once (cached).
    "uspto_pages_per_unit": 44,
    "uspto_page_size": 25,           # ODP caps pagination.limit
    "page_size": 200,
    "ror_score_min": 0.80,
    "max_retries": 6,
    # ClinicalTrials.gov: cap trials pulled per modality search term (window-filtered,
    # newest first) so the demand-momentum pull stays bounded and resumable.
    "ct_target_per_term": 500,
    "ct_page_size": 100,
    # polite delay between calls, per host
    "delay": {"europepmc": 0.4, "crossref": 0.35, "ror": 0.4, "uspto": 1.6, "nih": 0.6,
              "clinicaltrials": 0.3, "cordis": 0.0, "biorxiv": 0.15},
}
NIH_FISCAL_YEARS = [TODAY.year, TODAY.year - 1, TODAY.year - 2]

# --------------------------------------------------------------------------
# SEC EDGAR — public-company R&D spend (budget) + recent capital raised (urgency).
# Structured XBRL "frames" give one value per filer per period in a single call,
# so this is fast and needs no per-company requests. Matched to our company orgs
# by EXACT normalised name (precision-first) — no geocoding.
# --------------------------------------------------------------------------
SEC_ENABLED = True
SEC_RD_CONCEPT = "ResearchAndDevelopmentExpense"
# equity raised — two common concepts; we take the larger reported value
SEC_RAISE_CONCEPTS = ["ProceedsFromIssuanceOfCommonStock", "ProceedsFromIssuanceOrSaleOfEquity"]
# most-recent complete calendar years first; we keep the latest value we find
SEC_YEARS = [f"CY{TODAY.year - 1}", f"CY{TODAY.year - 2}"]
# a company whose latest equity raise is at/above this is flagged "recently raised"
SEC_RAISE_FLAG_USD = 10_000_000
# SEC asks automated clients to send a descriptive User-Agent with a contact.
# We send a generic one — never the user's own identity/email (that stays private).
SEC_USER_AGENT = "BR-Demand-Mapper research prototype (contact: research@example.com)"

# --------------------------------------------------------------------------
# CORDIS — EU research funding (Horizon Europe / ERC / Marie Curie / EIC).
# NIH only covers US grantees, so every European org scores zero on funding.
# CORDIS publishes an OPEN, dated bulk dataset (organization.csv) with the EC
# contribution per participating org — the non-US counterpart to NIH RePORTER.
# One download, parsed to {normalised name -> EUR}, matched like SEC. No auth.
# --------------------------------------------------------------------------
CORDIS_ENABLED = True
CORDIS_HE_URL = "https://cordis.europa.eu/data/cordis-HORIZONprojects-csv.zip"
# EC contribution is reported in EUR; convert to USD for the (USD) budget caps.
# Editable fixed rate — a rough recent EUR->USD average, NOT live FX.
CORDIS_EUR_USD = 1.08

USER_AGENT = "BR-Demand-Mapper/0.2 (BioRender GTM prototype; mailto:gtm@example.com)"
