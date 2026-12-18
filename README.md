# BioRender Demand Mapper — "Visual Bottleneck Radar"

A map-based **lead finder** for BioRender's go-to-market / Full-Serve team. It
turns free public research data into an interactive world map where every
organization with a recent **"visual bottleneck"** — a moment where they clearly
needed better figures — is **colour-scored** for how good a Full-Serve
opportunity it is, with an auto-written outreach pitch, an **estimated deal
size**, and an editable ROI calculator for each.

Ported from the Toronto "Open Practice" tool's architecture, with the same rule:

> **No black box.** Every number on screen traces to either a real, dated,
> public data source, or an assumption written down in the open that you can
> edit. Nothing is a mysterious "AI score."

---

## The radar — four public "visual bottleneck" triggers

| Layer | What it means | Source |
|---|---|---|
| **Figure corrections** | A published figure/visual correction or erratum | Europe PMC |
| **Preprints** | A just-posted bioRxiv/medRxiv preprint → the **earliest** demand signal: a figure / graphical abstract is needed within weeks, before any journal, correction or patent. Attributed to the corresponding-author institution the API prints on every record. | bioRxiv / medRxiv API |
| **Retractions** | A retraction (stronger, more sensitive trigger) | Crossref / Retraction Watch |
| **In-press papers** | A just-accepted paper → a live 7–14 day window to deliver a graphical abstract / cover art | Crossref (`from-accepted-date`) |
| **Patent drawings** | A biotech (TC 1600) application that filed corrected/replacement drawings — a **37 CFR 1.84** fix window | USPTO Open Data Portal |

Plus scoring factors layered on top of the triggers:

| Factor | What it means | Source |
|---|---|---|
| **Complex-modality fit** | A trigger whose title is about a high-complexity modality — **bispecifics/multispecifics, ADCs, CRISPR/base editors, CAR-T/cell therapy, PROTACs/radiopharmaceuticals**. These are the structural **demand > supply** gaps (per BioRender/BCG): off-the-shelf icons fail, so bespoke Full-Serve figures are most needed. | Trigger titles (Europe PMC / Crossref / USPTO) matched against `config.MODALITY_TERMS` |
| **Clinical pipeline (demand momentum)** | Complex-modality **clinical trials** credited to their lead sponsor. An org launching these **now** is where bespoke-figure demand is heading — and a sponsor with a live pipeline but *no* publishing/patent trigger yet still enters the map as a **"rising demand"** lead (this is how growing **companies** surface). Also feeds the budget score. | ClinicalTrials.gov (v2 API), via `config.CT_MODALITY_QUERIES` |
| **Budget / ability to pay** | A single 0–1 "can they fund done-for-you figures?" score that works for **companies and non-US orgs too** — it blends NIH grant $, **EU (Horizon/ERC) funding**, **SEC-reported R&D $**, publication scale, patent activity, and clinical-trial count, so a well-funded biotech with zero NIH dollars still surfaces as a high-value target. | NIH RePORTER + CORDIS + SEC EDGAR + Europe PMC + USPTO + ClinicalTrials.gov, via `config.BUDGET_MODEL` |
| **NIH funding $** | Recent grant dollars specifically (US academic ability to pay). | NIH RePORTER |
| **EU funding $ (non-US)** | NIH is US-only, so every European org would score zero on funding. **CORDIS** gives them a real signal: summed **Horizon Europe / ERC EC contribution** per organisation (an open, dated EU dataset), matched by exact normalised name — the non-US counterpart to NIH. | European Commission / CORDIS (`cordis-HORIZONprojects`) |
| **SEC R&D $ & capital raised** | For US-listed public biotech/pharma: their **10-K R&D spend** (direct budget evidence, not a proxy) and a recent **equity raise** (budget now, spend coming → "recently raised" flag). | SEC EDGAR XBRL frames API |

Plus enrichment per organization (top ~1,000 orgs by trigger activity):
- **Europe PMC** — publication volume (deal size) + existing BioRender usage. Each lead is tagged an explicit **sales motion**: **net-new** (no BioRender acknowledgements in their recent papers), **upsell – light**, or **upsell – established** (BioRender already in ≥3% of their output → Full-Serve + team-seat expansion).
- **Per-modality upsell breakdown** — for an account that *already* uses BioRender (e.g. a top-pharma or top-university team), net-new is the wrong story; the play is **Full-Serve on their hardest visuals**. So each org also carries a `modality_demand` table: per high-complexity modality (CAR-T, ADCs, bispecifics, CRISPR, PROTACs/radiopharma), **where they already had a published visual error** (figure corrections / retractions whose title touches that modality) and **where they're investing** (in-press papers, patent-drawing fixes, complex-modality clinical trials). Joined in the UI to the **map-wide figure demand** for that modality — complex visuals with no usable off-the-shelf icons, so ~100% is bespoke Full-Serve territory. The CSV carries each lead's `top_upsell_modality`.
- **Cross-customer grant intelligence** — for each of an account's own complex modalities, the biggest recent **NIH awards won by _other_ orgs** in that same modality, labelled with the specific program (activity code · funding institute, e.g. `U01 · NIAID`, `SBIR/STTR (R44) · NCI`). The funding space is fragmented, so "labs like yours are landing these exact awards" is a differentiated conversation-opener and proof peers are investing where off-the-shelf icons fail. Queried once **per modality** (a handful of NIH RePORTER calls, not per-org), deduped to the top award per winning org. Source: NIH RePORTER.
- **Corresponding-author contact** — the name + email the authors printed in each corrected paper, so a rep can reach the actual person behind the trigger (public publication metadata, with the source DOI)
- **ROR** — canonical institution identity + lat/long for the map

### Accelerating (momentum)
Every signal also carries an **"accelerating" flag**: we compare the last 12
months' per-month rate with the prior period's, and mark a signal that is
speeding up (or brand-new). Not just *"they have corrections"* but *"their
correction rate is climbing"* — the thing a target is least likely to see
coming. It's a display flag; it doesn't change the score.

### Recency bias
The window is wide (36 months) so the **whole candidate universe** surfaces, but
each layer signal is **recency-decayed** (a ~9-month half-life), so an
organization whose pain is freshest ranks highest — those buyers have the
highest intent and willingness to pay.

### Opportunity sizing
Each organization gets an estimated **annual deal value** for **Full-Serve figure
work** (done-for-you illustration only — subscription seats are deliberately left
out of the headline so it stays scoped to high-margin work). It's the larger of
two honest bases, and the drawer always says which one it used:
- **Capture** — **figures/yr × a capture rate × per-figure fee**. The capture rate
  (default **2%**, editable in `config.ECONOMICS`) is the realistic share of a
  paper-driven org's output that would actually go to done-for-you figures.
- **Trigger floor** — for a low-paper-volume account (most companies), the deal is
  floored at **one figure-set per public record it has triggered** (records × 6
  figures × fee), so a correction/patent/trial-only lead still carries real value.

Whichever wins, the drawer's sub-numbers all reconcile to the headline (**billable
figures × fee = the hero $**, verified across the map), and the three production
paths (by hand / BioRender tools / Full-Serve) are costed off that same figure
count. No black box. The header shows a live **total mapped opportunity** across
everything in view.

### Demand &gt; supply (the thesis, as a number)
The whole case for BioRender is a structural **demand &gt; supply** gap: figure
demand grows every year while the trained medical-illustrator workforce is tiny
and roughly flat (~50–95 new certified illustrators graduate a year in North
America). We make that a real, editable number (`config.SUPPLY`): the annual
figure load of every org on the map vs. what the specialist workforce can
physically produce. Each lead also shows how many **illustrator-years** its own
figure load would need — the reason to self-serve or outsource. The gap is
surfaced in the methodology panel, and it's **widening**: a share of mapped orgs
show *accelerating* demand while graduate supply stays flat.

---

## The shape

```
  [ Python pipeline ]  --writes-->  [ small static data files ]  --read by-->  [ one web page ]
   (runs offline, now and then)      (web/data/*.json + leads.csv)             (a map, no backend)
```

No server, no database. The pipeline does the slow work once (download, geocode,
score); the web page just reads the pre-computed files. Host it on GitHub Pages,
any static host, or open the self-contained `standalone.html` by double-click.

---

## The backend — `pipeline/`

| File | What it does |
|---|---|
| `config.py` | **The single control panel.** Sources, the figure vocabulary, the USPTO art units + drawing-objection event codes, scoring weights, the recency half-life, tier cut-offs, and every editable economic assumption (incl. real BioRender pricing) with a plain-English "basis". |
| `geo.py` | Dependency-free map maths (haversine, centroid, bounding box, point-in-polygon). |
| `fetch_sources.py` | **The downloader.** Modular layers (corrections, retractions, in-press, patents, preprints) + ROR geocoding + enrichment (pub volume, BioRender usage, NIH $). Everything cached in `pipeline/cache/`; the USPTO scan is throttled and **resumable**. |
| `enrich_contacts.py` | **The contact harvester.** Re-reads the correction / retraction / in-press (and, with `--with-preprints`, preprint) DOIs and pulls the **ranked contact list** for each paper from Europe PMC — the corresponding author, the senior (last = PI) and lead (first) author, with the public emails the authors themselves printed. Its `--coaff` mode makes a second pass over the error DOIs and records the **company affiliation strings** printed on any co-author, for commercial provenance (below). Cached in `cache/contacts_by_doi.json` / `cache/coaff_by_doi.json`; batched, resumable, time-boxed. Nothing invented. |
| `build.py` | **The brain.** Groups triggers by organization, applies the recency decay, turns each signal into a **percentile rank** (deal size included), blends them into a 0–100 opportunity score + Hot/Warm/Cold tier, aggregates a per-org ranked contact list, matches co-authored error papers to the companies on them (**provenance**), and computes the Full-Serve opportunity size. |
| `build_web.py` | **The packager.** Produces `index.html` (reads `data/`) and `standalone.html` (data embedded, Leaflet inlined, double-clickable). |

### API keys
Only the **USPTO** layer needs a key — a free one from the
[USPTO Open Data Portal](https://data.uspto.gov/) (API key management), sent as
the `X-API-KEY` header. All other sources are open and keyless. If no USPTO key
is present, the pipeline simply skips the patent layer and still builds.

---

## The frontend — `web/app.html`

One file: plain HTML + CSS + vanilla JS + [Leaflet](https://leafletjs.com/).
A full-bleed world map with frosted-glass panels. The whole tool scores **one
thing — the Full-Serve (done-for-you illustration) opportunity** — so the copy
stays on that, with no net-new-vs-upsell framing.

- **Map (default):** every flagged account, worldwide. Dot **colour = demand
  score**, dot **size = Full-Serve deal size**. A region scope sits at the top of
  the left rail (scopes the map + the peer stats), and demand-signal brackets
  below re-rank the map live.
- **Right drawer (per account) — demand-first, "why now":** a one-line timing
  hook; **the bottleneck** (the real, dated public records, each with a *"top X%
  of all orgs"* distribution percentile, the most recent shown inline with DOIs);
  for a company, **papers their own scientists co-authored that needed fixing**
  (provenance — error records file under the academic corresponding author, so
  this is a company's one piece of direct, dated error evidence, with the printed
  affiliation shown to verify); a **per-modality** breakdown of where they've
  already had a visual error and where they're investing; **field risk — "get
  ahead of it"** (how often figures in the fields they're investing in have
  already needed fixing map-wide, even when *they* haven't slipped yet); **their
  figure workload → Full-Serve $**, with a three-way time comparison (by hand vs
  BioRender tools vs Full-Serve) and every sub-number reconciled to the headline;
  a small ability-to-pay block; a peer-segment profile (every metric explained on
  hover); the **grants peers are winning** in their own modalities; and a **ranked
  contact list** — corresponding author and senior (PI) first — harvested from
  their own flagged papers.
- **Commercial / Academic lens** (top of the rail): one tap re-ranks every demand
  score *within* the chosen cohort, so biotech/pharma accounts rank among their
  peers instead of being flattened by the academic long tail.
- **Data tab:** an Excel-style sortable table of every account and every pulled
  signal, with the **scoring equation** shown in full.
- **ⓘ Sources** modal: every source, the methodology, the honest limits, weights.
- Per-view **CSV export**, dark & light themes, saved map state.

---

## Running it

```bash
cd pipeline
python3 fetch_sources.py                 # downloads public data into cache/ (batches ~30-60 min; cached after)
python3 enrich_contacts.py --with-preprints  # ranked contacts per paper from Europe PMC (resumable; optional)
python3 enrich_contacts.py --coaff           # company co-affiliations on error papers → provenance (resumable; optional)
python3 build.py                         # scores everything, writes web/data/*
python3 build_web.py                     # packages web/index.html + web/standalone.html
```

Then serve the `web/` folder (`python3 -m http.server -d web`) or open
`web/standalone.html`. No Python packages required — standard library only.

---

## Honest limits (v1)

- A correction/retraction is **not** fraud — language stays at "recently
  corrected a figure," linking the public record. This is sales intelligence
  from public records, meant to stay internal to the GTM team.
- Figure-relevance is **metadata-only** — it flags corrections whose indexed
  text mentions a figure/schematic/diagram; it doesn't confirm the correction
  was visual.
- The USPTO "drawing objection" is inferred from file-wrapper events
  (corrected/replacement drawings), not the full 37 CFR 1.84 office-action text.
- In-press papers are attributed only where Crossref carries a first-author
  affiliation. **NIH covers US institutions only**; non-US orgs get an EU signal
  from **CORDIS** (Horizon/ERC), matched by exact normalised name — so EU orgs
  under native-language legal names can be missed (an undercount, never an
  overcount), euros are converted at a fixed editable rate (not live FX), and
  national funders (DFG, UKRI, CIHR, Wellcome) are not yet covered.
- **SEC** R&D $ / capital-raised cover US-listed public companies only, matched by
  exact name — treat the ticker as the check against a name collision.
- The **demand &gt; supply gap** counts only orgs on this map and assumes every
  active illustrator works full-time on figures — so it *understates* demand and
  *overstates* supply; the real gap is larger. All of `config.SUPPLY` is editable.
- **Modality fit is title-based** — it flags a trigger when the indexed title
  mentions a complex modality; it doesn't read the full text. Every match is
  shown as evidence so you can sanity-check it.
- **Budget is a proxy** for non-NIH orgs (publication + patent + clinical-trial
  scale stand in for R&D spend); it's a ranking signal, not an accounting figure.
  Caps/weights are editable in `config.BUDGET_MODEL`.
- **Clinical pipeline** credits a trial to its **lead sponsor only** (not
  collaborators), and a planned/future start date counts as current demand
  (never weighted above a trial already running). **Rising-demand** orgs
  (a live complex-modality pipeline but no publishing/patent trigger yet) are a
  forward-looking lead, not a measured visual bottleneck — they're flagged as such.
  A sponsor is matched to an organisation by its **whole name**, not a shared
  word: ROR will offer "Song Biotechnologies" for the sponsor "Beijing Biotech"
  with a 0.91 score, so the name itself must agree (legal suffixes, brackets and
  filler words like *biotech / pharma / group* aside). A trial whose sponsor has
  no such match stays **unattributed** rather than landing on the wrong account —
  so small companies ROR doesn't list simply don't appear. `test_sponsor_match.py`
  holds the examples.
- **Cross-customer grant intelligence** is title-matched NIH awards only (US,
  English title keywords per modality), deduped to one award per org — so it's a
  curated "what peers are winning" sample, not a complete funding ledger; non-NIH
  and non-US grants aren't shown. The program label is parsed from the NIH
  application id (activity code + institute); a few ids that don't parse show as a
  generic "NIH award".
- **Contacts** are the corresponding, senior (last = PI) and lead (first) authors
  printed in an account's own correction / retraction / in-press records (Europe
  PMC), ranked toward the figure-budget owner. Role is inferred from **authorship
  position** (a standard convention), not a verified job title; emails are the
  public addresses the authors themselves printed. Preprint-only accounts show
  fewer machine-readable names, so the drawer points to the source papers.
- **Scope is complex drug/biologic science** (ADCs, CAR-T, bispecifics, CRISPR,
  PROTACs/radiopharma) — the modalities where stock icons fail. **Medical devices,
  diagnostics and surgical fields are not a tracked modality**, so a device-heavy
  org is scored only on its footprint in these modalities.
- Economic figures are **editable** — swap in BioRender's real rate card.


## Named people per department (added)

What BioRender cannot see in its own data: who is next door and has never used it.

- `pipeline/fetch_dept_people.py` reads the public author lists (OpenAlex, last 12 months) for each account's
  low-use departments. It names the people who never credited BioRender, flags who runs a lab, and
  separates papers led at the account from papers where a co-author elsewhere made the figure.
- `pipeline/fetch_people_emails.py` adds an email only when PubMed prints it next to that author and it
  matches their name.
- `pipeline/people.py` runs inside `build.py`. It writes one small file per account to `web/data/people/`
  (loaded when the account is opened) and the site-wide findings shown under "What's new here".

Run order: `fetch_dept_people.py`, `fetch_people_emails.py`, `build.py`, `build_web.py`.

## Pharma growth layers (added)

Three ways to grow inside a pharma account that do not depend on its staff publishing papers.

- `pipeline/fetch_pharma_growth.py` writes `cache/pharma_growth.json` for the 45 rolled-up pharma parents:
  papers and BioRender credits per site (OpenAlex), every active trial by disease area with result dates
  (ClinicalTrials.gov), and named inventors on US patent filings from the last 3 years (USPTO), with a
  30-person random sample checked for papers.
- `build.py` attaches it as `growth` on each company. The panel shows it under "Site by site",
  "Trial pipeline" and "Patent inventors".

Run: `fetch_pharma_growth.py`, then `build.py`, `build_web.py`.

## Ask the data — chat window (added)

The **✦ Ask the data** button in the header opens a chat window for talking to
the dataset in plain English ("who should I call this week?", "build a call
plan for Pfizer", "make me a spreadsheet of lab heads with emails").

- **No setup for visitors.** Questions go through the shared relay (see
  below), so nobody enters a key and there is no settings button. If
  `CHAT_RELAY_URL` in `web/app.html` is emptied, the chat falls back to asking
  each person for their own Anthropic API key.
- **The model never receives the whole dataset.** It gets a menu of lookups
  that run in the page over the data already loaded (`CHAT_TOOLS` in
  `web/app.html`: `search_accounts`, `count_accounts`, `get_account`,
  `get_people`, `list_just_funded`, `get_dataset_overview`) and only the rows
  it asks for are sent. Answers must come from those rows, and use the site's
  own terms (reasons to call now, lab heads never credited, easy first calls,
  dollars a year).
- **Files.** `make_accounts_file` and `make_people_file` build a CSV in the
  page and show it as a download button under the answer. Every table in an
  answer also has a "Download table" button, and every answer a "Copy" button
  (tables paste into a spreadsheet or an email as tables).
- **Saved chats.** Conversations are kept in the browser's local storage (the
  last 40) under the "Chats" button and the most recent one reopens on the
  next visit. They are not synced between devices.
- **Layout.** On a computer the chat is the standing right-hand panel, open
  from the start. Clicking a target opens its account panel as an extension of
  the target list on the left, against the list's right edge (it opens over
  the chat when the window is too narrow for both). Drag the chat's left edge
  to change its width; the arrow button switches to a large view. On a phone
  the chat opens full screen from the header button.
- **Model.** Claude Haiku 5.5 (the only one the relay allows).
- **`web/vendor/anthropic-sdk.js`** is the official `@anthropic-ai/sdk`
  (v1.22.0) bundled into one file with esbuild, loaded the first time a
  question is sent. To rebuild it: `npm i @anthropic-ai/sdk esbuild`, write
  `import Anthropic from "@anthropic-ai/sdk"; export default Anthropic;` to
  `e.js`, then `npx esbuild e.js --bundle --minify --format=iife
  --global-name=__AnthropicSDK --platform=browser --outfile=web/vendor/anthropic-sdk.js`.
- **Sharing with people who have no key.** `relay/worker.js` is a Cloudflare
  Worker that holds one Anthropic key (the `ANTHROPIC_API_KEY` secret) and
  forwards chat questions to Anthropic. Its address is set in
  `CHAT_RELAY_URL` in `web/app.html`, so anyone who opens the site can use the
  chat with no setup. The relay only accepts requests from the site's origin
  (`ALLOWED_ORIGINS`), only runs the models in `ALLOWED_MODELS` (Claude Haiku
  5.5 by default), and never sends the key to the browser. It does not count
  spending: cap that with a monthly spend limit on the key's workspace in the
  Claude Console. Setting an `ACCESS_CODE` secret on the Worker makes the chat
  ask each visitor for that code.
- **Logging.** The chat labels each question with `CHAT_TOOL_NAME` and a
  per-conversation id. The relay writes one usage line per request to the
  Worker's logs (tool, tokens, estimated cost) and, when a D1 database is
  bound to it as `CHAT_DB`, saves each question, the lookups asked for, and
  the answer to a `chat_log` table. The chat window tells visitors that
  questions are recorded. `relay/COWORK-HANDOFF.md` has the Cloudflare setup
  steps and the queries for reading the logs. `<worker address>/health` shows
  how the relay is set up without revealing any secret.

- **Views and detail (Dec 2026).** The list opens on **Pharma expansion** (companies with public evidence of BioRender use); **Pharma new logos** and **All accounts** are the other two views. While an account is open the list folds to a ribbon on the left; click it to bring the list back. The account panel keeps the headline facts; **Site by site**, **Trial pipeline**, **Patent inventors** and **All records** open in the chat as instant answers written straight from the data (no AI call, so they are free and are not in the relay log). The chat opens with three questions and has two extra lookups: company sites and trial results, each with a spreadsheet export.
- **Trial results due.** For the companies whose whole pipeline is held, this is every trial they lead with main results due in 12 months. Elsewhere it is complex-science trials from 6 months back to 18 ahead.
- **Every trial result due.** Each large pharma company now carries every trial result due in the next 12 months (1,084 in total, read from ClinicalTrials.gov on 18 Dec 2026), not just the nearest 10. `python3 pipeline/refresh_trials.py` re-reads only this layer without the rest of the build.
- **What each location publishes.** Every company location with 20 or more papers carries the fields and subfields of its papers and the teams named in its affiliation lines (OpenAlex, read 18 Dec 2026). "Laboratory science" is our grouping of OpenAlex fields. Locations with no sign of use have a median 17% laboratory-science papers against 33% for those that credit BioRender; 10 show no sign of use despite being laboratory-science led. `python3 pipeline/refresh_locations.py` re-reads this layer alone.
- **By function (the pharma chain).** For 44 large pharma companies, each paper from the last 12 months is placed by the team named in its authors' affiliation lines: discovery research, translational, clinical development, regulatory and safety, manufacturing, medical affairs, health economics (keyword rules in `fetch_pharma_growth.FUNCTIONS`, read from OpenAlex on 18 Dec 2026). Across them, discovery research credits BioRender on 143 of 3,433 papers and medical affairs on 6 of 1,278. Over half of papers name no team. `python3 pipeline/refresh_functions.py` re-reads this layer alone.
