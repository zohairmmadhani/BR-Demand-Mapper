"""Each org's OWN BioRender wins, per department it already uses BioRender in.

For every department listed as "on BioRender" for an org (dept_texture.beachhead
in web/data/institutions.json), pull that org's most-cited BioRender-crediting
papers in that subfield, with journal, citations, lead author and funders. These
stand in for the customer case studies BioRender does not publish.

One small OpenAlex call per org x department (sorted by citations, no paging).
Resumable: cache/dept_wins.json keyed by ror_id.
"""
import rollup
import os
import sys
import json
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402
import fetch_field_wins as F                           # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "dept_wins.json")
INST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "data", "institutions.json")
PER_DEPT = 2


def dept_wins(ror, sid):
    filt = ("authorships.institutions.ror:%s,primary_topic.subfield.id:%s,"
            "from_publication_date:%s,fulltext.search:biorender" % (rollup.q(ror), sid, F._window_start()))
    r = F._get("/works", {"filter": filt, "sort": "cited_by_count:desc",
                          "per-page": PER_DEPT, "select": F.WIN_SELECT})
    out = []
    for w in (r.get("results") or []):
        p = F._paper(w)
        p.pop("org", None)
        out.append(p)
    return out


def main():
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
        beach = (((i.get("texture") or {}).get("dept_texture") or {}).get("beachhead")) or []
        names = [b["name"] for b in beach if b.get("name") in idmap and (b.get("br") or 0) > 0]
        if ror and names and ror not in cache:
            todo.append((ror, i.get("name", ""), names, i.get("opportunity_size_usd") or 0))
    todo.sort(key=lambda t: -t[3])
    print("orgs to scrape: %d (cached: %d)" % (len(todo), len(cache)), flush=True)
    lock, state = threading.Lock(), {"n": 0}

    def work(t):
        ror, name, names, _ = t
        try:
            rec = {nm: dept_wins(ror, idmap[nm]) for nm in names}
            with lock:
                cache[ror] = rec
                state["n"] += 1
                if state["n"] % 20 == 0 or state["n"] == len(todo):
                    tmp = CACHE + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(cache, f, ensure_ascii=False)
                    os.replace(tmp, CACHE)
                    print("[%d/%d] %s" % (state["n"], len(todo), name[:40]), flush=True)
        except Exception as e:                          # noqa: BLE001
            print("%s - ERROR %s" % (name[:40], e), flush=True)

    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(work, todo))
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    print("DONE - %d orgs" % len(cache), flush=True)


if __name__ == "__main__":
    main()
