"""Locations for the net-new SEC Form D biotechs, so they can be placed on the
map as their own dots.

For each company we captured a raise for, read its business address (city +
state/country) from the SEC submissions API, then geocode to lat/lng using a
bundled hub-city / US-state / country centroid table (no external geocoder, so
nothing leaves to a third party). A small deterministic jitter spreads companies
that share a city so dots don't stack exactly.

Resumable: cache/netnew_geo.json keyed by CIK. ~one request per CIK.
"""
import os
import sys
import json
import time
import hashlib
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "netnew_geo.json")
SEC = os.path.join(C.CACHE_DIR, "sec_filings.json")
SUB = "https://data.sec.gov/submissions/CIK%010d.json"

# US state (+DC) geographic centroids (lat, lng)
STATE = {
 "AL": (32.8, -86.8), "AK": (64.2, -149.5), "AZ": (34.3, -111.7), "AR": (34.9, -92.4),
 "CA": (37.2, -119.3), "CO": (39.0, -105.5), "CT": (41.6, -72.7), "DE": (39.0, -75.5),
 "DC": (38.9, -77.0), "FL": (28.6, -82.4), "GA": (32.6, -83.4), "HI": (20.3, -156.4),
 "ID": (44.4, -114.6), "IL": (40.0, -89.2), "IN": (39.9, -86.3), "IA": (42.0, -93.5),
 "KS": (38.5, -98.4), "KY": (37.5, -85.3), "LA": (31.0, -92.0), "ME": (45.4, -69.2),
 "MD": (39.0, -76.8), "MA": (42.3, -71.8), "MI": (44.3, -85.4), "MN": (46.3, -94.3),
 "MS": (32.7, -89.7), "MO": (38.4, -92.5), "MT": (47.0, -109.6), "NE": (41.5, -99.8),
 "NV": (39.3, -116.6), "NH": (43.7, -71.6), "NJ": (40.2, -74.7), "NM": (34.4, -106.1),
 "NY": (42.9, -75.5), "NC": (35.6, -79.4), "ND": (47.5, -100.5), "OH": (40.3, -82.8),
 "OK": (35.6, -97.5), "OR": (44.0, -120.5), "PA": (40.9, -77.8), "RI": (41.7, -71.6),
 "SC": (33.9, -80.9), "SD": (44.4, -100.2), "TN": (35.9, -86.4), "TX": (31.5, -99.3),
 "UT": (39.3, -111.7), "VT": (44.1, -72.7), "VA": (37.5, -78.9), "WA": (47.4, -120.5),
 "WV": (38.6, -80.6), "WI": (44.6, -89.9), "WY": (43.0, -107.5),
}
# precise points for the biotech hubs where most issuers cluster
HUB = {
 ("BOSTON", "MA"): (42.36, -71.06), ("CAMBRIDGE", "MA"): (42.37, -71.11),
 ("WALTHAM", "MA"): (42.39, -71.24), ("WATERTOWN", "MA"): (42.37, -71.18),
 ("SOUTH SAN FRANCISCO", "CA"): (37.65, -122.41), ("SAN FRANCISCO", "CA"): (37.77, -122.42),
 ("SAN DIEGO", "CA"): (32.72, -117.16), ("PALO ALTO", "CA"): (37.44, -122.14),
 ("NEW YORK", "NY"): (40.71, -74.01), ("SEATTLE", "WA"): (47.61, -122.33),
 ("PHILADELPHIA", "PA"): (39.95, -75.16), ("HOUSTON", "TX"): (29.76, -95.37),
 ("CHICAGO", "IL"): (41.88, -87.63), ("DURHAM", "NC"): (35.99, -78.90),
 ("GAITHERSBURG", "MD"): (39.14, -77.20), ("ROCKVILLE", "MD"): (39.08, -77.15),
}
COUNTRY = {  # non-US issuers
 "CANADA": (56.1, -106.3), "GB": (54.0, -2.0), "SWITZERLAND": (46.8, 8.2),
 "GERMANY": (51.2, 10.4), "FRANCE": (46.6, 2.4), "AUSTRALIA": (-25.3, 133.8),
 "ISRAEL": (31.5, 34.8), "CHINA": (35.9, 104.2), "JAPAN": (36.2, 138.3),
 "NETHERLANDS": (52.1, 5.3), "IRELAND": (53.4, -8.2), "DENMARK": (56.3, 9.5),
}
DEFAULT = (39.8, -98.6)   # geographic centre of the US (unknown US address)


def _jit(cik):
    h = int(hashlib.md5(str(cik).encode()).hexdigest(), 16)
    return ((h % 1000) / 1000.0 - 0.5) * 0.5, ((h // 1000 % 1000) / 1000.0 - 0.5) * 0.5


def _geocode(city, st, cik):
    city_u = (city or "").strip().upper()
    st_u = (st or "").strip().upper()
    base = HUB.get((city_u, st_u)) or STATE.get(st_u) or COUNTRY.get(st_u) or DEFAULT
    dlat, dlng = _jit(cik)
    return round(base[0] + dlat, 4), round(base[1] + dlng, 4)


def _fetch_addr(cik):
    url = SUB % int(cik)
    req = urllib.request.Request(url, headers={"User-Agent": C.SEC_USER_AGENT,
                                               "Accept": "application/json"})
    for n in range(4):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                d = json.load(r)
            a = (d.get("addresses") or {}).get("business") or {}
            return a.get("city"), a.get("stateOrCountry")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, None
            time.sleep(3 * (n + 1))
        except Exception:                              # noqa: BLE001
            time.sleep(2 * (n + 1))
    return None, None


def _load():
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save(obj):
    os.makedirs(C.CACHE_DIR, exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, CACHE)


def main():
    with open(SEC, encoding="utf-8") as f:
        sec = json.load(f)
    # every company we have a raise/filing for (Form D + S-1 + 8-K)
    ciks = {}
    for key in ("form_d", "s1", "m8k"):
        for rec in sec.get(key, []):
            c = rec.get("cik")
            if c:
                ciks[str(int(c))] = rec.get("name", "")
    cache = _load()
    todo = [c for c in ciks if c not in cache]
    print("netnew-geo: %d companies, %d to do" % (len(ciks), len(todo)), flush=True)
    done = 0
    for cik in todo:
        city, st = _fetch_addr(cik)
        lat, lng = _geocode(city, st, cik)
        cache[cik] = {"name": ciks[cik], "city": city, "state": st,
                      "lat": lat, "lng": lng, "located": bool(city or st)}
        done += 1
        if done % 40 == 0:
            _save(cache)
            print("  %d/%d" % (done, len(todo)), flush=True)
        time.sleep(0.12)
    _save(cache)
    loc = sum(1 for v in cache.values() if v.get("located"))
    print("netnew-geo done: %d cached (%d with a real address)" % (len(cache), loc), flush=True)


if __name__ == "__main__":
    main()
