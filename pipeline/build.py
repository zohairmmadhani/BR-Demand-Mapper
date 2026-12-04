"""
build.py — THE BRAIN (offline).

Reads the caches produced by fetch_sources.py and turns them into the small
static data files the web page reads. In order it:

  a) loads corrections + geocodes + enrichment
  b) groups corrections by institution and joins in the enrichment
  c) computes TRANSPARENT signals, each converted to a PERCENTILE RANK so the
     map spreads out evenly and numbers are comparable
  d) blends them (weights from config) into one opportunity score + Hot/Warm/Cold tier
  e) recommends a Full-Serve "play" per institution
  f) auto-writes a plain-English outreach pitch from that institution's own numbers
  g) computes a starting ROI sample (the web calculator lets the rep edit it live)
  h) writes web/data/{institutions.json, summary.json, leads.csv}

No number here is invented: it comes from a cached public record or from an
editable assumption in config.py.
"""

from __future__ import annotations
import csv
import datetime as _dt
import json
import os
from collections import defaultdict

import config as C


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def load(name: str):
    path = os.path.join(C.CACHE_DIR, name)
    if not os.path.exists(path):
        raise SystemExit(f"Missing cache {path} — run fetch_sources.py first.")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def percentile_ranks(values):
    """Map each value to its percentile rank (0-100). Ties share the mid-rank."""
    n = len(values)
    if n == 0:
        return []
    srt = sorted(values)
    out = []
    import bisect
    for v in values:
        lo = bisect.bisect_left(srt, v)
        hi = bisect.bisect_right(srt, v)
        rank = (lo + hi) / 2.0  # average rank for ties
        out.append(round(100.0 * rank / n, 1))
    return out


def segment_of(types):
    t = set(types or [])
    if "company" in t:
        return "Company (biotech / pharma)"
    if "healthcare" in t:
        return "Hospital / medical"
    if "education" in t:
        return "University"
    if "facility" in t or "nonprofit" in t:
        return "Research institute"
    if "government" in t:
        return "Government lab"
    return "Other"


def days_since(date_str):
    if not date_str:
        return 9999
    for fmt in ("%Y-%m-%d", "%Y-%m"):
        try:
            d = _dt.datetime.strptime(date_str[:len(fmt) + 2 if fmt == "%Y-%m-%d" else 7], fmt).date()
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
    if months < 18:
        return f"{months} months"
    return f"{round(days / 365.25, 1)} years"


# --------------------------------------------------------------------------
# pitch + play
# --------------------------------------------------------------------------
def recommend_play(inst):
    fshare = inst["figure_share"]
    served = inst["served_ratio"]
    if served >= 0.03 and inst["biorender_mentions"] >= 5:
        return ("Upsell existing BioRender users to Full-Serve",
                "They already use BioRender self-serve — pitch done-for-you figures for their high-stakes papers.")
    if fshare >= 0.5 and inst["funded"]:
        return ("Full-Serve figure overhaul",
                "A funded lab with figure-specific corrections — the clearest 'we could have caught this' story.")
    if inst["pub_volume"] >= 1 and inst["not_served_raw"] >= 0.97:
        return ("Net-new department rollout",
                "High output, little/no BioRender footprint yet — land-and-expand territory.")
    if inst["n_corrections"] >= 3:
        return ("Quality-assurance angle",
                "Repeated visual corrections — position Full-Serve as pre-submission insurance.")
    return ("Nurture / low touch",
            "A real but lighter signal — worth a templated touch, not a full ABM push.")


def write_pitch(inst):
    name = inst["name"]
    where = ", ".join([p for p in [inst.get("city"), inst.get("country")] if p])
    bits = []
    bits.append(
        f"{name}{f' ({where})' if where else ''} published {inst['n_corrections']} "
        f"figure/visual correction{'s' if inst['n_corrections'] != 1 else ''} in the last "
        f"{C.WINDOW_MONTHS} months"
        + (f" — {inst['n_figure']} explicitly flagged as being about a figure, schematic or diagram."
           if inst['n_figure'] else ", a warm reason to reach out.")
    )
    if inst.get("latest_journal"):
        bits.append(f"Their most recent was ~{human_ago(inst['recency_days'])} ago, "
                    f"in {inst['latest_journal']}.")
    if inst["pub_volume"]:
        ann = round(inst["pub_volume"] * 12.0 / C.WINDOW_MONTHS)
        bits.append(f"They produce roughly {ann:,} indexed papers/yr — a lot of figures to get right.")
    if inst["biorender_mentions"]:
        bits.append(f"They already acknowledge BioRender in ~{inst['biorender_mentions']:,} papers "
                    f"(self-serve users you can upsell), ")
    else:
        bits.append("We found no BioRender acknowledgements from them — likely net-new. ")
    if inst["funded"]:
        bits.append(f"Funded work is present ({', '.join(inst['grant_agencies'][:3])}"
                    f"{'…' if len(inst['grant_agencies']) > 3 else ''}), so there is budget to spend.")
    play, why = inst["play"], inst["play_why"]
    bits.append(f"Recommended play: {play} — {why}")
    return " ".join(bits)


# --------------------------------------------------------------------------
# ROI sample (starting numbers; the web calculator edits these live)
# --------------------------------------------------------------------------
def roi_sample(inst):
    e = {k: v["value"] for k, v in C.ECONOMICS.items()}
    ann_papers = round((inst["pub_volume"] or 0) * 12.0 / C.WINDOW_MONTHS)
    figures_yr = ann_papers * e["figures_per_paper"]
    inhouse = figures_yr * e["inhouse_redraw_hours_per_figure"] * e["loaded_hourly_cost_usd"]
    fullserve = figures_yr * e["fullserve_fee_per_figure_usd"]
    ann_corrections = inst["n_corrections"] * 12.0 / C.WINDOW_MONTHS
    correction_cost = ann_corrections * e["correction_soft_cost_usd"]
    return {
        "annual_papers": ann_papers,
        "figures_per_year": figures_yr,
        "inhouse_cost_usd": round(inhouse),
        "fullserve_cost_usd": round(fullserve),
        "annual_correction_cost_usd": round(correction_cost),
        "assumptions": e,
    }


# --------------------------------------------------------------------------
# main build
# --------------------------------------------------------------------------
def main():
    corrections = load("corrections.json")
    geo = load("geocode.json")
    enrich = load("enrich.json")

    # group corrections by institution
    grouped = defaultdict(list)
    unattributed = 0
    for c in corrections:
        aff = c.get("affiliation") or (c.get("author_affiliations") or [None])[0]
        inst = geo.get(aff) if aff else None
        if not (inst and inst.get("ror_id") and inst.get("lat") is not None):
            unattributed += 1
            continue
        grouped[inst["ror_id"]].append((inst, c))

    institutions = []
    for ror_id, items in grouped.items():
        meta = items[0][0]
        corrs = [c for _, c in items]
        corrs.sort(key=lambda c: c.get("date") or "", reverse=True)
        n = len(corrs)
        n_fig = sum(1 for c in corrs if c.get("figure_measured"))
        agencies = sorted({a for c in corrs for a in (c.get("grant_agencies") or [])})
        recency = min(days_since(c.get("date")) for c in corrs)
        latest = corrs[0]
        enr = enrich.get(ror_id, {})
        pub_volume = int(enr.get("pub_volume") or 0)
        br = int(enr.get("biorender_mentions") or 0)
        served_ratio = br / max(pub_volume, 1)

        inst = {
            "ror_id": ror_id,
            "name": meta["name"],
            "city": meta.get("city"),
            "country": meta.get("country"),
            "country_code": meta.get("country_code"),
            "lat": meta.get("lat"),
            "lng": meta.get("lng"),
            "segment": segment_of(meta.get("types")),
            "n_corrections": n,
            "n_figure": n_fig,
            "figure_share": round(n_fig / n, 3) if n else 0.0,
            "grant_agencies": agencies,
            "funded": bool(agencies),
            "recency_days": recency,
            "recency_human": human_ago(recency),
            "latest_journal": latest.get("journal"),
            "pub_volume": pub_volume,
            "biorender_mentions": br,
            "served_ratio": round(served_ratio, 4),
            "corrections": [
                {"title": c.get("title"), "journal": c.get("journal"),
                 "date": c.get("date"), "doi": c.get("doi"),
                 "figure_measured": c.get("figure_measured"),
                 "open_access": c.get("is_open_access")}
                for c in corrs[:15]
            ],
        }
        institutions.append(inst)

    if not institutions:
        raise SystemExit("No institutions produced — check caches (geocode may be empty).")

    # ---- transparent signals -> percentile ranks -------------------------
    recency_raw = [1.0 / (1 + i["recency_days"]) for i in institutions]
    volume_raw = [i["n_corrections"] for i in institutions]
    figure_raw = [i["figure_share"] for i in institutions]
    funding_raw = [len(i["grant_agencies"]) for i in institutions]
    pub_raw = [i["pub_volume"] for i in institutions]
    notserved_raw = [1.0 - i["served_ratio"] for i in institutions]

    pr = {
        "trigger_recency": percentile_ranks(recency_raw),
        "correction_volume": percentile_ranks(volume_raw),
        "figure_relevance": percentile_ranks(figure_raw),
        "funding": percentile_ranks(funding_raw),
        "publication_volume": percentile_ranks(pub_raw),
        "not_served": percentile_ranks(notserved_raw),
    }

    for idx, inst in enumerate(institutions):
        signals = {k: pr[k][idx] for k in C.WEIGHTS}
        inst["signals"] = {k: round(v, 1) for k, v in signals.items()}
        inst["not_served_raw"] = round(notserved_raw[idx], 4)
        inst["opportunity"] = round(sum(C.WEIGHTS[k] * signals[k] for k in C.WEIGHTS), 1)

    # final fit = percentile of the blended opportunity score (even spread)
    fit = percentile_ranks([i["opportunity"] for i in institutions])
    for idx, inst in enumerate(institutions):
        inst["fit"] = fit[idx]
        inst["tier"] = next(t["name"] for t in C.TIERS if inst["fit"] >= t["min"])
        inst["play"], inst["play_why"] = recommend_play(inst)
        inst["pitch"] = write_pitch(inst)
        inst["roi"] = roi_sample(inst)

    institutions.sort(key=lambda i: i["fit"], reverse=True)
    for rank, inst in enumerate(institutions, 1):
        inst["rank"] = rank

    # ---- write outputs ----------------------------------------------------
    os.makedirs(C.DATA_DIR, exist_ok=True)

    with open(os.path.join(C.DATA_DIR, "institutions.json"), "w", encoding="utf-8") as f:
        json.dump(institutions, f, ensure_ascii=False)

    tier_counts = {t["name"]: sum(1 for i in institutions if i["tier"] == t["name"]) for t in C.TIERS}
    countries = sorted({i["country"] for i in institutions if i.get("country")})
    summary = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "window": {"start": C.WINDOW_START, "end": C.WINDOW_END, "months": C.WINDOW_MONTHS},
        "totals": {
            "institutions": len(institutions),
            "corrections_considered": len(corrections),
            "corrections_attributed": len(corrections) - unattributed,
            "corrections_unattributed": unattributed,
            "countries": len(countries),
            "figure_measured": sum(i["n_figure"] for i in institutions),
        },
        "tiers": [{"name": t["name"], "min_fit": t["min"], "blurb": t["blurb"],
                   "count": tier_counts[t["name"]]} for t in C.TIERS],
        "weights": C.WEIGHTS,
        "segments": C.SEGMENTS,
        "economics": C.ECONOMICS,
        "sources": C.SOURCES,
        "signal_labels": {
            "trigger_recency": "How fresh their most recent correction is",
            "correction_volume": "How many recent figure/visual corrections",
            "figure_relevance": "Share of corrections confirmed about a figure",
            "funding": "Funded work present (budget to spend)",
            "publication_volume": "How many papers/figures they produce",
            "not_served": "How little they already use BioRender (net-new upside)",
        },
        "methodology": (
            "Each institution's signals are converted to a percentile rank across all "
            "institutions, blended with the weights above into a 0-100 opportunity score, "
            "and tiered Hot/Warm/Cold. Every figure traces to a public correction record "
            "(Europe PMC), a geolocation (ROR), or an editable assumption (see economics). "
            "The figure-relevance signal is MEASURED where a correction's indexed text "
            "mentions a figure/schematic/diagram and ESTIMATED (0) otherwise. Corrections "
            "without a usable affiliation are counted but not attributed to an institution."
        ),
        "honest_limits": [
            "A correction is NOT fraud — language is kept to 'recently corrected a figure'.",
            f"{unattributed} of {len(corrections)} corrections lacked a usable affiliation and are unattributed.",
            "Figure-relevance is metadata-only; it does not confirm the correction was visual.",
            "Publication volume & BioRender usage are enriched only for the busiest institutions.",
            "Funding is presence-of-grant, not dollar amounts (NIH RePORTER $ is a planned upgrade).",
        ],
    }
    with open(os.path.join(C.DATA_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    with open(os.path.join(C.DATA_DIR, "leads.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "institution", "city", "country", "segment", "fit", "tier",
                    "corrections", "figure_corrections", "recency_days", "pub_volume",
                    "biorender_mentions", "grant_agencies", "play", "latest_journal", "ror_id"])
        for i in institutions:
            w.writerow([i["rank"], i["name"], i.get("city", ""), i.get("country", ""),
                        i["segment"], i["fit"], i["tier"], i["n_corrections"], i["n_figure"],
                        i["recency_days"], i["pub_volume"], i["biorender_mentions"],
                        "; ".join(i["grant_agencies"]), i["play"], i.get("latest_journal", ""),
                        i["ror_id"]])

    print(f"Built {len(institutions)} institutions "
          f"({tier_counts}) across {len(countries)} countries.")
    print(f"  wrote {C.DATA_DIR}/institutions.json, summary.json, leads.csv")
    print(f"  top lead: {institutions[0]['name']} (fit {institutions[0]['fit']}, {institutions[0]['tier']})")


if __name__ == "__main__":
    main()
