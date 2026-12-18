"""Add "what each location publishes" to the large pharma companies in
web/data/institutions.json, without the rest of the build.

For every company location with 20 or more papers in the last 12 months it reads
OpenAlex for the papers' fields and subfields and for the teams named in the
authors' affiliation lines (fetch_pharma_growth.site_profile). Paper and
BioRender-credit counts are left as they are.

Run:   python3 pipeline/refresh_locations.py      then  python3 pipeline/build_web.py
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                       # noqa: E402
import fetch_pharma_growth as G          # noqa: E402


def main():
    path = os.path.join(C.DATA_DIR, "institutions.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    done = failed = 0
    for o in data:
        for x in ((o.get("growth") or {}).get("sites") or {}).get("list") or []:
            if (x.get("works") or 0) < 20 or (x.get("profile") and "--all" not in sys.argv):
                continue
            try:
                x["profile"] = G.site_profile(x["ror"])
                done += 1
                p = x["profile"]
                print(f"  {o['name']} / {x['name']}: {p['topics_n']} papers, {p['lab']} lab, "
                      f"{(p['fields'] or [['-']])[0][0]}, {len(p['teams'])} teams", flush=True)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  ! {x['name']}: {str(e)[:100]}", flush=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    print(f"profiled {done}, failed {failed}")


if __name__ == "__main__":
    main()
