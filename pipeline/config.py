"""
config.py — THE SINGLE CONTROL PANEL for the BioRender Demand Mapper pipeline.

Everything the tool "believes" lives here so you change a number in ONE place
and re-run. Nothing downstream invents numbers: it either comes from a real,
dated public dataset (see SOURCES) or from an editable assumption written down
here in the open (ECONOMICS / THRESHOLDS / WEIGHTS). That is the "no black box"
rule, inherited from the Toronto "Open Practice" tool this is modelled on.

Run order:  fetch_sources.py  ->  build.py  ->  build_web.py
"""

from __future__ import annotations
import datetime as _dt
import os

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(PIPELINE_DIR)
CACHE_DIR = os.path.join(PIPELINE_DIR, "cache")       # raw API responses live here
WEB_DIR = os.path.join(REPO_DIR, "web")
DATA_DIR = os.path.join(WEB_DIR, "data")              # the "plated meal" the web page reads

# --------------------------------------------------------------------------
# The question the tool answers
# --------------------------------------------------------------------------
#   BUYER  = a BioRender go-to-market / sales rep (Full-Serve "depiction" team)
#   LEAD   = a research institution that recently had a PUBLIC figure/visual
#            stumble (a correction / erratum), i.e. a warm, timely reason to
#            reach out and offer BioRender's figure-creation service.
#
# The tool ranks institutions worldwide by how good a Full-Serve opportunity
# they are, and writes a plain-English outreach pitch + an editable ROI model
# for each — every number tracing to a public record or an editable assumption.

# --------------------------------------------------------------------------
# Time window — how far back a "recent" correction counts as a trigger event
# --------------------------------------------------------------------------
WINDOW_MONTHS = 18
TODAY = _dt.date.today()
WINDOW_START = (TODAY - _dt.timedelta(days=int(WINDOW_MONTHS * 30.4))).isoformat()
WINDOW_END = TODAY.isoformat()

# --------------------------------------------------------------------------
# SOURCES — every real dataset, with a human label, the organisation, the
# vintage, and the URL. These labels are what the UI shows on "where did this
# number come from?" hovers. Keep them honest and dated.
# --------------------------------------------------------------------------
SOURCES = [
    {
        "key": "europepmc_corrections",
        "label": "Published corrections & errata (figure/visual triggers)",
        "org": "Europe PMC (EMBL-EBI)",
        "vintage": f"{WINDOW_START} to {WINDOW_END}",
        "url": "https://europepmc.org/RestfulWebService",
        "note": "REST search for PUB_TYPE 'Published Erratum' / correction notices. "
                "Open, no key required. This is the primary TRIGGER layer.",
    },
    {
        "key": "europepmc_figurecorrections",
        "label": "Corrections whose text mentions a figure/schematic/diagram",
        "org": "Europe PMC (EMBL-EBI)",
        "vintage": f"{WINDOW_START} to {WINDOW_END}",
        "url": "https://europepmc.org/RestfulWebService",
        "note": "Same as above, intersected with figure/visual terms — the "
                "MEASURED 'this was about a picture' subset.",
    },
    {
        "key": "europepmc_pubvolume",
        "label": "Publication volume per institution",
        "org": "Europe PMC (EMBL-EBI)",
        "vintage": f"{WINDOW_START} to {WINDOW_END}",
        "url": "https://europepmc.org/RestfulWebService",
        "note": "hitCount of AFF:\"<institution>\" in the window — a proxy for how "
                "many figures/yr they produce (= ability to use Full-Serve a lot).",
    },
    {
        "key": "europepmc_biorender",
        "label": "Existing BioRender usage (acknowledgement mentions)",
        "org": "Europe PMC (EMBL-EBI)",
        "vintage": f"{WINDOW_START} to {WINDOW_END}",
        "url": "https://europepmc.org/RestfulWebService",
        "note": "hitCount of 'BioRender' AND AFF:\"<institution>\" — the "
                "'already served' / self-serve-user signal (upsell vs. net-new).",
    },
    {
        "key": "ror",
        "label": "Institution identity & geolocation",
        "org": "Research Organization Registry (ROR)",
        "vintage": "ROR v2 API (live)",
        "url": "https://ror.org",
        "note": "Turns a messy affiliation string into a canonical institution "
                "with a country, city and lat/long for the map.",
    },
    {
        # Documented here as the intended enrichment even though v1 uses the
        # correction's own grant metadata rather than live RePORTER calls.
        "key": "nih_reporter",
        "label": "Grant funding size (intended enrichment)",
        "org": "NIH RePORTER",
        "vintage": "not yet wired in v1",
        "url": "https://reporter.nih.gov/",
        "note": "v1 uses grant AGENCIES listed on the correction metadata as the "
                "funding signal. RePORTER $ amounts are the planned upgrade.",
    },
    {
        "key": "retraction_watch",
        "label": "Retraction Watch database (intended enrichment)",
        "org": "Retraction Watch / Crossref",
        "vintage": "not yet wired in v1",
        "url": "http://retractiondatabase.org/",
        "note": "Retractions (stronger trigger than corrections) with reasons that "
                "often cite image concerns. Planned addition to the trigger layer.",
    },
]

# --------------------------------------------------------------------------
# Figure / visual vocabulary — how we decide a correction "was about a picture"
# --------------------------------------------------------------------------
FIGURE_TERMS = [
    "figure", "schematic", "diagram", "graphical abstract", "illustration",
    "mechanism diagram", "pathway", "scheme", "panel", "image", "cover art",
]

# --------------------------------------------------------------------------
# Institution "segment" — plain-language buckets derived from ROR org types.
# Used by the frontend's "who are you selling to?" filter.
# --------------------------------------------------------------------------
ORG_TYPE_SEGMENT = {
    "education": "University",
    "healthcare": "Hospital / medical",
    "facility": "Research institute",
    "nonprofit": "Research institute",
    "government": "Government lab",
    "company": "Company (biotech / pharma)",
    "archive": "Other",
    "funder": "Other",
    "other": "Other",
}
SEGMENTS = ["University", "Hospital / medical", "Research institute",
            "Government lab", "Company (biotech / pharma)", "Other"]

# --------------------------------------------------------------------------
# SCORING WEIGHTS — how much each transparent signal counts toward the final
# opportunity score. Must sum to 1.0. Change these to re-prioritise.
#
#   trigger_recency   : how fresh their most recent correction is (warm = now)
#   correction_volume : how many recent corrections (more friction = more need)
#   figure_relevance  : share of their corrections that were about a figure
#   funding           : funded work present (= budget to pay for Full-Serve)
#   publication_volume: how many papers/figures they produce (= deal size)
#   not_served        : they do NOT already lean on BioRender (net-new upside)
# --------------------------------------------------------------------------
WEIGHTS = {
    "trigger_recency":    0.22,
    "correction_volume":  0.24,
    "figure_relevance":   0.20,
    "funding":            0.12,
    "publication_volume": 0.12,
    "not_served":         0.10,
}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9, "WEIGHTS must sum to 1.0"

# Tier cut-offs on the 0-100 opportunity percentile.
TIERS = [
    {"name": "Hot",  "min": 75, "blurb": "Act now — fresh, figure-relevant, fundable."},
    {"name": "Warm", "min": 45, "blurb": "Solid lead — a real reason to reach out."},
    {"name": "Cold", "min": 0,  "blurb": "Low priority for Full-Serve right now."},
]

# Only institutions with at least this many recent corrections get the
# (slower) per-institution enrichment calls, and only the top N by correction
# count, to keep the first build fast and polite to the APIs.
MIN_CORRECTIONS_FOR_ENRICH = 1
MAX_INSTITUTIONS_TO_ENRICH = 120

# --------------------------------------------------------------------------
# ECONOMICS — the editable assumptions behind the ROI calculator.
# Every one carries a plain-English "basis" so the user knows it is an
# assumption they can change, not a fact. These are STARTING POINTS; the
# web calculator lets the rep edit every field live.
# --------------------------------------------------------------------------
ECONOMICS = {
    "figures_per_paper": {
        "value": 6,
        "basis": "Rough average of main + supplementary display items in a life-"
                 "sciences paper. Editable.",
    },
    "fullserve_fee_per_figure_usd": {
        "value": 850,
        "basis": "ESTIMATE of a professional scientific-illustration / Full-Serve "
                 "per-figure fee. Placeholder — replace with BioRender's real rate card.",
    },
    "inhouse_redraw_hours_per_figure": {
        "value": 9,
        "basis": "Hours a scientist/postdoc spends making & revising one publication-"
                 "grade figure in general tools. Editable.",
    },
    "loaded_hourly_cost_usd": {
        "value": 55,
        "basis": "Loaded hourly cost of a postdoc/scientist's time (salary + overhead). "
                 "Editable.",
    },
    "correction_soft_cost_usd": {
        "value": 7500,
        "basis": "ESTIMATE of the hidden cost of a published figure correction: staff "
                 "time to fix + resubmit + reputational drag. Soft number, editable.",
    },
    "fullserve_annual_subscription_usd": {
        "value": 12000,
        "basis": "ESTIMATE of an annual lab/department BioRender + Full-Serve retainer. "
                 "Placeholder — replace with the real plan price.",
    },
}

# --------------------------------------------------------------------------
# Fetch limits (bound the first build; raise for a fuller dataset)
# --------------------------------------------------------------------------
FETCH = {
    "corrections_target": 1200,   # how many recent corrections to pull (all)
    "page_size": 200,             # Europe PMC page size (max 1000)
    "polite_delay_s": 0.4,        # pause between API calls (be a good citizen)
    "max_retries": 6,
    "ror_score_min": 0.80,        # minimum ROR match confidence to accept
}

USER_AGENT = "BR-Demand-Mapper/0.1 (BioRender GTM prototype; mailto:gtm@example.com)"
