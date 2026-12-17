"""Named people per org x department — the part BioRender's own database cannot show.

BioRender knows who signed up. It cannot see the researcher next door who
publishes every month and has never credited the product. This script names them.

For each account that has department data (web/data/institutions.json):

  1. Pull every paper from the last 12 months that credits BioRender in its full
     text. Split the account's authors on those papers into
       MAKER    - the paper was led here (last or corresponding author is here),
                  so the lab here very likely made the figure.
       BORROWED - the paper was led somewhere else. This person has a BioRender
                  figure in their own paper, but a co-author elsewhere made it.
     Also note where borrowed figures came from, and which outside organisations
     the account's own makers are publishing with (a referral path).

  2. For each department that barely uses BioRender, pull its most recent papers
     and list the people here who never credited BioRender at all: name, ORCID,
     how many papers, how many as lab head, whether they write reviews or have a
     preprint out, their real department line as printed on the paper, and an
     email when the paper itself prints one.

Nothing is invented. Every name, department line and email is copied from the
published record (OpenAlex). Page-based paging only. Resumable: finished orgs are
skipped on a re-run.

  python3 fetch_dept_people.py                # all accounts, biggest first
  python3 fetch_dept_people.py harvard pfizer # only names containing these
"""
import os
import re
import sys
import json
import time
import threading
import datetime as _dt
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402
import rollup                                          # noqa: E402
import fetch_field_wins as F                           # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "dept_people.json")
INST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "data", "institutions.json")
PER = 200
BR_PAGES = 8            # up to 1,600 BioRender-crediting papers per account
DEPT_PAGES = 3          # the 600 most recent papers per department
KEEP_NEVER, KEEP_BORROWED, KEEP_CHAMPS = 15, 10, 8
WIN12 = (_dt.date.today() - _dt.timedelta(days=int(12 * 30.4))).isoformat()
SELECT = ("id,title,doi,ids,publication_date,type,cited_by_count,primary_location,"
          "primary_topic,authorships")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_UNIT = re.compile(r"\b(Department|Dept\.?|Division|Center|Centre|Laboratory|Program|"
                   r"Programme|Unit|Institute)\b", re.I)
_UNIT2 = re.compile(r"\b(School|Faculty|College|Clinic|Hospital)\b", re.I)


def _unit(strings):
    """The real department line as printed on the paper, e.g. 'Department of
    Preventive Medicine'. A department / division / centre wins over a school."""
    for rx in (_UNIT, _UNIT2):
        for s in strings or []:
            for part in re.split(r"[,;]", s or ""):
                part = part.strip()
                if (6 < len(part) <= 80 and rx.search(part) and "@" not in part
                        and part[:1].isupper() and not part.lower().startswith("and ")):
                    return part
    return None


def _email(strings):
    for s in strings or []:
        m = _EMAIL.search(s or "")
        if m:
            return m.group(0).lower().rstrip(".,;)")
    return None


def _paper(w, a=None):
    src = ((w.get("primary_location") or {}).get("source") or {})
    pm = ((w.get("ids") or {}).get("pmid") or "").rstrip("/").split("/")[-1] or None
    p = {"t": (w.get("title") or "")[:150], "d": w.get("publication_date"),
         "doi": w.get("doi"), "v": src.get("display_name"), "pm": pm,
         "ty": w.get("type"), "c": w.get("cited_by_count") or 0}
    if a is not None:
        p["pos"] = a.get("author_position")
        p["corr"] = bool(a.get("is_corresponding"))
    return p


def _pages(filt, max_pages):
    total = 0
    for page in range(1, max_pages + 1):
        r = F._get("/works", {"filter": filt, "per-page": PER, "page": page,
                              "sort": "publication_date:desc", "select": SELECT})
        total = (r.get("meta") or {}).get("count") or total
        res = r.get("results") or []
        for w in res:
            yield w, total
        if len(res) < PER:
            break


def _mine(w, mem):
    return [a for a in (w.get("authorships") or [])
            if any(x.get("ror") in mem for x in (a.get("institutions") or []))]


def scrape_org(ror, expansion, idmap):
    mem = rollup.members(ror)
    base = "authorships.institutions.ror:%s,from_publication_date:%s" % (rollup.q(ror), WIN12)

    # ---- 1. every BioRender-crediting paper: makers vs borrowers --------------
    br = {}                       # author id -> {"led": n, "co": n, "p": paper, ...}
    champs = {}                   # subfield -> {author id -> record}
    sources, exports, exports_co = Counter(), Counter(), Counter()
    n_br = n_led = 0
    for w, _t in _pages(base + ",fulltext.search:biorender", BR_PAGES):
        auths = w.get("authorships") or []
        mine = [a for a in auths if any(x.get("ror") in mem for x in (a.get("institutions") or []))]
        if not mine:
            continue
        n_br += 1
        last = next((a for a in auths if a.get("author_position") == "last"), None)
        led = any(a.get("author_position") == "last" or a.get("is_corresponding") for a in mine)
        sub = (((w.get("primary_topic") or {}).get("subfield") or {}).get("display_name"))
        lead_inst = None
        if last:
            li = (last.get("institutions") or [])
            lead_inst = li[0].get("display_name") if li else None
        if led:
            n_led += 1
            seen = set()
            for a in auths:
                if a in mine:
                    continue
                for x in (a.get("institutions") or []):
                    nm = x.get("display_name")
                    if nm and x.get("ror") not in mem and nm not in seen:
                        seen.add(nm)
                        exports[nm] += 1
                        if x.get("type") == "company":
                            exports_co[nm] += 1
        elif lead_inst:
            sources[lead_inst] += 1
        for a in mine:
            au = a.get("author") or {}
            aid = au.get("id")
            if not aid:
                continue
            rec = br.setdefault(aid, {"led": 0, "co": 0})
            rec["led" if led else "co"] += 1
            if not led and "bp" not in rec:
                bp = _paper(w)
                bp["from"] = lead_inst
                bp["by"] = ((last or {}).get("author") or {}).get("display_name")
                rec["bp"] = bp
            senior = a.get("author_position") == "last" or a.get("is_corresponding")
            if led and senior and sub:
                c = champs.setdefault(sub, {}).setdefault(aid, {
                    "name": au.get("display_name"), "orcid": au.get("orcid"), "n": 0,
                    "unit": _unit(a.get("raw_affiliation_strings")),
                    "email": _email(a.get("raw_affiliation_strings")), "p": _paper(w, a)})
                c["n"] += 1
                if (w.get("cited_by_count") or 0) > c["p"]["c"]:
                    c["p"] = _paper(w, a)
                c["email"] = c["email"] or _email(a.get("raw_affiliation_strings"))

    out_champs = {}
    for sub, d in champs.items():
        rows = sorted(d.values(), key=lambda r: (-r["n"], -r["p"]["c"]))[:KEEP_CHAMPS]
        out_champs[sub] = rows

    # ---- 2. each low-use department: who never credited it --------------------
    depts = {}
    for nm in expansion:
        sid = idmap.get(nm)
        if not sid:
            continue
        filt = base + ",primary_topic.subfield.id:%s,type:article|review|preprint,%s" % (
            sid, rollup.field(ror, "concepts.id:" + F.BIOMED))
        people, works, total = {}, 0, 0
        for w, total in _pages(filt, DEPT_PAGES):
            mine = _mine(w, mem)
            if not mine:
                continue
            works += 1
            for a in mine:
                au = a.get("author") or {}
                aid = au.get("id")
                if not aid:
                    continue
                p = people.get(aid)
                if p is None:
                    p = people[aid] = {"name": au.get("display_name"), "orcid": au.get("orcid"),
                                       "n": 0, "sr": 0, "rev": 0, "pre": 0, "unit": None,
                                       "email": None, "ps": []}
                p["n"] += 1
                if a.get("author_position") == "last" or a.get("is_corresponding"):
                    p["sr"] += 1
                if w.get("type") == "review":
                    p["rev"] += 1
                if w.get("type") == "preprint":
                    p["pre"] += 1
                raw = a.get("raw_affiliation_strings")
                p["unit"] = p["unit"] or _unit(raw)
                p["email"] = p["email"] or _email(raw)
                if len(p["ps"]) < 3:
                    p["ps"].append(_paper(w, a))
        never, borrowed, users = [], [], 0
        units = Counter()
        for aid, p in people.items():
            b = br.get(aid)
            if b and b["led"]:
                users += 1
            elif b:
                p["bp"] = b.get("bp")
                borrowed.append(p)
            else:
                never.append(p)
                if p["unit"]:
                    units[p["unit"]] += 1
        rank = lambda p: (-p["sr"], -p["n"], -p["rev"])            # noqa: E731
        never.sort(key=rank)
        borrowed.sort(key=rank)
        depts[nm] = {"works": works, "total": total, "capped": total > PER * DEPT_PAGES,
                     "people": len(people), "users": users,
                     "never_n": len(never), "borrowed_n": len(borrowed),
                     "heads_never": sum(1 for p in never if p["sr"]),
                     "never": never[:KEEP_NEVER], "borrowed": borrowed[:KEEP_BORROWED],
                     "units": units.most_common(6)}

    return {"x": 2, "br_papers": n_br, "led": n_led, "co": n_br - n_led,
            "makers": sum(1 for v in br.values() if v["led"]),
            "borrowers": sum(1 for v in br.values() if not v["led"]),
            "sources": sources.most_common(8), "exports": exports.most_common(8),
            "exports_co": exports_co.most_common(8),
            "champs": out_champs, "depts": depts}


def main():
    only = [a.lower() for a in sys.argv[1:] if not a.startswith("--")]
    with open(INST, encoding="utf-8") as f:
        d = json.load(f)
    insts = d["institutions"] if isinstance(d, dict) else d
    idmap = F.subfield_id_map()
    cache = {}
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    todo = []
    for i in insts:
        dt = ((i.get("texture") or {}).get("dept_texture") or {})
        exp = [x["name"] for x in (dt.get("expansion") or [])]
        if not exp and not dt.get("beachhead"):
            continue
        if only and not any(q in i["name"].lower() for q in only):
            continue
        if not only and (cache.get(i["ror_id"]) or {}).get("x") == 2:
            continue
        todo.append((i["ror_id"], i["name"], exp, i.get("opportunity_size_usd") or 0))
    todo.sort(key=lambda t: -t[3])
    print("accounts to do: %d (cached %d)" % (len(todo), len(cache)), flush=True)
    lock, t0, st = threading.Lock(), time.time(), {"n": 0, "err": 0}

    def work(o):
        ror, name, exp, _ = o
        try:
            rec = scrape_org(ror, exp, idmap)
            rec["name"] = name
        except Exception as e:                          # noqa: BLE001
            with lock:
                st["err"] += 1
            print("%s - ERROR %s" % (name[:40], e), flush=True)
            return
        with lock:
            cache[ror] = rec
            st["n"] += 1
            if st["n"] % 10 == 0 or st["n"] == len(todo):
                tmp = CACHE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(cache, f, ensure_ascii=False)
                os.replace(tmp, CACHE)
            print("[%d/%d] %s - %d BR papers (%d led here), %d never-users named (%.0fs)"
                  % (st["n"], len(todo), name[:38], rec["br_papers"], rec["led"],
                     sum(len(v["never"]) for v in rec["depts"].values()), time.time() - t0),
                  flush=True)

    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(work, todo))
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE)
    print("DONE - %d accounts, %d errors" % (len(cache), st["err"]), flush=True)


if __name__ == "__main__":
    main()
