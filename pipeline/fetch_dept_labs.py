"""Lab concentration: how many labs produce a department's BioRender papers.

For every department listed as "on BioRender" for an org (dept_texture.beachhead
in web/data/institutions.json), pull that org's BioRender-crediting papers in that
subfield over the last 12 months (same window as the seat counts) and group them
by the org's senior author on each paper. That senior author stands in for a lab:

  the org's last author if it has one (the usual lab-head position in biology
  and medicine), else its corresponding author, else its first author.

A paper where the org only has middle authors is counted separately as
"co-author only" and belongs to no lab here.

If a handful of labs produce most of a department's BioRender papers, adoption
stopped at the lab door (a spread problem); if they are spread over many labs,
it is department-wide.

Page-based paging only (cursor paging returns 401 through the proxy).
Resumable: cache/dept_labs.json keyed by ror_id.
"""
import os
import sys
import json
import threading
import datetime as _dt
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402
import rollup                                          # noqa: E402
import fetch_field_wins as F                           # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "dept_labs.json")
INST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "data", "institutions.json")
PER, MAX_PAGES = 200, 5          # up to 1,000 BioRender papers per org x department
ALL_PAGES = 50                   # up to 10,000 papers of any kind (page-based ceiling)
WIN12 = (_dt.date.today() - _dt.timedelta(days=int(12 * 30.4))).isoformat()


def _senior(mine):
    """The org's senior author on a paper, or None if it only has middle authors."""
    for test in (lambda a: a.get("author_position") == "last",
                 lambda a: a.get("is_corresponding"),
                 lambda a: a.get("author_position") == "first"):
        hit = next((a for a in mine if test(a)), None)
        if hit:
            return hit
    return None


def _labs(ror, sid, extra, max_pages):
    """Group the org's papers in one subfield by its senior author."""
    filt = ("authorships.institutions.ror:%s,primary_topic.subfield.id:%s,"
            "from_publication_date:%s,%s" % (rollup.q(ror), sid, WIN12, extra))
    mem = rollup.members(ror)
    labs, names = Counter(), {}
    papers = co_only = total = 0
    for page in range(1, max_pages + 1):
        r = F._get("/works", {"filter": filt, "per-page": PER, "page": page,
                              "select": "id,authorships"})
        total = (r.get("meta") or {}).get("count") or 0
        res = r.get("results") or []
        for w in res:
            auths = w.get("authorships") or []
            mine = [a for a in auths if any(x.get("ror") in mem for x in (a.get("institutions") or []))]
            if not mine:
                continue
            papers += 1
            s = _senior(mine)
            au = (s or {}).get("author") or {}
            if not au.get("id"):
                co_only += 1
                continue
            labs[au["id"]] += 1
            names[au["id"]] = au.get("display_name")
        if len(res) < PER:
            break
    return labs, names, papers, co_only, total > PER * max_pages


def dept_labs(ror, sid):
    # Every paper in the department: how many labs are there at all?
    all_labs, _, all_papers, _, all_capped = _labs(ror, sid, rollup.field(ror, "concepts.id:" + F.BIOMED), ALL_PAGES)
    # The ones crediting BioRender: how many of those labs led one?
    labs, names, papers, co_only, capped = _labs(ror, sid, "fulltext.search:biorender", MAX_PAGES)
    led = papers - co_only
    top = labs.most_common(3)
    return {
        "labs_all": len(all_labs),             # distinct senior authors here, any paper, 12 mo
        "papers_all": all_papers,
        "papers": papers,                      # BioRender-crediting papers, 12 mo
        "led": led,                            # of those, papers with a senior author here
        "co_only": co_only,                    # org has only middle authors
        "labs": len(labs),                     # distinct senior authors here
        "top3_papers": sum(n for _, n in top),
        "top": [{"name": names.get(a), "papers": n} for a, n in top],
        "capped": bool(capped or all_capped),
    }


def main():
    only = sys.argv[1:]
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
        ror = i.get("ror_id")
        if only and not any(o.lower() in (i.get("name") or "").lower() for o in only):
            continue
        beach = (((i.get("texture") or {}).get("dept_texture") or {}).get("beachhead")) or []
        names = [b["name"] for b in beach if b.get("name") in idmap and (b.get("br") or 0) > 0]
        if ror and names and (only or ror not in cache):
            todo.append((ror, i.get("name", ""), names, i.get("opportunity_size_usd") or 0))
    todo.sort(key=lambda t: -t[3])
    print("orgs to scrape: %d (cached: %d)" % (len(todo), len(cache)), flush=True)
    lock, state = threading.Lock(), {"n": 0}

    def save():
        tmp = CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, CACHE)

    def work(t):
        ror, name, names, _ = t
        try:
            rec = {nm: dept_labs(ror, idmap[nm]) for nm in names}
            with lock:
                cache[ror] = rec
                state["n"] += 1
                if state["n"] % 20 == 0 or state["n"] == len(todo):
                    save()
                    print("[%d/%d] %s" % (state["n"], len(todo), name[:40]), flush=True)
        except Exception as e:                          # noqa: BLE001
            print("%s - ERROR %s" % (name[:40], e), flush=True)

    with ThreadPoolExecutor(max_workers=5) as ex:
        list(ex.map(work, todo))
    save()
    print("DONE - %d orgs" % len(cache), flush=True)


if __name__ == "__main__":
    main()
