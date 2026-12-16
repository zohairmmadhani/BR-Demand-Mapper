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
    "in_press": False,         # KILLED — 0.25x lift (Crossref accepted-date too sparse)
    "patent_drawings": False,  # KILLED — 0.75x lift; a formatting objection, not figure demand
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
PREPRINT_WINDOW_DAYS = 180       # how far back a preprint still counts as "fresh demand" (~6 months)
PREPRINT_MAX_PAGES = 900         # per server safety cap (30 records/page)
PREPRINT_END = TODAY.isoformat()
PREPRINT_START = (TODAY - _dt.timedelta(days=PREPRINT_WINDOW_DAYS)).isoformat()

# --------------------------------------------------------------------------
# SOURCES — every real dataset, labelled + dated. These show in the UI's
# "where did this number come from?" panel.
# --------------------------------------------------------------------------
SOURCES = [
    {"key": "europepmc_corrections",
     "label": "Figure corrections BioRender could have made (schematic/diagram/pathway)",
     "org": "Europe PMC (EMBL-EBI)", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://europepmc.org/RestfulWebService",
     "note": "Correction/erratum notices, filtered two ways: (1) the notice is about a "
             "FIGURE, and (2) the figure is BioRender-ADDRESSABLE — a schematic, mechanism/"
             "pathway diagram, graphical abstract or illustration. A doctored western blot or "
             "a mislabelled micrograph is excluded, because BioRender draws explanatory art, it "
             "can't fix an imaging/blot problem. The honest 'could BioRender have helped?' signal, "
             "and the primary demand trigger."},
    {"key": "crossref_retractions",
     "label": "Figure-caused retractions (Retraction Watch reasons)",
     "org": "Retraction Watch Database (open via Crossref Labs)", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://api.labs.crossref.org/data/retractionwatch",
     "note": "Retractions joined by DOI to the Retraction Watch reason taxonomy; the score "
             "counts ONLY the single reason 'Duplication of/in Image' — a reused / copy-pasted / "
             "relabelled figure panel. That is a figure-WORKFLOW failure (sloppy hand-assembly, no "
             "source-of-truth), the most on-message and least accusatory image reason. Broader "
             "image reasons (manipulation, falsification) are tracked but NOT scored. Rare, so "
             "weighted modestly and framed as sensitive supporting evidence, never an opener."},
    {"key": "biorxiv_preprints",
     "label": "Preprints (bioRxiv / medRxiv) — earliest visual-demand signal",
     "org": "bioRxiv / medRxiv (Cold Spring Harbor Laboratory)",
     "vintage": "last 6 months",
     "url": "https://api.biorxiv.org/",
     "note": "Just-posted preprints, attributed to the corresponding-author "
             "institution the API prints on every record. The score counts only "
             "COMPLEX-MODALITY preprints (title matches the modality vocabulary) — "
             "the earliest demand in exactly the drawn-from-scratch science "
             "Full-Serve sells, before any journal or correction."},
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
    {"key": "sec_form_d_s1_8k",
     "label": "Private raises, IPOs & M&A — net-new discovery + fresh budget (Form D / S-1 / 8-K)",
     "org": "SEC EDGAR full-text search (efts.sec.gov)", "vintage": "Form D / S-1 last ~8 months, 8-K last ~6 months",
     "url": "https://efts.sec.gov/LATEST/search-index",
     "note": "Beyond public-company financials: biotech/pharma FILINGS. Form D is a private "
             "company's capital-raise notice (we parse the actual dollar amount + the issuer's own "
             "industry tag from the filing) — this surfaces freshly-funded PRIVATE biotechs that "
             "have no papers and no public financials (the 'Fresh capital raises' list). S-1 = IPO "
             "registration (about to get cash); 8-K with a merger clause = M&A event. On-map company "
             "orgs matched by exact name get a dated raise/IPO/M&A 'reach out now' signal; the rest "
             "become net-new leads. Keyword name-match catches most biotechs, not all; Form D reports "
             "amount raised, not valuation. Investment vehicles (funds/LPs) are filtered out."},
    {"key": "europepmc_penetration",
     "label": "BioRender/schematic full-text recall booster (deeper than OpenAlex OA-only)",
     "org": "Europe PMC (EMBL-EBI) search API", "vintage": f"{WINDOW_START} to {WINDOW_END}",
     "url": "https://europepmc.org/RestfulWebService",
     "note": "OpenAlex full-text search only reads the open-access portion of a paper, so it "
             "undercounts BioRender credits and schematic figures. Europe PMC searches a larger "
             "full-text corpus; per org we re-run the same BioRender + schematic counts and take the "
             "MORE COMPLETE number, making the penetration rate more honest. Affiliation match is a "
             "best-effort name match, so these counts are a complementary recall boost, not a census."},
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
# BIORENDER-ADDRESSABLE visual vocabulary — the subset of figure work BioRender
# actually produces. A "figure correction" only counts toward DEMAND if the
# visual is the kind BioRender could have made in the first place: a schematic,
# a mechanism/pathway diagram, a graphical abstract, an illustration. A doctored
# western blot or a mislabelled micrograph is a figure error BioRender CANNOT
# fix (it draws explanatory art, it is not an imaging/blot tool), so those are
# deliberately EXCLUDED from the scored signal. This is the honest "could
# BioRender have helped?" filter — the generic FIGURE_TERMS ("panel", "image",
# "figure") are NOT here because they usually point at exactly that kind of
# photographic/blot evidence. Detected the same two ways as figure_measured:
# an EPMC full-text id-set query AND-ing these terms, OR a title hit.
BIORENDER_TERMS = [
    "schematic", "diagram", "graphical abstract", "illustration",
    "mechanism diagram", "mechanism of action", "pathway", "scheme",
    "model figure", "cartoon", "workflow",
]

# --------------------------------------------------------------------------
# HIGH-COMPLEXITY MODALITY VOCABULARY — the structural "demand > supply" gap.
# --------------------------------------------------------------------------
# PROVENANCE (honest): these five families are NOT a list BioRender published.
# They are our curation of the pharma industry's standard "new / novel modalities"
# taxonomy, which is consistent across BCG (new modalities = 57% of the ~$347B
# pipeline) and IQVIA (mAbs -> bi/multispecifics -> ADCs -> cell & gene therapy,
# with radioligands the leading oncology edge). The $347B / 57% figure is a
# verified BCG number; the five-family grouping and the keyword lists below are
# OUR editable assumption, written down here in the open. When a trigger (a
# correction, retraction or patent) is ABOUT one of these modalities, off-the-shelf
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
    # FOUR demand signals, nothing else. The score ranks DEMAND only — how much a
    # lab needs bespoke figures right now — and every signal here is one we can tie
    # to a figure BioRender could actually make. Everything else that used to score
    # is now a QUALIFIER (modality, budget/ability-to-pay, headroom, volume) shown
    # on the account but kept out of the demand blend, or was DROPPED for poor lift.
    "preprints":          0.35,   # COMPLEX-MODALITY preprints (bioRxiv/medRxiv) — the earliest,
                                  #   highest-intent demand: a paper whose figures are being made
                                  #   RIGHT NOW, before the journal version is finalised. Lead signal.
    "clinical_demand":    0.30,   # COMPLEX-MODALITY clinical pipeline (CT.gov) — forward-looking
                                  #   programs heading for a data readout, which drives the investor,
                                  #   regulatory AND publication figure crunch at once. Co-lead signal.
    "figure_corrections": 0.25,   # figure corrections that are BioRender-ADDRESSABLE (schematic/
                                  #   diagram/pathway/graphical-abstract) — solid "a figure we could
                                  #   have made needed fixing" proof, but backward-looking, so moderate.
    "retractions":        0.10,   # IMAGE-DUPLICATION retractions (Retraction Watch) only — highest-
                                  #   precision but rare and sensitive; kept as light supporting
                                  #   evidence, deliberately the smallest weight.
    # NOT scored (measured LIFT vs Hot-rate on real data, 1.0 = no signal):
    #   USPTO drawing objections  0.75x  -> adjacent/FUTURE opportunity (needs a patent-compliant
    #                                        export feature before BioRender can address it), not demand.
    #   in-press (just-accepted)  0.25x  -> parked (Crossref accepted-date too sparse to be reliable).
    # QUALIFIERS (shown, not scored): modality fit, budget/ability-to-pay, not_served headroom,
    #   publication volume, trigger recency (recency still decays each signal internally), deal size.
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
    "by_hand_designer_fee_per_figure_usd": {"value": 900,
        "basis": "The COMPARISON anchor — what the same figure costs through the alternative BioRender "
                 "replaces: a by-hand design shop / freelance medical illustrator. Pro done-for-you comps: "
                 "detailed colour figures $300-800, complex/3D/multi-panel $800-1,500+ (Vox Illustration); "
                 "institutional rate ~$109/hr x 11-25 hrs = $1,200-2,725 (Ohio State HSL). $900 = scarcity-"
                 "adjusted midpoint (only ~50-95 certified medical illustrators graduate/yr). This is NOT "
                 "BioRender's price — it is the by-hand cost BR undercuts on both $ and speed. Editable."},
    "by_hand_complex_premium_mult": {"value": 1.6,
        "basis": "Complex-modality figures (bispecifics, ADCs, CRISPR, CAR-T, PROTACs) can't reuse stock art "
                 "and need bespoke architecture, so a by-hand shop charges the TOP of the comp range. Applied "
                 "to the modality-linked share of an org's figure work in the comparison. Editable."},
    "inhouse_redraw_hours_per_figure": {"value": 9,
        "basis": "Hours a scientist spends making & revising one publication-grade figure in general tools. Editable."},
    "loaded_hourly_cost_usd": {"value": 55,
        "basis": "Loaded hourly cost of a postdoc/scientist's time (salary + overhead). Editable."},
    "correction_soft_cost_usd": {"value": 7500,
        "basis": "ESTIMATE of the hidden cost of a published figure correction/retraction: staff time + reputational drag. Editable."},
    "retraction_funded_cost_usd": {"value": 400000,
        "basis": "ESTIMATE of the public research funding tied to ONE retracted paper, shown per account as context "
                 "(not in the score, not on the map). The misconduct-retraction literature puts direct grant funding "
                 "per retracted article in the high-six-figures — studies vary widely — so this is a deliberately "
                 "conservative placeholder. Editable; replace with your own figure or a per-grant lookup."},
    # ----------------------------------------------------------------------
    # SEAT MODEL — BioRender is a per-SEAT SaaS business. The account opportunity
    # is seat-expansion ARR: (seats we think we can expand to - seats we think
    # they already have) x BioRender's real published seat price. No invented
    # Full-Serve premium, no volume discounts — just their list pricing.
    # ----------------------------------------------------------------------
    "academic_seat_usd_mo": {"value": 35,
        "basis": "BioRender Academic Individual list price ($35/mo). Public tier — used as-is for academic orgs."},
    "industry_seat_usd_mo": {"value": 95,
        "basis": "BioRender Industry Individual list price ($95/mo). Public tier — used as-is for company orgs."},
    # What academic buyers actually pay, from public purchase records: about 45 US
    # federal awards on USAspending.gov and about 17 university pages.
    "academic_lab_seat_usd_yr": {"value": 240,
        "basis": "ACADEMIC, 5-19 open seats. BioRender's published Lab plan: $99/mo for 5 seats, extra seats "
                 "+$20/mo = $240/seat/yr (pricing page). Used when an academic org has 5-19 open seats."},
    "academic_institution_seat_usd_yr": {"value": 215,
        "basis": "ACADEMIC, 20+ open seats. BioRender's Institution tier is 'Custom', so there is no list price. "
                 "Observed paid price: $195-217/seat/yr at Minnesota ($216.67), Bergen and Mainz ($215.40), "
                 "NC State ($205.40), UAB, Ohio State, Imperial (~$195) and several NIH institutes ($215.40 x "
                 "50/75 seats). About half of the $420 Individual list. Three NIH orders of 200-250 seats paid "
                 "~$100, but one 300-seat order paid $176, so no further volume step is applied. Editable."},
    "academic_institution_min_seats": {"value": 20,
        "basis": "BioRender: 'Institutional licenses are designed for groups of 20 or more users.'"},
    "academic_lab_min_seats": {"value": 5,
        "basis": "BioRender's Lab plan starts at 5 seats."},
    "seats_per_paper": {"value": 0.3,
        "basis": "Figure-making scientists implied per paper in the 36-mo window. Papers scale with research "
                 "headcount but authors overlap across an org's output, so this is well below authors/paper. "
                 "0.3 ~ one figure-making seat per ~3 papers. Applied to BOTH total output (seats we could reach) "
                 "and BioRender-acknowledging papers (seats they likely have today). Editable — biggest lever."},
    "netnew_capital_per_seat_usd": {"value": 600000,
        "basis": "Net-new Form D firms have no papers, so their seats can't be counted from author "
                 "headcount. As a ROUGH, clearly-labelled proxy only, estimate figure-making seats from "
                 "capital raised: ~$600K of raised capital per BioRender-relevant scientific seat (funds a "
                 "few years of runway; only a fraction of staff make figures). Editable. Kept in a SEPARATE "
                 "net-new estimate — never folded into the author-headcount seat-expansion total."},
    "china_price_factor": {"value": 0.5,
        "basis": "CHINA ONLY. Share of BioRender's list seat price assumed realisable in mainland China. No "
                 "public source for BioRender's China pricing, discounting or free-tier use was found, so this "
                 "is a placeholder: 0.5 = half of list. It reflects lower regional software pricing plus "
                 "procurement and payment friction for a foreign vendor. Seat counts are unchanged; only the "
                 "dollars are scaled. Set to 1.0 to price China at full list. Editable."},
    "pharma_headcount_sizing_on": {"value": 0,
        "basis": "PHARMA ONLY. 0 = off (default): pharma seats are published researchers, the same rule as "
                 "every other org, and the employee-based estimate is shown as context only. 1 = size pharma "
                 "on total employees x pharma_figure_maker_share. Editable."},
    "pharma_figure_maker_share": {"value": 0.10,
        "basis": "PHARMA ONLY. Share of a pharma company's total employees who make scientific figures. Paper "
                 "authors capture only discovery scientists; medical affairs, regulatory, clinical and investor "
                 "teams make figures that never reach a journal. Total employees come from the company's own SEC "
                 "annual report (quoted sentence + link kept). Reference points from those filings: Novo Nordisk's "
                 "R&D organisation is ~14% of staff (10,000 of 69,505); 17% of BioNTech staff hold a doctorate "
                 "(1,310 of 7,807). 10% sits below both because not everyone in R&D draws figures. Applied only "
                 "when it exceeds the published-researcher count, which stays as the floor. Editable."},
    "seats_per_trial": {"value": 4,
        "basis": "Figure-making team seats implied per active complex-modality trial program — the only size "
                 "signal for pipeline-only pharma subs with no papers of their own (regulatory / medical-affairs "
                 "/ publication figure work clusters around each trial). Editable."},
}

# --------------------------------------------------------------------------
# PRICING EXCEPTION — clearly FOR-PROFIT health systems (NOT academic medical
# centres). An org in the Hospital/medical segment whose name matches one of
# these is billed at BioRender's INDUSTRY seat price, not academic: a commercial
# hospital chain does not qualify for academic pricing. Conservative, distinctive
# substrings only (matched case-insensitively against the org name); academic
# medical centres and non-profit systems are deliberately left on academic pricing.
# --------------------------------------------------------------------------
FOR_PROFIT_HEALTH_SYSTEMS = [
    "hca healthcare", "tenet health", "community health systems",
    "universal health services", "encompass health", "select medical",
    "surgery partners", "davita", "fresenius medical", "envision health",
    "ardent health", "steward health", "prospect medical", "pediatrix",
]

# --------------------------------------------------------------------------
# IN-HOUSE ILLUSTRATION TEAMS — a curated, PARTIAL, best-effort list.
# The user asked to flag orgs that have their own scientific/medical illustration
# capacity. This is NOT inferable at scale from public data (no dataset lists who
# has an in-house illustrator), so we hand-curate only orgs with a PUBLIC, verifiable
# illustration program, core facility, or media team. Honest about its limits:
# absence here means "we couldn't verify one," NOT "they have none."
# Each entry: name-substring (lowercased) -> {team, kind, source}. kind is one of:
#   "accredited_program" — runs a CAAHEP-accredited medical-illustration degree
#                          (so trained illustrators on site; a different sell)
#   "media_core"         — a named in-house scientific-media / illustration service
# Matched on institution name (substring, case-insensitive).
# --------------------------------------------------------------------------
IN_HOUSE_ILLUSTRATION = {
    "johns hopkins": {
        "team": "Dept. of Art as Applied to Medicine (founded 1911, the world's oldest medical-illustration program)",
        "kind": "accredited_program",
        "source": "https://medicalart.johnshopkins.edu/"},
    "augusta university": {
        "team": "Medical Illustration Graduate Program (CAAHEP-accredited)",
        "kind": "accredited_program",
        "source": "https://www.augusta.edu/alliedhealth/medical-illustration/"},
    "illinois at chicago": {
        "team": "Biomedical Visualization MS (CAAHEP-accredited)",
        "kind": "accredited_program",
        "aliases": ["illinois at chicago", "illinois chicago", "illinois-chicago"],
        "source": "https://ahs.uic.edu/biomedical-health-information-sciences/academics/ms-bvis/"},
    "rochester institute of technology": {
        "team": "Medical Illustration BFA/MFA (CAAHEP-accredited)",
        "kind": "accredited_program",
        "source": "https://www.rit.edu/study/medical-illustration-bfa"},
    "university of toronto": {
        "team": "Biomedical Communications (MScBMC, CAAHEP-accredited)",
        "kind": "accredited_program",
        "source": "https://bmc.med.utoronto.ca/"},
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
