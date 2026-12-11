"""GDELT news layer — private-company funding / launch / M&A timing signals.

GDELT indexes world news; its free DOC API lets us search recent coverage. For a
tool that is otherwise blind to PRIVATE companies (no papers, no public filings),
a press hit like "Acme Bio raises $80M Series B" is a real, dated timing signal.

This is the ON-ETHOS substitute for scraping Business Wire / PR Newswire directly
(their terms forbid automated scraping) — GDELT is a public index with an API.

Reality check: GDELT rate-limits hard per source IP (~1 request / 5s) and is
returning 429 from this environment's shared egress right now. So this fetcher is
deliberately patient: slow pacing + long backoff, and it simply writes whatever it
manages to collect (possibly nothing) to cache/gdelt_news.json. Empty = "the index
wouldn't answer from here," never fabricated.
"""
import os
import sys
import json
import time
import urllib.request
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C                                     # noqa: E402

CACHE = os.path.join(C.CACHE_DIR, "gdelt_news.json")
DOC = "https://api.gdeltproject.org/api/v2/doc/doc"
UA = "biorender-demand-mapper/1.0 (research; contact demand-mapper@example.com)"

QUERIES = [
    '(biotech OR biopharma OR therapeutics) ("raises" OR "series a" OR "series b" OR "series c")',
    '(biotech OR biopharma) ("launches" OR "emerges from stealth" OR "unveils")',
    '(biotech OR pharmaceutical) ("to acquire" OR "acquisition" OR "merger")',
]
PACE = 8.0          # seconds between calls (polite; GDELT wants >=5s)
MAX_BACKOFF = 300


def _call(query):
    params = {"query": query, "mode": "artlist", "format": "json",
              "maxrecords": 75, "timespan": "14d", "sort": "datedesc"}
    url = DOC + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    backoff = PACE
    for _ in range(6):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                body = r.read()
            try:
                return json.loads(body).get("articles") or []
            except Exception:                          # noqa: BLE001
                return []                              # GDELT sometimes returns HTML on throttle
        except Exception as e:                         # noqa: BLE001
            msg = str(e)
            if "429" in msg or "Too Many" in msg:
                time.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)
                continue
            time.sleep(PACE)
    return None


def main():
    out = {}
    got_any = False
    for q in QUERIES:
        arts = _call(q)
        if arts is None:
            print(f"  [throttled] no answer for: {q[:50]}", flush=True)
            arts = []
        else:
            got_any = True
        for a in arts:
            url = a.get("url")
            if not url:
                continue
            out[url] = {"title": a.get("title"), "url": url,
                        "domain": a.get("domain"), "date": a.get("seendate"),
                        "lang": a.get("language")}
        print(f"  {len(arts)} articles for: {q[:50]}  (total {len(out)})", flush=True)
        time.sleep(PACE)
    recs = list(out.values())
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(recs, f)
    os.replace(tmp, CACHE)
    status = "collected" if got_any else "GDELT would not answer from this egress"
    print(f"GDELT done: {len(recs)} articles ({status}) -> {CACHE}", flush=True)


if __name__ == "__main__":
    main()
