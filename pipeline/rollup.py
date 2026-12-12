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


def field(ror, default):
    """Field clause for an OpenAlex works filter. Everyone else is limited to
    biology + medicine papers (`default`, a `concepts.id:` clause) because a
    university also has physicists and historians. A pinned pharma company IS the
    filter — its statisticians, chemists and health economists all work on drugs —
    so it gets a clause that matches every field."""
    return "is_paratext:false" if ror in _BY else default
