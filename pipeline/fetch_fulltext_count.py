"""Add `fulltext_works` to each org in cache/org_texture.json.

OpenAlex can only search the full text of part of an org's papers (about 42% of
biology + medicine worldwide). "Mentions a schematic" and "credits BioRender" are
both found by full-text search, so their honest denominator is the papers whose
full text is searchable, not all papers. One count per org; resumable.
"""
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_org_texture as T                          # noqa: E402


def main():
    cache = T._load_cache()
    todo = [k for k, v in cache.items() if v.get("all_works") and "fulltext_works" not in v]
    print("orgs to count: %d of %d" % (len(todo), len(cache)), flush=True)
    lock, state = threading.Lock(), {"n": 0}

    def work(k):
        try:
            ror = cache[k].get("ror") or k
            c = T._count(T._base(ror) + ",has_fulltext:true")
            with lock:
                cache[k]["fulltext_works"] = c
                state["n"] += 1
                if state["n"] % 100 == 0:
                    T._save_cache(cache)
                    print("[%d/%d]" % (state["n"], len(todo)), flush=True)
        except Exception as e:                          # noqa: BLE001
            print("%s - ERROR %s" % (k, e), flush=True)

    with ThreadPoolExecutor(max_workers=5) as ex:
        list(ex.map(work, todo))
    T._save_cache(cache)
    print("DONE - %d orgs have fulltext_works" % sum(1 for v in cache.values() if "fulltext_works" in v), flush=True)


if __name__ == "__main__":
    main()
