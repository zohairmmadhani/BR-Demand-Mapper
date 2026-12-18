"""Refresh the trial pipeline of the large pharma companies straight into
web/data/institutions.json, without the rest of the build.

Why: pipeline/cache/ is not committed, so a full rebuild is not always possible.
This re-reads ClinicalTrials.gov for each company (same rules as
fetch_pharma_growth.pipeline) and replaces only growth.pipeline, which now also
carries "all_due": every result due in the next 12 months.

Run:   python3 pipeline/refresh_trials.py      then  python3 pipeline/build_web.py
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                       # noqa: E402
import fetch_pharma_growth as G          # noqa: E402
from fetch_pharma_parents import COMPANIES   # noqa: E402


def main():
    path = os.path.join(C.DATA_DIR, "institutions.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    orgs = data if isinstance(data, list) else data["institutions"]
    by_name = {o.get("name"): o for o in orgs}
    done = skipped = 0
    for name, _term, rx, _extra, _split in COMPANIES:
        o = by_name.get(name)
        if not o or not (o.get("growth") or {}).get("pipeline"):
            print(f"  - {name}: no pipeline held, left alone")
            skipped += 1
            continue
        old = o["growth"]["pipeline"]
        try:
            new = G.pipeline({"name": name, "match": rx})
        except Exception as e:  # noqa: BLE001
            print(f"  ! {name}: fetch failed ({str(e)[:120]}), kept the old figures")
            skipped += 1
            continue
        if not new["n"] and old.get("n"):
            print(f"  ! {name}: fetch returned nothing, kept the old figures")
            skipped += 1
            continue
        o["growth"]["pipeline"] = new
        done += 1
        print(f"  {name}: {old.get('n')} -> {new['n']} active, {old.get('due12')} -> {new['due12']} due", flush=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    print(f"refreshed {done}, left {skipped}")


if __name__ == "__main__":
    main()
