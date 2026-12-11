"""Company roll-up: one account = the parent's record plus its country offices
and subsidiaries (from cache/pharma_parents.json, built by
fetch_pharma_parents.py). Orgs not in that table are unaffected."""
import json, os
import config as C

try:
    _P = json.load(open(os.path.join(C.CACHE_DIR, "pharma_parents.json")))["parents"]
except Exception:  # noqa: BLE001
    _P = []
_BY = {p["ror_id"]: list(p["rors"]) for p in _P}


def members(ror):
    """Every ROR id that counts as this org (just itself unless it is a rolled-up parent)."""
    return set(_BY.get(ror) or [ror])


def q(ror, bare=False):
    """Value for an OpenAlex `institutions.ror:` filter — an OR over the members."""
    ids = _BY.get(ror) or [ror]
    if bare:
        ids = [(x or "").rstrip("/").split("/")[-1] for x in ids]
    return "|".join(ids)
