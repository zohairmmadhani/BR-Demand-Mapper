"""Turns cache/dept_people.json (+ cache/pubmed_emails.json) into what the site shows.

  attach(institutions)  -> adds a small `people` summary to each account, writes the
                           full named lists to web/data/people/<id>.json (loaded only
                           when an account is opened), and returns site-wide findings.

Emails are kept only when they look like they belong to that person (see
fetch_people_emails.email_fits). Nothing is guessed.
"""
import os
import json
from collections import Counter

import config as C
from fetch_people_emails import email_fits, surname_key

OUT_DIR = os.path.join(C.DATA_DIR, "people")
KEEP_NEVER, KEEP_BORROWED, KEEP_CHAMPS = 12, 8, 6


def _load(name):
    p = os.path.join(C.CACHE_DIR, name)
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _short(ror):
    return (ror or "").rstrip("/").split("/")[-1]


def _email(p, papers, pm):
    if email_fits(p.get("email"), p.get("name")):
        return p["email"]
    key = surname_key(p.get("name"))
    for x in papers:
        e = (pm.get(x.get("pm") or "") or {}).get(key)
        if e and email_fits(e, p.get("name")):
            return e
    return None


def _clean(d):
    return {k: v for k, v in d.items() if v not in (None, "", 0, False, [])}


def _team(u):
    """Keep real team names; drop site names like 'Lilly Corporate Center'."""
    import re
    if re.search(r"Ltd|K\.K\.|\d|Innovation Center|Corporate Center|Center Americas|Genetics Center", u):
        return False
    return bool(re.search(r"Department|Dept|Division|Affairs|Evidence|Clinical|Development|Medical", u))


def _orcid(o):
    return (o or "").rstrip("/").split("/")[-1] or None


def _person(p, pm):
    ps = p.get("ps") or []
    x = ps[0] if ps else {}
    out = {"n": p.get("name"), "o": _orcid(p.get("orcid")), "u": p.get("unit"),
           "e": _email(p, ps, pm), "k": p.get("n"), "s": p.get("sr"), "r": p.get("rev"),
           "p": p.get("pre"), "t": (x.get("t") or "")[:110], "d": x.get("d"),
           "doi": x.get("doi"), "v": x.get("v"), "ty": x.get("ty")}
    bp = p.get("bp")
    if bp:
        out.update({"bt": (bp.get("t") or "")[:110], "bdoi": bp.get("doi"), "bv": bp.get("v"),
                    "bf": bp.get("from"), "bb": bp.get("by"), "bd": bp.get("d")})
    return _clean(out)


def _champ(p, pm):
    x = p.get("p") or {}
    return _clean({"n": p.get("name"), "o": _orcid(p.get("orcid")), "u": p.get("unit"),
                   "e": _email(p, [x], pm), "k": p.get("n"), "t": (x.get("t") or "")[:110],
                   "d": x.get("d"), "doi": x.get("doi"), "v": x.get("v"), "c": x.get("c")})


def attach(institutions):
    people, pm = _load("dept_people.json"), _load("pubmed_emails.json")
    if not people:
        return {}
    os.makedirs(OUT_DIR, exist_ok=True)
    tot = Counter()
    co_led, co_all, ac_led, ac_all = 0, 0, 0, 0
    feeders, partners, pharma_units = Counter(), Counter(), Counter()
    borrowed_share = []
    for i in institutions:
        rec = people.get(i.get("ror_id"))
        if not rec:
            continue
        dt = ((i.get("texture") or {}).get("dept_texture") or {})
        exp_names = [d["name"] for d in (dt.get("expansion") or [])]
        on_names = [d["name"] for d in (dt.get("beachhead") or [])]
        company = (i.get("segment") or "").startswith("Company")
        full = {"depts": {}, "champs": {}}
        summ = {"depts": {}, "champs": {}}
        heads = never = warm = emails = named = 0
        for nm in exp_names:
            d = (rec.get("depts") or {}).get(nm)
            if not d:
                continue
            nv = [_person(p, pm) for p in (d.get("never") or [])[:KEEP_NEVER]]
            bw = [_person(p, pm) for p in (d.get("borrowed") or [])[:KEEP_BORROWED]]
            units = [u for u in (d.get("units") or []) if u[1] >= 2][:5]
            full["depts"][nm] = {"never": nv, "borrowed": bw, "units": units,
                                 "works": d.get("works"), "total": d.get("total"),
                                 "capped": d.get("capped")}
            summ["depts"][nm] = _clean({
                "people": d.get("people"), "users": d.get("users"),
                "never": d.get("never_n"), "warm": d.get("borrowed_n"),
                "heads": d.get("heads_never"), "capped": d.get("capped"),
                "units": [u[0] for u in units[:3]],
                "top": [_clean({"n": p.get("n"), "u": p.get("u"), "k": p.get("k"), "s": p.get("s"),
                                "e": 1 if p.get("e") else 0}) for p in nv[:3]]})
            heads += d.get("heads_never") or 0
            never += d.get("never_n") or 0
            warm += d.get("borrowed_n") or 0
            named += len(nv) + len(bw)
            emails += sum(1 for p in nv + bw if p.get("e"))
            if company:
                for u in (d.get("units") or []):
                    pharma_units[u[0]] += u[1]
        for nm in on_names:
            rows = [_champ(p, pm) for p in ((rec.get("champs") or {}).get(nm) or [])[:KEEP_CHAMPS]]
            if rows:
                full["champs"][nm] = rows
                summ["champs"][nm] = [_clean({"n": p.get("n"), "v": p.get("v"), "c": p.get("c")})
                                      for p in rows[:2]]
                named += len(rows)
                emails += sum(1 for p in rows if p.get("e"))
        flow = _clean({"br": rec.get("br_papers"), "led": rec.get("led"), "co": rec.get("co"),
                       "makers": rec.get("makers"), "borrowers": rec.get("borrowers"),
                       "sources": (rec.get("sources") or [])[:6],
                       "exports": (rec.get("exports") or [])[:6],
                       "exports_co": (rec.get("exports_co") or [])[:6]})
        full["flow"] = flow
        summ["flow"] = _clean({k: flow.get(k) for k in ("br", "led", "co", "makers", "borrowers")})
        summ["flow"]["sources"] = (rec.get("sources") or [])[:4]
        summ["flow"]["exports_co"] = (rec.get("exports_co") or [])[:4]
        summ["flow"] = _clean(summ["flow"])
        summ.update(_clean({"heads": heads, "never": never, "warm": warm, "emails": emails,
                            "named": named, "file": _short(i["ror_id"])}))
        i["people"] = summ
        with open(os.path.join(OUT_DIR, _short(i["ror_id"]) + ".json"), "w", encoding="utf-8") as f:
            json.dump(full, f, ensure_ascii=False, separators=(",", ":"))
        # ---- site-wide findings ----
        tot["accounts"] += 1
        tot["heads"] += heads
        tot["never"] += never
        tot["warm"] += warm
        tot["emails"] += emails
        tot["named"] += named
        br, led = rec.get("br_papers") or 0, rec.get("led") or 0
        if company:
            co_all += br
            co_led += led
            for nm, n in (rec.get("sources") or []):
                feeders[nm] += n
        else:
            ac_all += br
            ac_led += led
            for nm, n in (rec.get("exports_co") or []):
                partners[nm] += n
        if br >= 10:
            borrowed_share.append((br - led) / br)
    borrowed_share.sort()
    med = borrowed_share[len(borrowed_share) // 2] if borrowed_share else None
    return {
        "accounts": tot["accounts"], "heads": tot["heads"], "never": tot["never"],
        "warm": tot["warm"], "emails": tot["emails"], "named": tot["named"],
        "company_br_papers": co_all, "company_led": co_led,
        "academic_br_papers": ac_all, "academic_led": ac_led,
        "median_borrowed_share": med,
        "pharma_feeders": feeders.most_common(12),        # who makes pharma's BioRender figures
        "pharma_partners": partners.most_common(12),      # companies publishing with BioRender labs
        "pharma_units": [u for u in pharma_units.most_common(80) if _team(u[0])][:14],
    }
