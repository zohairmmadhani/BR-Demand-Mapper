"""Europe PMC penetration pass — deeper full-text recall than OpenAlex.

OpenAlex full-text search only reads the OPEN-ACCESS portion of a paper, so it
undercounts how many papers actually credit BioRender or carry a schematic.
Europe PMC searches a much larger full-text + abstract corpus, so running the
same three counts here gives a second, usually higher, read on penetration.

Per org (one ROR = one institution), three cheap count-only queries (pageSize=1,
we read only `hitCount`), over the last 12 months:

  epmc_all        = papers affiliated to the org (EPMC's AFF field)
  epmc_br         = those that mention BioRender anywhere EPMC can see
  epmc_schematic  = those that mention "schematic" (conceptual-figure proxy)

build.py folds these in by taking the MORE COMPLETE of (OpenAlex, EPMC) for the
BioRender and schematic counts, so penetration reflects the fuller corpus. The
affiliation match is a best-effort string match on the org's name, so treat the
EPMC counts as a complementary recall booster, not a census — labeled as such.

Resumable: one record per ror_id in cache/epmc_penetration.json; re-run skips done.
"""
import os
import sys
import json
import time
import urllib.request
import urllib.parse
import urllib.error
import datetime as _dt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "epmc_penetration.json")
INSTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "web", "data", "institutions.json")
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
_UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"


def _window_start():
    t = _dt.date.today()
    try:
        return t.replace(year=t.year - 1).isoformat()
    except ValueError:
        return t.replace(year=t.year - 1, day=28).isoformat()


class _Down(Exception):
    """EPMC (or the proxy to it) is refusing requests right now."""


def _hitcount(query, tries=3):
    params = {"query": query, "format": "json", "pageSize": 1, "resultType": "idlist"}
    url = EPMC + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return int(json.load(r).get("hitCount") or 0)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return 0                               # bad/empty query -> genuine 0
            if n == tries - 1:
                raise _Down(f"HTTP {e.code}")
            time.sleep(3.0 * (n + 1))
        except Exception as e:                         # noqa: BLE001
            if n == tries - 1:
                raise _Down(str(e))
            time.sleep(3.0 * (n + 1))
    return 0


def _wait_for_recovery(max_wait=21600):
    """EPMC is down. Probe a trivial query every 60s until it answers or we give
    up after max_wait seconds (6h, so a long outage is still caught while the
    user is away). Returns True if EPMC came back."""
    waited = 0
    while waited < max_wait:
        time.sleep(60)
        waited += 60
        try:
            _hitcount("biorender")
            print(f"  [recovered] EPMC responding again after {waited}s wait", flush=True)
            return True
        except _Down:
            if waited % 300 == 0:
                print(f"  [waiting] EPMC still down after {waited}s...", flush=True)
    return False


def _load():
    if os.path.exists(CACHE):
        with open(CACHE) as f:
            return json.load(f)
    return {}


def _save(obj):
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, CACHE)


def _orgs():
    d = json.load(open(INSTS))
    insts = d["institutions"] if isinstance(d, dict) else d
    out = []
    for i in insts:
        ror = i.get("ror_id")
        name = (i.get("name") or "").strip()
        # EPMC AFF match needs a real institution name; skip volume-0 shells only
        # when we can tell, but default to querying — a 0 hitCount is cheap.
        if ror and name and len(name) > 3:
            out.append((ror, name, i.get("pub_volume") or 0))
    # biggest publishers first (most likely to move the penetration numbers)
    out.sort(key=lambda t: -(t[2] or 0))
    return out


def main():
    only = None
    if "--only" in sys.argv:
        idx = sys.argv.index("--only")
        only = [a.lower() for a in sys.argv[idx + 1:] if not a.startswith("--")]
    start = _window_start()
    today = _dt.date.today().isoformat()
    cache = _load()
    orgs = _orgs()
    if only:
        orgs = [o for o in orgs if any(k in o[1].lower() for k in only)]
    todo = [o for o in orgs if o[0] not in cache] if not only else orgs
    print(f"EPMC penetration: {len(orgs)} orgs, {len(todo)} to do "
          f"(window {start}..{today})", flush=True)
    done = 0
    i = 0
    while i < len(todo):
        ror, name, _vol = todo[i]
        # Quote the name; escape internal quotes.
        q = name.replace('"', '')
        base = f'AFF:"{q}" AND (FIRST_PDATE:[{start} TO {today}])'
        try:
            allc = _hitcount(base)
            brc = _hitcount(base + ' AND (biorender OR "created with biorender")') if allc else 0
            schc = _hitcount(base + ' AND (schematic)') if allc else 0
        except _Down as e:
            # EPMC is refusing. Idle until it recovers, then retry THIS org
            # (don't skip — skipping would leave a permanent hole).
            print(f"  [down] EPMC refused on {name[:30]} ({e}); waiting for recovery", flush=True)
            if _wait_for_recovery():
                continue                               # retry same i
            print("  [give-up] EPMC did not recover within the wait window; "
                  f"stopping with {len(cache)} cached (resumable)", flush=True)
            break
        cache[ror] = {"name": name, "epmc_all": allc, "epmc_br": brc,
                      "epmc_schematic": schc, "ts": today}
        done += 1
        i += 1
        if done % 25 == 0:
            _save(cache)
            print(f"  {done}/{len(todo)}  last: {name[:34]} "
                  f"all={allc} br={brc} schem={schc}", flush=True)
        time.sleep(0.12)
    _save(cache)
    print(f"EPMC penetration done: {len(cache)} orgs cached", flush=True)


if __name__ == "__main__":
    main()
