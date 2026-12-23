"""Honest storage: every figure says how it is known.

A measurement is {"value": bytes|None, "kind": K, "note": why}. K is one of:

    exact     reported by the package manager, or a single file's size
    measured  `du` of a path that certainly belongs to the app (a Flatpak's ~/.var/app/<id>)
    matched   `du` of paths found by NAME: it may be incomplete, or not really this app's
    none      a verified location exists to check, and nothing is there. A real zero.
    pending   not measured yet
    unknown   cannot be known. Displayed as "Unknown", never as 0.

Install size, shared dependencies/runtimes, config, data and cache are separate figures.
They are never added into one headline number: a package's dependencies are shared, a name
match is a guess, and the total would be neither true nor useful.
"""
import glob
import json
import os
import re
import subprocess
import threading
import time

from .. import _paths, packages
from .._run import env

DU_TTL = 3600
KIND_LABELS = {"exact": "exact", "measured": "measured", "matched": "name-matched", "none": "none",
               "pending": "not measured yet", "unknown": "unknown"}
_RANK = {"exact": 0, "measured": 1, "none": 1, "matched": 2, "pending": 3, "unknown": 4}

# Directory names too generic to tie to one app.
_STOP = {"app", "apps", "bin", "cache", "config", "data", "default", "desktop", "doc", "docs", "files",
         "fonts", "git", "gnome", "google", "gtk", "icons", "java", "kde", "lib", "local", "logs",
         "mime", "mozilla", "node", "npm", "nvim-data", "python", "qt", "share", "shell", "state",
         "systemd", "temp", "themes", "tmp", "trash", "user", "wine", "xdg"}
_STRIP = re.compile(r"-(bin|git|fresh|still|nightly|appimage|dkms|stable|beta|cli|gtk|qt|desktop)$")

# Locations a program's name does not reveal. Still labelled matched: known, not verified.
_ALIASES = {
    "android-studio": [".config/Google/AndroidStudio*", ".local/share/Google/AndroidStudio*",
                       ".cache/Google/AndroidStudio*", ".android"],
    "code": [".config/Code - OSS", ".vscode-oss"],
    "unityhub": [".config/UnityHub", ".config/unity3d", ".config/unityhub", ".local/share/unity3d"],
    "steam": [".steam"],
    "floorp-bin": [".floorp"],
    "firefox": [".mozilla/firefox", ".cache/mozilla/firefox"],
}

# Paths that are containers, or too important for any app to claim.
_NEVER = {"", ".config", ".local", ".local/share", ".local/state", ".local/bin", ".local/lib", ".cache",
          ".var", ".var/app", ".ssh", ".gnupg", ".pki", ".password-store", ".git", "Documents", "Downloads",
          "Desktop", "Pictures", "Music", "Videos", "Public", "Templates", "Obsidian", "Projects", "Games",
          "Unity", "Android", "bin"}
_NEVER_CONFIG = {"git", "hypr", "waybar", "fish", "systemd", "controlpanel", "taskbar", "environment.d"}


def M(value, kind, note=""):
    return {"value": value, "kind": kind, "note": note}


def human(n):
    if n is None:
        return "Unknown"
    if n < 1024:
        return f"{n} B"
    for unit, div in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if n >= div:
            v = n / div
            return f"{v:.0f} {unit}" if v >= 100 else f"{v:.1f} {unit}"
    return f"{n} B"


def show(m):
    """'1.2 GiB', 'None', 'Unknown', 'Not measured'. The one place a measurement becomes text."""
    if m["kind"] == "pending":
        return "Not measured"
    if m["kind"] == "none":
        return "None"
    return human(m["value"])


# ------------------------------------------------------------------ du, cached on disk
_du_lock = threading.Lock()
_du_mem = None


def _du_file():
    return os.path.join(_paths.cache_dir(), "du.json")


def _du_load():
    global _du_mem
    if _du_mem is None:
        try:
            with open(_du_file()) as f:
                _du_mem = json.load(f)
        except (OSError, ValueError):
            _du_mem = {}
    return _du_mem


def _du_save():
    try:
        os.makedirs(_paths.cache_dir(), exist_ok=True)
        tmp = f"{_du_file()}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(_du_mem, f)
        os.replace(tmp, _du_file())
    except OSError:
        pass


def du_cached(path):
    """A remembered, still-fresh measurement, or None."""
    with _du_lock:
        e = _du_load().get(path)
    return e if e and time.time() - e["at"] < DU_TTL else None


def du(path, fresh=False):
    """Bytes on disk under `path` (not following symlinks, staying on one filesystem).
    Returns dict(bytes, complete, at). `complete` is False when du could not read part of it."""
    if not fresh:
        hit = du_cached(path)
        if hit:
            return hit
    try:
        r = subprocess.run(["du", "-s", "-x", "--block-size=1", "--", path], capture_output=True,
                           text=True, timeout=300, env=env())
        n = int(r.stdout.split()[0]) if r.stdout.split() else None
        e = {"bytes": n, "complete": r.returncode == 0, "at": time.time()}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        e = {"bytes": None, "complete": False, "at": time.time()}
    with _du_lock:
        _du_load()[path] = e
        _du_save()
    return e


def forget_measurements():
    global _du_mem
    with _du_lock:
        _du_mem = {}
        try:
            os.remove(_du_file())
        except OSError:
            pass


# ------------------------------------------------------------------ safety of a path
def safe_leftover(path):
    """(True, "") when `path` may be offered for the Trash, else (False, reason).
    The real path is what counts: a symlink cannot lead outside the home directory."""
    home = os.path.realpath(_paths.home())
    if not os.path.isabs(path):
        return False, "not an absolute path"
    if not os.path.lexists(path):
        return False, "no longer exists"
    real = os.path.realpath(path)
    if real != home and not real.startswith(home + os.sep):
        return False, "outside your home directory"
    for p in {real, os.path.normpath(path)}:
        if not (p == home or p.startswith(home + os.sep)):
            return False, "outside your home directory"
        rel = os.path.relpath(p, home)
        rel = "" if rel == "." else rel
        if rel in _NEVER:
            return False, f"~/{rel} is a shared location, never removed as a whole"
        if rel.startswith(".config/") and rel.split("/", 1)[1] in _NEVER_CONFIG:
            return False, f"~/{rel} is core configuration"
        if rel.startswith((".ssh/", ".gnupg/", ".password-store/")):
            return False, "credentials"
    return True, ""


# ------------------------------------------------------------------ association
def _tokens(rec):
    t = set()
    if rec["pkg"]:
        t.add(rec["pkg"].lower())
        t.add(_STRIP.sub("", rec["pkg"].lower()))
    for x in rec["launchers"]:
        t.add(x["id"][:-8].lower().rsplit(".", 1)[-1])
        if " " not in x["name"]:
            t.add(x["name"].lower())
        for tok in re.findall(r"\S+", x["exec"] or "")[:1]:
            t.add(os.path.basename(tok).lower())
    if " " not in rec["name"]:
        t.add(rec["name"].lower())
    t.update(c.lower() for c in rec["wm_classes"])
    return {x for x in t if len(x) >= 3 and x not in _STOP}


class DirIndex:
    """The contents of the config/data/cache roots, keyed by lower-case name. One listing of
    each root, then dictionary lookups: names must match exactly, never as a substring."""

    def __init__(self):
        self.names = {}
        roots = (("config", _paths.config_home()), ("data", _paths.data_home()),
                 ("data", _paths.state_home()), ("cache", _paths.cache_home()))
        for cat, root in roots:
            try:
                with os.scandir(root) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False):
                            self.names.setdefault(e.name.lower(), []).append((cat, e.path))
            except OSError:
                pass
        try:
            with os.scandir(_paths.home()) as it:
                for e in it:
                    if e.name.startswith(".") and e.is_dir(follow_symlinks=False):
                        self.names.setdefault(e.name[1:].lower(), []).append(("data", e.path))
        except OSError:
            pass

        self.tracked = set()
        cfg = _paths.config_home()
        if os.path.isdir(os.path.join(cfg, ".git")):
            try:
                r = subprocess.run(["git", "-C", cfg, "ls-files"], capture_output=True, text=True,
                                   timeout=10, env=env())
                self.tracked = {os.path.join(cfg, x.split("/", 1)[0]) for x in r.stdout.splitlines()}
            except (OSError, subprocess.TimeoutExpired):
                pass


def _cand(path, category, confidence, reason, index=None):
    c = {"path": path, "category": category, "confidence": confidence, "reason": reason, "notes": []}
    if index is not None and path in index.tracked:
        c["notes"].append("Tracked in your dotfiles Git repository.")
    return c


def candidates(rec, index=None):
    """Config / data / cache paths associated with an application, each saying how it was found."""
    index = index or DirIndex()
    out, home = [], _paths.home()
    if rec["source"] == "flatpak" and rec["app_id"]:
        root = os.path.join(home, ".var", "app", rec["app_id"])
        if os.path.isdir(root):
            sub = {"config": "config", "data": "data", "cache": "cache", ".local": "data"}
            known = set()
            for n, cat in sub.items():
                p = os.path.join(root, n)
                if os.path.isdir(p):
                    known.add(n)
                    out.append(_cand(p, cat, "verified", "Flatpak's per-app directory"))
            for n in sorted(_list(root)):
                if n not in known:
                    out.append(_cand(os.path.join(root, n), "data", "verified", "Flatpak's per-app directory"))
        return out
    if rec["kind"] == "system" or rec["source"] not in ("pacman", "foreign", "aur", "appimage"):
        return out
    seen = set()
    for t in sorted(_tokens(rec)):
        for cat, p in index.names.get(t, []):
            if p not in seen:
                seen.add(p)
                out.append(_cand(p, cat, "matched", f"directory named “{os.path.basename(p)}”", index))
    for pat in _ALIASES.get(rec["pkg"] or "", []):
        for p in sorted(glob.glob(os.path.join(glob.escape(home), pat))):
            if os.path.isdir(p) and not os.path.islink(p) and p not in seen:
                seen.add(p)
                cat = "cache" if "/.cache/" in p else "config" if "/.config/" in p else "data"
                out.append(_cand(p, cat, "matched", "a location this app is known to use", index))
    return out


def _list(d):
    try:
        return os.listdir(d)
    except OSError:
        return []


def associate_all(cat):
    """id -> candidates for every application, with a note where two apps claim one path."""
    index = DirIndex()
    res, claims = {}, {}
    for r in cat.records:
        if r["kind"] == "system":
            continue
        c = candidates(r, index)
        if c:
            res[r["id"]] = c
            for x in c:
                claims.setdefault(x["path"], []).append(r["name"])
    for cs in res.values():
        for x in cs:
            names = claims[x["path"]]
            if len(names) > 1:
                x["notes"].append("Also matches: " + ", ".join(names))
    return res


# ------------------------------------------------------------------ breakdown
def _category_measure(cands, measure, rec):
    """One figure for a category: the sum of its paths, labelled by its weakest member."""
    if not cands:
        if rec["source"] == "flatpak":
            return M(0, "none", "Nothing in the app's Flatpak data directory")
        return M(None, "unknown", "No directory matched by name. The app may store data elsewhere.")
    total, kinds, partial, paths = 0, set(), False, []
    for c in cands:
        e = du(c["path"]) if measure else du_cached(c["path"])
        c["size"] = e["bytes"] if e else None
        c["complete"] = e["complete"] if e else None
        paths.append(c["path"])
        if not e or e["bytes"] is None:
            kinds.add("pending" if not e else "unknown")
            continue
        total += e["bytes"]
        partial = partial or not e["complete"]
        kinds.add("measured" if c["confidence"] == "verified" else "matched")
    kind = max(kinds, key=lambda k: _RANK[k])
    if kind in ("pending", "unknown") and len(kinds) == 1:
        return {**M(None, kind), "paths": paths}
    note = "Some files could not be read; the real figure is higher." if partial else ""
    if kind == "matched":
        note = (note + " Found by directory name: may be incomplete, or not all this app's.").strip()
    return {**M(total, kind, note), "paths": paths}


def install_size(rec, measure=False):
    """The application's own installed size."""
    s = rec["size"]
    if s["kind"] != "pending" or not rec["path"]:
        return s
    e = du(rec["path"]) if measure else du_cached(rec["path"])
    if not e:
        return s
    if e["bytes"] is None:
        return M(None, "unknown", "du could not read this path")
    return M(e["bytes"], "measured", "du of the install location" if e["complete"]
             else "Some files could not be read; the real figure is higher.")


def shared_info(rec, cat):
    """What this app shares with others. Listed, never added to the app's own size."""
    if rec["source"] == "flatpak" and rec["runtime"]:
        ref = "runtime/" + rec["runtime"]
        rt = cat.by_id.get(f"flatpak-rt:{ref}")
        users = [r["name"] for r in cat.records if r["runtime"] == rec["runtime"] and r["id"] != rec["id"]]
        return {"label": "Shared runtime", "items": [ref],
                "size": rt["size"] if rt else M(None, "unknown"), "also_used_by": users}
    if rec["pkg"] and rec["depends"]:
        names = sorted({n for d in rec["depends"] for n in packages.satisfiers(d, check=False)[:1]})
        return {"label": "Dependencies", "items": names, "size": M(None, "unknown",
                "Dependencies are shared between packages; only an uninstall plan can say what would "
                "really go."), "also_used_by": []}
    return None


def breakdown(rec, cat, measure=False, cands=None):
    cands = candidates(rec) if cands is None else cands
    bycat = {k: [c for c in cands if c["category"] == k] for k in ("config", "data", "cache")}
    return {"install": install_size(rec, measure), "shared": shared_info(rec, cat),
            "config": _category_measure(bycat["config"], measure, rec),
            "data": _category_measure(bycat["data"], measure, rec),
            "cache": _category_measure(bycat["cache"], measure, rec), "candidates": cands}


# ------------------------------------------------------------------ whole-system figures
def totals(cat, assoc=None, measure=False):
    """Per-category figures for the Overview. Each is its own truth; none are summed together."""
    assoc = assoc if assoc is not None else associate_all(cat)
    t = {"packages": 0, "packages_n": 0, "flatpak_apps": 0, "flatpak_apps_n": 0, "flatpak_rt": 0,
         "flatpak_rt_n": 0, "appimages": 0, "appimages_n": 0, "other": 0, "other_n": 0, "other_unmeasured": 0}
    for r in cat.records:
        v = r["size"]["value"]
        if r["source"] in ("pacman", "foreign", "aur"):
            t["packages"] += v or 0
            t["packages_n"] += 1
        elif r["source"] == "flatpak":
            k = "flatpak_apps" if r["kind"] == "graphical" else "flatpak_rt"
            t[k] += v or 0
            t[k + "_n"] += 1
        elif r["source"] == "appimage":
            t["appimages"] += v or 0
            t["appimages_n"] += 1
        elif r["path"] and r["size"]["kind"] == "pending":
            m = install_size(r, measure)
            t["other_n"] += 1
            if m["value"] is None:
                t["other_unmeasured"] += 1
            else:
                t["other"] += m["value"]
    seen, buckets = set(), {}
    pending = 0
    for cs in assoc.values():
        for c in cs:
            if c["path"] in seen:                # two apps can claim one path: count it once
                continue
            seen.add(c["path"])
            e = du(c["path"]) if measure else du_cached(c["path"])
            key = (c["category"], c["confidence"])
            buckets.setdefault(key, 0)
            if e and e["bytes"] is not None:
                buckets[key] += e["bytes"]
            else:
                pending += 1
    t["user_files"] = {f"{a}/{b}": v for (a, b), v in buckets.items()}
    t["user_files_pending"] = pending
    t["no_data_found"] = sum(1 for r in cat.records if r["kind"] != "system" and r["id"] not in assoc)
    return t


def cleanup_info():
    """Things that can be reclaimed, for information. Nothing here deletes anything."""
    from . import flatpak as FP
    orphans = packages.orphans()
    idx = packages.index()
    size = sum(idx[n]["size_bytes"] or 0 for n in orphans if n in idx)
    unused = []
    if FP.AVAILABLE:
        for scope in ("system", "user"):
            try:
                unused += FP.unused(scope)
            except Exception:                    # noqa: BLE001 - informational only
                pass
    e = du("/var/cache/pacman/pkg")
    return {"orphans": orphans, "orphans_size": size, "flatpak_unused": unused,
            "pacman_cache": e["bytes"], "pacman_cache_complete": e["complete"]}
