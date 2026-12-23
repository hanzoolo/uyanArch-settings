"""Optional: ask the AUR which foreign packages it knows. The only network code in this layer.

`pacman -Qm` means "not in the sync databases": an AUR build, a local build, or something
dropped from the repositories. Offline, that is all that can honestly be said, so records
stay "Foreign" until the user asks for this lookup. Nothing calls it automatically.
"""
import json
import os
import time
import urllib.parse
import urllib.request

from .. import _paths

URL = "https://aur.archlinux.org/rpc/v5/info"
TTL = 7 * 86400


def _file():
    return os.path.join(_paths.cache_dir(), "aur.json")


def load():
    """name -> {"found": bool, "version": str|None, "at": ts}, from the last lookup."""
    try:
        with open(_file()) as f:
            d = json.load(f)
        return {k: v for k, v in d.items() if time.time() - v.get("at", 0) < TTL}
    except (OSError, ValueError):
        return {}


def lookup(names, fetch=None):
    """Query the AUR for `names` and remember the answer. Returns (results, error). `fetch(url)`
    is replaceable for tests. A network failure changes nothing: records just stay Foreign."""
    names = sorted(names)
    if not names:
        return {}, None
    query = urllib.parse.urlencode([("arg[]", n) for n in names])

    def real(url):
        req = urllib.request.Request(url, headers={"User-Agent": "controlpanel-applications"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read()

    try:
        data = json.loads((fetch or real)(f"{URL}?{query}"))
        if data.get("type") == "error":
            return {}, data.get("error", "AUR error")
        known = {x["Name"]: x.get("Version") for x in data.get("results", [])}
    except (OSError, ValueError, KeyError) as e:
        return {}, str(e)
    now = time.time()
    res = {n: {"found": n in known, "version": known.get(n), "at": now} for n in names}
    try:
        os.makedirs(_paths.cache_dir(), exist_ok=True)
        merged = {**load(), **res}
        with open(_file(), "w") as f:
            json.dump(merged, f)
    except OSError:
        pass
    return res, None


def apply(cat, results=None):
    """Mark catalog records from a lookup's results. Only a positive answer becomes 'AUR'."""
    results = load() if results is None else results
    for r in cat.records:
        if r["source"] in ("foreign", "aur") and r["pkg"] in results:
            found = results[r["pkg"]]["found"]
            r["aur_verified"] = found
            r["source"] = "aur" if found else "foreign"
            r["source_label"] = "AUR" if found else "Foreign (not in AUR)"
