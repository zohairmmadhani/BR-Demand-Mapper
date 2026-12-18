"""Add "papers and BioRender credits by company function" to the large pharma
companies in web/data/institutions.json, without the rest of the build.

For each company it reads the last 12 months of papers from OpenAlex across the
company's listed locations and sorts each paper by the team named in its
authors' affiliation lines (fetch_pharma_growth.functions): discovery research,
translational, clinical development, regulatory, manufacturing, medical affairs,
health economics. The result is stored as growth.functions.

Run:   python3 pipeline/refresh_functions.py [name …]   then  python3 pipeline/build_web.py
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
    want = [a.lower() for a in sys.argv[1:]]
    done = failed = 0
    for o in data:
        sites = ((o.get("growth") or {}).get("sites") or {}).get("list") or []
        if not sites or (want and not any(w in o["name"].lower() for w in want)):
            continue
        if o["growth"].get("functions") and not want:
            continue
        try:
            r = G.functions([x["ror"] for x in sites])
            o["growth"]["functions"] = r
            done += 1
            print(f"  {o['name']}: {r['papers']} papers, {r['br']} credit BioRender, "
                  + "; ".join(f"{x['fn'].split(' ')[0]} {x['papers']}/{x['br']}" for x in r["list"]), flush=True)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  ! {o['name']}: {str(e)[:120]}", flush=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    print(f"done {done}, failed {failed}")


if __name__ == "__main__":
    main()
