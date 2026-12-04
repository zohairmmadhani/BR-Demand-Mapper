# BioRender Demand Mapper — "Visual Bottleneck Radar"

A map-based **lead finder** for BioRender's go-to-market / Full-Serve team. It
turns free public research data into an interactive world map where every
institution that recently had a **public figure/visual stumble** (a correction
or erratum) is **colour-scored** for how good a Full-Serve opportunity it is —
with an auto-written outreach pitch and an editable ROI calculator for each.

It is a direct port of the Toronto "Open Practice" tool's architecture, with the
same guiding rule:

> **No black box.** Every number on screen traces to either a real, dated,
> public data source, or an assumption that is written down in the open and that
> the user can edit. Nothing is a mysterious "AI score."

---

## The shape

```
  [ Python pipeline ]  --writes-->  [ small static data files ]  --read by-->  [ one web page ]
   (runs offline, now and then)      (web/data/*.json + leads.csv)             (a map, no backend)
```

There is **no server and no database**. The pipeline does the slow work once
(downloading public data, geocoding, scoring); the web page just reads the
pre-computed files. You can host it on GitHub Pages, any static host, or open
the self-contained `standalone.html` by double-clicking it.

---

## What a "lead" is

| Toronto tool | This tool |
|---|---|
| lead = a neighbourhood to open a practice in | **lead = a research institution to sell to** |
| "need" = unmet patient demand | **"trigger" = a recent figure/visual correction** |
| "retirement pipeline" = timely reason to act | **recency of the correction = a warm reason now** |
| "competition" = nearby clinics | **"already served" = do they already use BioRender** |
| "economics" = funding/capitation | **grant funding + publication volume = can they pay** |
| auto-written pitch + ROI calculator | **outreach pitch + cost-of-a-bungled-figure calculator** |
| Tier A/B/C | **Hot / Warm / Cold** |

---

## The backend — `pipeline/`

| File | What it does |
|---|---|
| `config.py` | **The single control panel.** Data sources (labelled + dated), the figure/visual vocabulary, scoring weights, tier cut-offs, and every editable economic assumption with a plain-English "basis". Change a number here and re-run. |
| `geo.py` | Dependency-free map maths (haversine distance, centroid, bounding box, point-in-polygon). |
| `fetch_sources.py` | **The downloader.** Pulls recent corrections/errata from **Europe PMC**, geocodes each affiliation to a canonical institution via **ROR**, and enriches the busiest institutions with publication volume + existing BioRender-usage counts. Everything is cached in `pipeline/cache/` so re-runs are offline and reproducible. |
| `build.py` | **The brain.** Groups corrections by institution, turns each transparent signal into a **percentile rank**, blends them (weights from config) into a 0–100 opportunity score + Hot/Warm/Cold tier, recommends a Full-Serve "play", auto-writes the pitch, computes a starting ROI, and writes the data files. |
| `build_web.py` | **The packager.** Produces `index.html` (reads `data/`) and `standalone.html` (data embedded, Leaflet inlined, double-clickable). |

### Data sources (all open, no API key)

- **Europe PMC** — correction/erratum notices (the trigger layer), publication
  volume, and BioRender-acknowledgement counts.
- **ROR (Research Organization Registry)** — turns a messy affiliation string
  into a canonical institution with a country, city and lat/long for the map.
- *Planned enrichment (documented in `config.py`, not yet wired):* NIH RePORTER
  for grant **dollar** amounts, and the Retraction Watch database for retractions
  (a stronger trigger than corrections).

---

## The frontend — `web/app.html`

One file: plain HTML + CSS + vanilla JS + [Leaflet](https://leafletjs.com/).
A full-bleed world map with frosted-glass panels floating over it:

- **Left rail — "Target your outreach":** two simple questions (*which trigger
  are you acting on?* and *who are you selling to?*) that re-tilt the ranking
  live, plus a ranked lead list.
- **Right drawer:** the fit score + verdict, the trigger (the actual correction
  notices, each linking to its public DOI), who the institution is, the
  auto-written outreach pitch (copyable), watch-outs, and an **editable ROI
  calculator** (in-house figure cost + correction risk vs. Full-Serve fee).
- **ⓘ Sources** modal: every data source, the methodology, the honest limits,
  and the scoring weights.
- Per-view **CSV export**, draggable legend / layer toggles, dark & light
  themes, and saved map state.

---

## Running it

```bash
cd pipeline
python3 fetch_sources.py   # downloads public data into cache/ (minutes; cached after)
python3 build.py           # scores everything, writes web/data/*
python3 build_web.py       # packages web/index.html + web/standalone.html
```

Then serve the `web/` folder statically (e.g. `python3 -m http.server -d web`)
or open `web/standalone.html` directly.

No Python packages are required — the pipeline uses only the standard library.

---

## Honest limits (v1)

- A **correction is not fraud.** The tool's language is kept to "recently
  corrected a figure" and links the public record as evidence. This is sales
  intelligence from public records, meant to stay internal to the GTM team.
- Figure-relevance is **metadata-only**: a correction is flagged "FIGURE" when
  its indexed text mentions a figure/schematic/diagram. It does not confirm the
  correction was visual — verify before citing.
- Corrections without a usable affiliation are counted but not attributed.
- Publication volume & BioRender usage are enriched only for the busiest
  institutions; funding is presence-of-grant, not dollar amounts.
- Economic figures in the ROI calculator are **editable placeholders** — swap in
  BioRender's real rate card.
